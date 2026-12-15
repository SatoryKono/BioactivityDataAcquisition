"""Assemble runtime storage for callers that own run identity and timestamps.

CLI preview uses ``composition.bootstrap.cli.storage``.
"""

from __future__ import annotations
from collections.abc import Callable, Mapping
from bioetl.infrastructure.time import SystemClock
from pathlib import Path
from typing import TYPE_CHECKING, cast

import polars as pl
from bioetl.application.services.lineage.metadata_coordinator import MetadataCoordinator
from bioetl.composition.factories.storage import StorageBundle
from bioetl.composition.lazy_exports import install_lazy_exports
from bioetl.composition.factories.storage.resilience import (
    create_silver_atomic_retry_policy,
    create_silver_merge_resilience_policy,
)
from bioetl.infrastructure.config.settings_api import Settings, get_settings
from bioetl.infrastructure.control_plane import FileLineageStore
from bioetl.infrastructure.export.csv_exporter import CsvExporter
from bioetl.infrastructure.storage.bronze_writer import BronzeWriter
from bioetl.infrastructure.storage.delta.resilience import SilverMergeResiliencePolicy
from bioetl.infrastructure.storage.gold.runtime_helpers import GoldWriterRuntimeServices
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.metadata_writer import MetadataWriter
from bioetl.infrastructure.storage.silver.runtime_helpers import (
    SilverWriterRuntimeServicesRequest,
    build_silver_writer_runtime_services,
)
from bioetl.infrastructure.storage.silver.merged_operations import (
    materialize_merged_silver_schema,
)
from bioetl.infrastructure.storage.silver_writer import SilverWriter
from bioetl.application.services.target_runtime.classification import (
    equivalent_target_binding,
)
from bioetl.application.services.target_runtime.scope import (
    TARGET_CLASSIFICATION_DEPENDENCY_KEY,
)
from bioetl.application.services.workflow.control_plane.mutation_plan import (
    WorkflowMutationSpec,
    build_workflow_mutation_plan,
)
from bioetl.composition.bootstrap.cli.lock import (
    resolve_workflow_target_config,
    resolve_workflow_target_replay_config,
    validate_workflow_target_mutations,
)
from bioetl.composition.runtime_builders.config_access import (
    build_target_dependency_binding,
    load_pipeline_config,
    validate_target_write_admission,
)
from bioetl.composition.runtime_builders.input_snapshot_resolution import (
    resolve_replay_parent_manifest,
)
from bioetl.domain.composite.target_classification_hash import TARGET_ID_COLUMNS
from bioetl.domain.filtering.silver_config import FORBIDDEN_SILVER_SEMANTIC_FILTER_KEYS
from bioetl.infrastructure.adapters.iuphar import (
    LoadedIupharProfile,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    REVIEW_CANDIDATE_PROFILE_VERSIONS,
    validate_adapter_compatibility,
)
from bioetl.infrastructure.validation.pandera_validator import PanderaSilverValidator
from bioetl.infrastructure.config.config_root import resolve_repo_relative_path
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.workflow_config import WorkflowConfig

if TYPE_CHECKING:
    from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
        build_target_classification_session as build_target_classification_session,
    )
    from bioetl.domain.ports import LoggerPort, MetricsPort, TracingPort
    from bioetl.domain.value_objects.run_context import RunContext

__all__ = [
    "bootstrap_storage_adapter",
    "build_target_classification_session",
    "hydrate_target_runtime_config",
    "load_target_runtime_profile",
    "preflight_workflow_target_dependencies",
]


def validate_composite_gold_version(gold: str | None, physical: str) -> None:
    for g_ver, p_ver in (("2.0.0", "4.0.0"), ("1.7.0", "3.7.0"), ("1.6.0", "3.6.0")):
        if (gold == g_ver) != (physical == p_ver):
            raise ValueError(
                f"Composite Gold {g_ver} and target contract {p_ver} must be paired"
            )
    if gold == "1.5.0" and physical != "3.5.0":
        raise ValueError("Composite Gold 1.5.0 requires the catalytic contract 3.5.0")
    if gold == "1.4.0" and physical != "3.4.0":
        raise ValueError(
            "Composite Gold 1.4.0 requires the target subclass contract 3.4.0"
        )
    if gold == "1.3.0" and physical not in {"3.2.0", "3.3.0", "3.4.0"}:
        raise ValueError("Composite target Gold 1.3.0 requires a detail contract")


