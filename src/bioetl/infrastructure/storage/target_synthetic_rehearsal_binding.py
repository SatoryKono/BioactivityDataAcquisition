"""Resolve trusted bindings for isolated synthetic target V33 rehearsals."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import cast

import yaml

from bioetl.infrastructure.adapters.iuphar._receipt_validation import (
    validate_adapter_compatibility,
)
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    LoadedIupharProfile,
)
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.config.config_root import (
    resolve_configs_root,
    resolve_repo_relative_path,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.settings_api import Settings, get_settings
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import _local_path
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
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
from bioetl.infrastructure.storage.target_table_paths import resolve_target_table_paths
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

EntityDocument = dict[str, object]
_CANONICAL_TARGET_ENTITY = "entities/chembl/target.yaml"


def _entity_document(path: Path) -> EntityDocument:
    value = yaml.safe_load(path.read_bytes())
    if not isinstance(value, dict) or not isinstance(value.get("pipeline"), dict):
        raise ValueError("migration configuration must be a complete entity YAML")
    return cast(EntityDocument, value)


def _without_classification(document: EntityDocument) -> EntityDocument:
    value = deepcopy(document)
    cast(EntityDocument, value["pipeline"]).pop("target_classification", None)
    return value


def _load_runtime_profile(
    config: PipelineYamlConfig,
    *,
    require_new_admission: bool = True,
    dependency_root: Path | None = None,
) -> LoadedIupharProfile | None:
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
        profile, table_contract=classification.contract_version
    )
    return profile


def _protect_active_resources(
    checked: dict[str, Path], active_configs_root: Path
) -> None:
    from bioetl.infrastructure.storage.target_table_paths import (
        resolve_layer_storage_roots,
    )

    settings = get_settings()
    target = load_pipeline_config_uncached(
        "chembl_target", configs_root=active_configs_root
    )
    assay = load_pipeline_config_uncached(
        "chembl_assay", configs_root=active_configs_root
    )
    composite = load_composite_config("target", configs_root=active_configs_root)
    _, silver_root, gold_root = resolve_layer_storage_roots(settings, target)
    workspace = active_configs_root.parent
    protected = tuple(
        path.resolve()
        for path in (
            active_configs_root / _CANONICAL_TARGET_ENTITY,
            settings.data_dir,
            silver_root,
            gold_root,
            *resolve_target_table_paths(settings, target),
            resolve_target_table_paths(settings, assay)[1],
            workspace / composite.merge.output_silver_path,
            workspace / composite.merge.output_gold_path,
        )
    )
    for path in checked.values():
        if any(
            path == item or path.is_relative_to(item) or item.is_relative_to(path)
            for item in protected
        ):
            raise ValueError(
                "rehearsal resources overlap active canonical data/configuration"
            )


def _rehearsal_locations(
    paths: TargetMigrationPaths,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    *,
    allow_composite: bool = False,
    original_config: Path | None = None,
    expected_original_sha256: str | None = None,
) -> tuple[dict[str, Path], Path, Path]:
    checked = paths.checked(allow_composite=allow_composite)
    active = resolve_configs_root(active_configs_root).resolve()
    if paths.workspace.resolve() != active.parent:
        raise ValueError(
            "rehearsal workspace must match the active repository/config root"
        )
    root = validate_rehearsal_paths(
        checked, workspace=paths.workspace, rehearsal_root=rehearsal_root
    )
    copied = resolve_configs_root(configs_root).resolve()
    if not copied.is_relative_to(root) or checked["config"] != (
        copied / _CANONICAL_TARGET_ENTITY
    ):
        raise ValueError("rehearsal must load its copied configs tree")
    canonical = active / _CANONICAL_TARGET_ENTITY
    source_config = checked["config"] if original_config is None else original_config
    expected = expected_original_sha256 or sha256_file(canonical)
    if expected != sha256_file(source_config):
        raise ValueError(
            "rehearsal old configuration must equal the active canonical bytes"
        )
    if not settings.test_mode or not settings.data_dir.resolve().is_relative_to(root):
        raise ValueError(
            "rehearsal requires explicit isolated test_mode storage settings"
        )
    return checked, copied, active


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
        recovery_binding=None,
        recovery=False,
    )


def bind_target_synthetic_v33_recovery(
    paths: TargetMigrationPaths,
    *,
    recovery_binding: TargetDeploymentBinding | None = None,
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
        recovery_binding=recovery_binding,
        recovery=True,
    )


def _bind_synthetic_v33(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    recovery_binding: TargetDeploymentBinding | None,
    recovery: bool,
) -> TargetDeploymentBinding:
    workspace = paths.workspace.resolve(strict=True)
    initial = paths.checked(allow_composite=True)
    original_config, candidate_config = initial["config"], initial["candidate_config"]
    if recovery:
        expected_digest = (
            recovery_binding.deployment_config_sha256 if recovery_binding else None
        )
        original_config, candidate_config = recovery_config_pair(
            initial, workspace, expected_candidate_sha256=expected_digest
        )
    checked, copied, active = _rehearsal_locations(
        paths,
        rehearsal_root,
        configs_root,
        settings,
        active_configs_root,
        allow_composite=True,
        original_config=original_config,
        expected_original_sha256=(
            recovery_binding.original_config_sha256 if recovery_binding else None
        ),
    )
    _protect_active_resources(checked, active)
    old_copies = assert_old_profile_copy_isolation(checked, rehearsal_root)
    _protect_active_resources({"old_profile_copies": old_copies}, active)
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
        recovery_binding,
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
    recovery_binding: TargetDeploymentBinding | None,
) -> TargetDeploymentBinding:
    original = _entity_document(original_config)
    candidate = _entity_document(candidate_config)
    if _without_classification(original) != _without_classification(candidate):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast(EntityDocument, candidate["pipeline"])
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
            load_profile_bytes=lambda: _load_runtime_profile(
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
            config=active / _CANONICAL_TARGET_ENTITY,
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
        recovery_binding=recovery_binding,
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
        if config_path != configs_root / _CANONICAL_TARGET_ENTITY:
            raise ValueError("old-profile replay requires the bound target config")
        config = load_pipeline_config_uncached(
            "chembl_target", configs_root=configs_root
        )
        classification = config.target_classification
        pipeline = cast(
            EntityDocument,
            _entity_document(config_path)["pipeline"],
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
        yield visible, _load_runtime_profile(restored, dependency_root=workspace)


__all__ = [
    "bind_target_synthetic_v33_recovery",
    "bind_target_synthetic_v33_rehearsal",
    "read_synthetic_v33_old_profile",
]
