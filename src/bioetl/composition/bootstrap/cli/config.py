"""Bootstrap `ConfigService` for CLI configuration commands."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, cast

from bioetl.application.services.control_plane.effective_config.service import (
    create_effective_config_service,
)
from bioetl.application.services.ops.config_service import ConfigService
from bioetl.application.services.quality.config_dq_service import DQConfigLoaderProtocol
from bioetl.composition.bootstrap.assembly.storage import load_target_runtime_profile
from bioetl.composition.bootstrap.cli import metrics as target_metrics
from bioetl.composition.bootstrap.cli.noop import create_noop_logger
from bioetl.composition.bootstrap.cli.service_builders import (
    build_cli_config_service,
    get_pipeline_yaml_for_dq,
)
from bioetl.composition.factories.dq.composite_validation import (
    resolve_target_table_paths,
)
from bioetl.composition.factories.pipeline.registry import register_all_pipelines
from bioetl.composition.registry_api import PipelineRegistry, create_registry
from bioetl.composition.runtime_builders.config_access import (
    create_dq_config_loader,
    create_pipeline_config_loader,
    get_settings,
    resolve_configs_root,
)
from bioetl.domain.ports import (
    DomainConfigMapperPort,
    PipelineConfigLoaderPort,
    SettingsLoaderPort,
)
from bioetl.infrastructure.config.converters import yaml_config_to_domain
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import _local_path
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    isolate_synthetic_old_dependencies,
)
from bioetl.infrastructure.storage.target_migration_rehearsal_access import (
    read_synthetic_v33_rehearsal,
)
from bioetl.infrastructure.storage.target_migration_synthetic import (
    assert_old_profile_copy_isolation,
    build_synthetic_binding,
    qualify_synthetic_profile_digest,
    recovery_config_pair,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
        LoadedIupharProfile,
    )
    from bioetl.infrastructure.config.settings_api import Settings


def create_registered_pipeline_registry(
    registry: PipelineRegistry | None = None,
) -> PipelineRegistry:
    effective_registry = create_registry() if registry is None else registry
    register_all_pipelines(registry=effective_registry)
    return effective_registry


def bootstrap_config_service(
    *,
    registry: PipelineRegistry | None = None,
    configs_root: Path | None = None,
) -> ConfigService:
    resolved_configs_root = resolve_configs_root(configs_root)
    pipeline_config_loader = create_pipeline_config_loader(resolved_configs_root)
    dq_config_loader = create_dq_config_loader(resolved_configs_root)

    return build_cli_config_service(
        registry=create_registered_pipeline_registry(registry),
        logger_factory=create_noop_logger,
        settings_loader=cast(SettingsLoaderPort, get_settings),
        pipeline_config_loader=cast(PipelineConfigLoaderPort, pipeline_config_loader),
        domain_config_mapper=cast(DomainConfigMapperPort, yaml_config_to_domain),
        pipeline_yaml_getter=partial(
            get_pipeline_yaml_for_dq, pipeline_config_loader=pipeline_config_loader
        ),
        dq_config_loader=cast(DQConfigLoaderProtocol, dq_config_loader),
        effective_config_service_factory=create_effective_config_service,
    )


def bind_target_synthetic_v33_rehearsal(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Resolve a V33 P0 for mechanical tests without admitting it for deployment."""
    return _bind_synthetic_v33(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        recovery=False,
    )