def target_v33_silver_materializer(
    table_name: str, *, contract: str, mode: str
) -> Callable[[pl.DataFrame], pl.DataFrame] | None:
    """Share the registered Silver schema with the V33 enrich hash input."""
    if contract != "3.3.0" or mode != "enrich":
        return None
    schema = StorageBundle.composite_target_gold_schema()

    def materialize(df: pl.DataFrame) -> pl.DataFrame:
        target_id, qualified_id = TARGET_ID_COLUMNS
        if target_id not in df.columns and qualified_id in df.columns:
            df = df.with_columns(pl.col(qualified_id).alias(target_id))
        table = materialize_merged_silver_schema(
            df.to_dicts(), schema=schema, table_name=table_name
        )
        return cast(pl.DataFrame, pl.from_arrow(table))

    return materialize


def _create_composite_metadata_services(
    *,
    settings: Settings,
    output_dir: Path,
    logger: LoggerPort,
    metrics: MetricsPort,
    run_context: RunContext,
) -> tuple[
    MetadataWriter,
    FileLineageStore,
    MetadataCoordinator,
    SilverMergeResiliencePolicy,
]:
    """Create shared metadata services and resilience policy for storage bootstrap."""
    atomic_retry_policy = create_silver_atomic_retry_policy(settings)
    merge_resilience_policy = create_silver_merge_resilience_policy(settings)
    metadata_writer = MetadataWriter(
        logger=logger,
        atomic_replace_retry_policy=atomic_retry_policy,
        metrics=metrics,
    )
    lineage_store = FileLineageStore(base_path=output_dir / "control" / "lineage")
    return (
        metadata_writer,
        lineage_store,
        MetadataCoordinator(run_context=run_context),
        merge_resilience_policy,
    )


def _create_csv_exporters(
    *,
    output_dir: Path,
    logger: LoggerPort,
    enable_csv_export: bool,
) -> tuple[CsvExporter | None, CsvExporter | None]:
    """Create optional CSV exporters for silver and gold layers."""
    if not enable_csv_export:
        return None, None
    return (
        CsvExporter(base_path=str(output_dir / "silver"), logger=logger),
        CsvExporter(base_path=str(output_dir / "gold"), logger=logger),
    )


def bootstrap_storage_adapter(
    *,
    run_context: RunContext,
    logger: LoggerPort,
    metrics: MetricsPort,
    tracing: TracingPort,
    enable_csv_export: bool = False,
    settings: Settings | None = None,
) -> StorageBundle:
    """Create Bronze/Silver/Gold writers for an explicit runtime context.

    Lock validation stays in Application (BatchWriter) per RULES.md §4.6;
    infrastructure writers remain pure I/O.
    """
    effective_settings = settings if settings is not None else get_settings()
    silver_clock = SystemClock()
    # ADR-025: data/output hierarchy matches pipeline configs
    output_dir = Path(effective_settings.data_dir) / "output"
    (
        metadata_writer,
        lineage_store,
        metadata_coordinator,
        merge_resilience_policy,
    ) = _create_composite_metadata_services(
        settings=effective_settings,
        output_dir=output_dir,
        logger=logger,
        metrics=metrics,
        run_context=run_context,
    )
    silver_csv_exporter, gold_csv_exporter = _create_csv_exporters(
        output_dir=output_dir,
        logger=logger,
        enable_csv_export=enable_csv_export,
    )

    return StorageBundle(
        bronze_writer=BronzeWriter(
            base_path=output_dir / "bronze",  # data/output/bronze
            logger=logger,
            metrics=metrics,
            tracing=tracing,
            json_export=(False, None),
            metadata_coordinator=metadata_coordinator,
            lineage_store=lineage_store,
        ),
        silver_writer=SilverWriter(
            base_path=output_dir / "silver",  # data/output/silver
            logger=logger,
            runtime_services=build_silver_writer_runtime_services(
                SilverWriterRuntimeServicesRequest(
                    clock=silver_clock,
                    csv_exporter=silver_csv_exporter,
                    tracing=tracing,
                    write_policy=None,
                    metrics=metrics,
                    audit=None,
                    logger=logger,
                    silver_validator=PanderaSilverValidator(strict=True),
                    metadata_writer=metadata_writer,
                    metadata_coordinator=metadata_coordinator,
                    lineage_store=lineage_store,
                    dq_calculator=None,
                    merge_resilience_policy=merge_resilience_policy,
                    base_path=output_dir / "silver",
                )
            ),
        ),
        gold_writer=GoldWriter(
            base_path=output_dir / "gold",  # data/output/gold
            logger=logger,
            runtime_services=GoldWriterRuntimeServices(
                csv_exporter=gold_csv_exporter,
                tracing=tracing,
                metrics=metrics,
                audit=None,
                metadata_writer=metadata_writer,
                metadata_coordinator=metadata_coordinator,
                lineage_store=lineage_store,
            ),
        ),
    )


