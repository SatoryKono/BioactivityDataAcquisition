"""Merge-dependency builders for composite runtime composition."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from pandera.pandas import DataFrameModel

from bioetl.application.composite.helpers.resolver_helper import ResolverHelper
from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
    commit_joined_classification,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.application.composite.join_execution import JoinExecutorService
from bioetl.application.composite.runtime_wiring_api import (
    CoalescePolicyService,
    ColumnOrderService,
    ColumnRenamer,
    ConflictResolverService,
    DependencyJoinerService,
    EnricherAggregator,
    EnricherDeduplicatorService,
    JoinHow,
    JoinKeyNormalizationPolicy,
    JoinKeyResolverService,
    JoinPlannerService,
    JoinPreparationCollaborators,
    MergeService,
    parse_pipeline_name,
    resolve_field_aliases_from_registry,
)
from bioetl.application.services.target_runtime.classification import (
    TargetClassificationRunState,
)
from bioetl.composition.bootstrap.runtime.composite_merge_dependencies_bundle import (
    MergeDependenciesBundle,
)
from bioetl.composition.factories.services.polars_join_adapter import PolarsJoinBridge
from bioetl.composition.runtime_builders.config_access import (
    get_settings,
    resolve_configs_root,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_run_id,
)
from bioetl.domain.composite.strategy import MergeStrategy
from bioetl.domain.mapping.protein_class_target_type import (
    ProteinClassTargetTypeMappingData,
    current_protein_class_target_type_mapping,
    is_protein_class_target_type_mapping_initialized,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
)
from bioetl.infrastructure.config.composite_config_api import (
    build_composite_runtime_policy,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.config.target_classification_profile import (
    select_target_classification_versions,
)
from bioetl.infrastructure.config.protein_class_target_type_loader import (
    ProteinClassTargetTypeMappingLoader,
)
from bioetl.infrastructure.storage import (
    target_composite_candidates as _composite_candidates,
)
from bioetl.infrastructure.storage.target_composite_candidates import (
    CompositeCandidateRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from bioetl.application.composite.helpers.target_classification_replay import (
        CompositeTargetReplayRecorder,
    )
    from bioetl.domain.composite import CompositeConfig
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.config.target_classification_profile import (
        TargetClassificationSchemaProfile,
    )
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
    from bioetl.domain.ports import LoggerPort


def build_merge_dependencies(
    *,
    config: CompositeConfig,
    logger: LoggerPort,
    resolve_join_how: Callable[[MergeStrategy], JoinHow],
    normalization_policies: Mapping[str, JoinKeyNormalizationPolicy],
    system_columns_to_drop: frozenset[str],
    target_type_mapping_data: ProteinClassTargetTypeMappingData | None = None,
) -> MergeDependenciesBundle:
    """Assemble merge-specific collaborators used by MergeService."""
    merge_column_groups = getattr(config.merge, "column_groups", None)
    deduplicator = EnricherDeduplicatorService(logger)
    aggregator = EnricherAggregator(logger)
    renamer = ColumnRenamer(logger)
    order_service = ColumnOrderService(
        logger,
        column_groups=merge_column_groups if merge_column_groups else None,
    )
    coalesce_policy = CoalescePolicyService(logger, order_service=order_service)
    conflict_resolver = ConflictResolverService(
        config.merge,
        logger,
        coalesce_policy,
    )
    resolver_helper = ResolverHelper(
        logger=logger,
        normalization_policies=normalization_policies,
    )
    join_key_resolver = JoinKeyResolverService(
        resolver_helper=resolver_helper,
        parse_pipeline_name=parse_pipeline_name,
    )
    join_service = JoinExecutorService(
        logger=logger,
        join_type_resolver=_create_join_type_resolver(
            config.merge.strategy, resolve_join_how
        ),
    )
    join_executor = PolarsJoinBridge(join_service)
    resolved_mapping = target_type_mapping_data
    if resolved_mapping is None:
        if is_protein_class_target_type_mapping_initialized():
            resolved_mapping = current_protein_class_target_type_mapping()
        elif config.name == "composite_target":
            resolved_mapping = ProteinClassTargetTypeMappingLoader(
                resolve_configs_root()
            ).load()
    dependency_joiner = DependencyJoinerService(
        logger=logger,
        deduplicator=deduplicator,
        renamer=renamer,
        conflict_resolver=conflict_resolver,
        field_alias_resolver=resolve_field_aliases_from_registry,
        join_key_resolver=join_key_resolver,
        join_executor=join_executor,
        system_columns_to_drop=system_columns_to_drop,
    )
    dependency_joiner.bind_target_type_mapping(resolved_mapping)
    join_planner = JoinPlannerService(
        merge_config=config.merge,
        logger=logger,
        preparation=JoinPreparationCollaborators(
            deduplicator=deduplicator,
            aggregator=aggregator,
            renamer=renamer,
            conflict_resolver=conflict_resolver,
        ),
        field_alias_resolver=resolve_field_aliases_from_registry,
        join_key_resolver=join_key_resolver,
        join_executor=join_executor,
        dependency_joiner=dependency_joiner,
    )
    return MergeDependenciesBundle(
        deduplicator=deduplicator,
        aggregator=aggregator,
        renamer=renamer,
        order_service=order_service,
        coalesce_policy=coalesce_policy,
        conflict_resolver=conflict_resolver,
        join_planner=join_planner,
    )


__all__ = ["assemble_composite_target_classification_stage", "build_merge_dependencies"]


def _create_join_type_resolver(
    merge_strategy: MergeStrategy,
    resolve_join_how: Callable[[MergeStrategy], JoinHow],
) -> Callable[[], JoinHow]:
    """Create a join type resolver function for the given merge strategy."""

    return lambda: resolve_join_how(merge_strategy)


def _make_composite_stage(
    request: CompositeCandidateRequest,
) -> CompositeTargetClassification:
    profile = request.profile
    store = LocalTargetClassificationEvidenceStore(
        request.evidence_dir,
        mode="enrich",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=profile.profile_sha256,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    session = TargetClassificationRunState(
        classifier=IupharTargetClassificationAdapter(profile, table_contract="3.3.0"),
        evidence=store,
        mode="enrich",
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
        occurrence_id_factory=lambda: request.attempt_id,
    )
    return CompositeTargetClassification(session, table_contract="3.3.0")


async def build_composite_candidates(
    request: CompositeCandidateRequest,
) -> dict[str, object]:
    """Wire application stage hooks into storage composite candidate publishing."""
    schema = resolve_composite_gold_schema("target", version="1.2.0")
    if schema is None:
        raise ValueError("composite target Gold schema 1.2.0 is required")
    policy = build_composite_runtime_policy()
    return await _composite_candidates.build_composite_candidates(
        request,
        stage=_make_composite_stage(request),
        policy=policy,
        gold_schema=cast(type[DataFrameModel], schema).to_schema(),
        project_gold=project_gold_classification_frame,
        commit_joined=commit_joined_classification,
        dependency_hashes=source_hashes(request.dependency_frames),
        occurrence_id=composite_classification_run_id,
    )


def _validate_composite_gold_version(gold: str | None, physical: str) -> None:
    for g_ver, p_ver in (("1.7.0", "3.7.0"), ("1.6.0", "3.6.0")):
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


def _resolve_composite_target_stage_config(
    config: CompositeConfig,
    binding: Mapping[str, object] | None,
    *,
    resolve_active_config: Callable[[], PipelineYamlConfig],
    hydrate_config: Callable[[Mapping[str, object]], PipelineYamlConfig],
    resolve_profile: Callable[[PipelineYamlConfig], TargetClassificationSchemaProfile],
) -> tuple[PipelineYamlConfig | None, bool]:
    replay_mode = binding.get("replay_mode") if isinstance(binding, Mapping) else None
    if replay_mode not in (None, "historical"):
        raise ValueError(f"unsupported composite target replay_mode: {replay_mode!r}")
    historical = replay_mode == "historical"
    pinned = binding.get("target_config") if isinstance(binding, Mapping) else None
    if historical and not isinstance(pinned, Mapping):
        raise ValueError(
            "historical composite target replay requires a pinned target_config"
        )
    yaml_config = (
        resolve_profile(hydrate_config(pinned)).resolved_yaml_config
        if isinstance(pinned, Mapping)
        else resolve_active_config()
    )
    if historical and yaml_config.target_classification.mode == "off":
        gold_ver = getattr(config, "gold_contract_version", None)
        if (gold_ver, yaml_config.target_classification.table_contract) == (
            "1.1.0",
            "3.0.0",
        ):
            return None, True
        raise ValueError(
            "Composite target cannot replay without a classification stage "
            "unless historical Gold 1.1.0 and Target 3.0.0 are pinned explicitly"
        )
    return yaml_config, historical


def assemble_composite_target_classification_stage(
    config: CompositeConfig,
    *,
    dependency: Mapping[str, object] | None,
    resolve_active_config: Callable[[], PipelineYamlConfig],
    hydrate_config: Callable[[Mapping[str, object]], PipelineYamlConfig],
    resolve_profile: Callable[[PipelineYamlConfig], TargetClassificationSchemaProfile],
    build_session: Callable[..., TargetClassificationRunState | None],
    settings: Settings | None = None,
    dry_run: bool = False,
    replay_capture: CompositeTargetReplayRecorder | None = None,
    reviewed_enzyme_sources: Mapping[str, bytes] | None = None,
) -> CompositeTargetClassification | None:
    """Assemble the joined classifier from the admitted standalone dependency."""
    yaml_config, historical = _resolve_composite_target_stage_config(
        config,
        dependency,
        resolve_active_config=resolve_active_config,
        hydrate_config=hydrate_config,
        resolve_profile=resolve_profile,
    )
    if yaml_config is None:
        return None
    yaml_config.target_classification.to_domain().require_active()
    versions = select_target_classification_versions(yaml_config, None)
    gold_contract_version = getattr(config, "gold_contract_version", None)
    _validate_composite_gold_version(gold_contract_version, versions.composite_physical)
    runtime_settings = settings or get_settings()
    session = build_session(
        yaml_config,
        runtime_settings,
        joined_ec_sources=versions.composite_physical in {"3.5.0", "3.6.0", "3.7.0"},
        reviewed_enzyme_sources=reviewed_enzyme_sources,
        live_composite=None
        if historical or dry_run
        else (
            MergeService._path_to_table_name(config.merge.output_silver_path),
            MergeService._path_to_table_name(config.merge.output_gold_path),
        ),
        composite_contract=gold_contract_version,
        require_new_admission=not historical,
    )
    if session is None:
        raise ValueError("composite_target requires a target classification session")
    return CompositeTargetClassification(
        session,
        table_contract=versions.composite_physical,
        replay_capture=replay_capture,
        gold_contract_version=gold_contract_version,
        target_ec_policy=getattr(config, "target_ec_policy", None),
    )