def bind_target_synthetic_v33_recovery(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Reconstruct the original binding without using journal claims as authority."""
    return _bind_synthetic_v33(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        recovery=True,
    )


def _bind_synthetic_v33(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    recovery: bool,
) -> TargetDeploymentBinding:
    workspace = paths.workspace.resolve(strict=True)
    initial = paths.checked(allow_composite=True)
    original_config, candidate_config = (
        recovery_config_pair(initial, workspace)
        if recovery
        else (initial["config"], initial["candidate_config"])
    )
    checked, copied, active = target_metrics._rehearsal_locations(
        paths,
        rehearsal_root,
        configs_root,
        settings,
        active_configs_root,
        allow_composite=True,
        original_config=original_config,
    )
    target_metrics._protect_active_resources(checked, active)
    old_copies = assert_old_profile_copy_isolation(checked, rehearsal_root)
    target_metrics._protect_active_resources({"old_profile_copies": old_copies}, active)
    return _finish_synthetic_bind(
        checked,
        original_config,
        candidate_config,
        workspace,
        rehearsal_root,
        settings,
        copied,
        active,
        recovery,
    )


def _finish_synthetic_bind(
    checked: dict[str, Path],
    original_config: Path,
    candidate_config: Path,
    workspace: Path,
    rehearsal_root: Path,
    settings: Settings,
    copied: Path,
    active: Path,
    recovery: bool,
) -> TargetDeploymentBinding:
    original = target_metrics._entity_document(original_config)
    candidate = target_metrics._entity_document(candidate_config)
    if target_metrics._without_classification(
        original
    ) != target_metrics._without_classification(candidate):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast(target_metrics.EntityDocument, candidate["pipeline"])
    classification = TargetClassificationYamlConfig.model_validate(
        pipeline.get("target_classification")
    )
    if (
        classification.mode != "enrich"
        or classification.to_domain().contract_version != "3.3.0"
    ):
        raise ValueError("synthetic V33 rehearsal requires enrich contract 3.3.0")
    baseline = load_pipeline_config_uncached(
        "chembl_target", configs_root=active if recovery else copied
    )
    future = resolve_target_classification_profile(
        baseline.model_copy(update={"target_classification": classification})
    ).resolved_yaml_config
    domain = future.target_classification.to_domain()
    profile_path = _local_path(
        workspace, domain.snapshot_manifest or "", base=workspace
    )
    if not profile_path.is_relative_to(rehearsal_root.resolve(strict=True)):
        raise ValueError("synthetic rehearsal profile escapes the rehearsal root")
    profile_digest = domain.snapshot_manifest_sha256 or ""
    if not recovery:
        profile_digest = qualify_synthetic_profile_digest(
            profile_path=profile_path,
            profile_digest=profile_digest,
            workspace=workspace,
            rehearsal_root=rehearsal_root,
            checked=checked,
            load_profile_bytes=lambda: load_target_runtime_profile(
                future, require_new_admission=False, dependency_root=workspace
            ),
        )
    silver, gold = resolve_target_table_paths(settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("rehearsal resolves different physical target destinations")
    original_digest = sha256_file(original_config)
    if not recovery:
        isolate_synthetic_old_dependencies(
            workspace=workspace,
            config=active / "entities/chembl/target.yaml",
            config_sha256=original_digest,
            rehearsal_root=rehearsal_root,
            create=True,
        )
        if sha256_file(original_config) != original_digest:
            raise ValueError("rehearsal old configuration changed during binding")
    settings_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "data_dir": str(settings.data_dir.resolve()),
                "configs_root": str(copied),
                "silver": str(silver.resolve()),
                "gold": str(gold.resolve()),
                "role": "rehearsal",
                "qualification": "synthetic",
                "rehearsal_root": str(rehearsal_root.resolve()),
                "approved_workspace": str(workspace),
            }
        )
    )
    return build_synthetic_binding(
        checked=checked,
        original_config=original_config,
        candidate_config=candidate_config,
        workspace=workspace,
        rehearsal_root=rehearsal_root,
        silver=silver,
        gold=gold,
        profile_digest=profile_digest,
        settings_digest=settings_digest,
    )


@contextmanager
def read_synthetic_v33_old_profile(
    paths: TargetMigrationPaths, *, deployment: TargetDeploymentBinding
) -> Iterator[tuple[Mapping[str, Path], LoadedIupharProfile | None]]:
    """Load the old profile from the restored closure while holding the reader lock."""
    with read_synthetic_v33_rehearsal(paths, deployment=deployment) as visible:
        config_path = visible["config"]
        if sha256_file(config_path) != deployment.original_config_sha256:
            raise ValueError("old-profile replay requires the original configuration")
        configs_root = config_path.parents[2]
        if config_path != configs_root / "entities/chembl/target.yaml":
            raise ValueError("old-profile replay requires the bound target config")
        config = load_pipeline_config_uncached(
            "chembl_target", configs_root=configs_root
        )
        classification = config.target_classification
        pipeline = cast(
            target_metrics.EntityDocument,
            target_metrics._entity_document(config_path)["pipeline"],
        )
        declared = TargetClassificationYamlConfig.model_validate(
            pipeline.get("target_classification", {})
        )
        if classification != declared:
            raise ValueError("old-profile replay classification is not bound by YAML")
        if classification.mode == "off":
            yield visible, None
            return
        workspace = paths.workspace.resolve(strict=True)
        source = _local_path(
            workspace, classification.snapshot_manifest or "", base=workspace
        )
        copied = _local_path(
            workspace,
            str(
                Path(deployment.rehearsal_root)
                / ".synthetic-old-profile-closure"
                / source.relative_to(workspace)
            ),
            base=workspace,
        )
        restored = config.model_copy(
            update={
                "target_classification": classification.model_copy(
                    update={"snapshot_manifest": str(copied)}
                )
            }
        )
        yield visible, load_target_runtime_profile(restored, dependency_root=workspace)