def hydrate_target_runtime_config(payload: Mapping[str, object]) -> PipelineYamlConfig:
    """Restore a validated snapshot, stripping only materialized empty legacy defaults."""
    restored = dict(payload)
    filters = restored.get("silver_filters")
    if isinstance(filters, Mapping):
        restored["silver_filters"] = {
            key: value
            for key, value in filters.items()
            if key not in FORBIDDEN_SILVER_SEMANTIC_FILTER_KEYS or value
        }
    return PipelineYamlConfig.model_validate(restored)


def target_adapter_contract(
    config: PipelineYamlConfig, profile: LoadedIupharProfile
) -> str:
    """Use the candidate projection for shadow evidence on the V30 writer."""
    classification = config.target_classification.to_domain()
    versions = (
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.matching_policy_version,
    )
    if (
        classification.mode == "shadow"
        and versions in REVIEW_CANDIDATE_PROFILE_VERSIONS
    ):
        return "3.7.0"
    return classification.contract_version


def load_target_runtime_profile(
    config: PipelineYamlConfig,
    *,
    require_new_admission: bool = True,
    dependency_root: Path | None = None,
) -> LoadedIupharProfile | None:
    """Read and verify the exact envelope; never substitute a latest snapshot."""
    classification = config.target_classification.to_domain()
    if not classification.enabled:
        return None
    profile = load_profile(
        resolve_repo_relative_path(
            classification.snapshot_manifest or "", dependency_root=dependency_root
        ),
        classification.snapshot_manifest_sha256 or "",
        require_acceptance=classification.mode == "enrich" and require_new_admission,
    )
    validate_adapter_compatibility(
        profile, table_contract=target_adapter_contract(config, profile)
    )
    return profile


def preflight_workflow_target_dependencies(
    config: WorkflowConfig,
    launch_context: dict[str, object],
    mutation_plan: WorkflowMutationSpec | None = None,
    *,
    settings: Settings | None = None,
) -> dict[str, object]:
    """Admit a target dependency before the first workflow step can mutate data."""
    stored = launch_context.get(TARGET_CLASSIFICATION_DEPENDENCY_KEY)
    runtime_settings = settings or get_settings()
    target = resolve_workflow_target_config(
        stored,
        load_config=load_pipeline_config,
        hydrate_config=hydrate_target_runtime_config,
    )
    target = resolve_workflow_target_replay_config(
        config,
        target,
        runtime_settings,
        load_parent=resolve_replay_parent_manifest,
        hydrate_config=hydrate_target_runtime_config,
    )
    plan = mutation_plan or build_workflow_mutation_plan(config)
    admission = validate_workflow_target_mutations(
        config, target, runtime_settings, plan, load_pipeline_config
    )
    if not admission.required and stored is None:
        return {}
    profile = load_target_runtime_profile(
        target, require_new_admission=admission.pending_writes
    )
    if admission.pending_operational_writes:
        validate_target_write_admission(target, profile)
    binding = build_target_dependency_binding(target, profile)
    if isinstance(stored, Mapping):
        if not equivalent_target_binding(stored, binding):
            raise ValueError("stored target classification dependency identity changed")
        return {TARGET_CLASSIFICATION_DEPENDENCY_KEY: dict(stored)}
    return {TARGET_CLASSIFICATION_DEPENDENCY_KEY: binding}


install_lazy_exports(
    module_globals=globals(),
    public_exports={
        "build_target_classification_session": (
            "bioetl.composition.bootstrap.assembly.target_classification_runtime",
            "build_target_classification_session",
        ),
    },
    module_name=__name__,
    explicit_exports=__all__,
    cache=True,
)
