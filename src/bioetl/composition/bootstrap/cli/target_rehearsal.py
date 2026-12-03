"""Bind isolated target migration rehearsals and protect active resources."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from bioetl.application.composite.helpers.join_planner_identity import (
    table_path_to_name,
)
from bioetl.composition.bootstrap.cli.target_migration import (
    _CANONICAL_TARGET_ENTITY,
    _entity_document,
    _require_enrich_v31,
    _without_classification,
)
from bioetl.composition.runtime_builders.config_access import resolve_configs_root
from bioetl.infrastructure.config.composite_config_api import load_composite_config
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.delta.table_ops import resolve_delta_table_path
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

if TYPE_CHECKING:
    from bioetl.composition.bootstrap.cli.target_migration import (
        ActiveResourceProtector,
        EntityDocument,
        ProfileLoader,
        SettingsLoader,
        TablePathResolver,
    )
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
    )


def _rehearsal_locations(
    paths: TargetMigrationPaths,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
) -> tuple[dict[str, Path], Path, Path]:
    checked = paths.checked(isolated_rehearsal=paths.composite_silver is not None)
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
    if sha256_file(canonical) != sha256_file(checked["config"]):
        raise ValueError(
            "rehearsal old configuration must equal the active canonical bytes"
        )
    if not settings.test_mode or not settings.data_dir.resolve().is_relative_to(root):
        raise ValueError(
            "rehearsal requires explicit isolated test_mode storage settings"
        )
    return checked, copied, active


def _rehearsal_future(
    checked: dict[str, Path], configs_root: Path
) -> PipelineYamlConfig:
    original = _entity_document(checked["config"])
    deployment = _entity_document(checked["candidate_config"])
    if _without_classification(original) != _without_classification(deployment):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast("EntityDocument", deployment["pipeline"])
    if "composite_silver" in checked:
        classification = TargetClassificationYamlConfig.model_validate(
            pipeline.get("target_classification")
        )
        if (
            classification.mode != "enrich"
            or classification.to_domain().contract_version != "3.3.0"
        ):
            raise ValueError("four-table rehearsal requires enrich contract 3.3.0")
    else:
        classification = _require_enrich_v31(pipeline)
    baseline = load_pipeline_config_uncached("chembl_target", configs_root=configs_root)
    future = baseline.model_copy(update={"target_classification": classification})
    return resolve_target_classification_profile(future).resolved_yaml_config


def _composite_target_paths(
    settings: Settings, configs_root: Path
) -> tuple[Path, Path]:
    config = load_composite_config("target", configs_root=configs_root)
    paths = tuple(
        Path(
            resolve_delta_table_path(
                base_path=str(base),
                table_name=table_path_to_name(output),
                flat_structure=False,
            )
        ).resolve()
        for base, output in (
            (settings.silver_path, config.merge.output_silver_path),
            (settings.gold_path, config.merge.output_gold_path),
        )
    )
    return paths[0], paths[1]


def _protect_active_resources(
    checked: dict[str, Path],
    active_configs_root: Path,
    *,
    load_settings: SettingsLoader,
    resolve_table_paths: TablePathResolver,
) -> None:
    settings = load_settings()
    target = load_pipeline_config_uncached(
        "chembl_target", configs_root=active_configs_root
    )
    assay = load_pipeline_config_uncached(
        "chembl_assay", configs_root=active_configs_root
    )
    composite = (
        _composite_target_paths(settings, active_configs_root)
        if "composite_silver" in checked
        else ()
    )
    protected = tuple(
        path.resolve()
        for path in (
            active_configs_root / _CANONICAL_TARGET_ENTITY,
            *resolve_table_paths(settings, target),
            resolve_table_paths(settings, assay)[1],
            *composite,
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


def _rehearsal_settings_digest(
    checked: dict[str, Path],
    *,
    settings: Settings,
    configs_root: Path,
    rehearsal_root: Path,
    workspace: Path,
) -> str:
    identity: dict[str, object] = {
        "data_dir": str(settings.data_dir.resolve()),
        "configs_root": str(configs_root),
        "silver": str(checked["silver"]),
        "gold": str(checked["gold"]),
        "role": "rehearsal",
        "rehearsal_root": str(rehearsal_root.resolve()),
        "approved_workspace": str(workspace.resolve()),
    }
    if "composite_silver" in checked:
        identity["assay"] = str(checked["assay"])
        identity["composite"] = [
            str(checked["composite_silver"]),
            str(checked["composite_gold"]),
        ]
    return sha256_bytes(canonical_json_bytes(identity))


def _bind_target_rehearsal(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    load_profile: ProfileLoader,
    resolve_table_paths: TablePathResolver,
    protect_active_resources: ActiveResourceProtector,
) -> TargetDeploymentBinding:
    """Bind an isolated rehearsal through the real loader and admission."""
    checked, copied, active = _rehearsal_locations(
        paths, rehearsal_root, configs_root, settings, active_configs_root
    )
    protect_active_resources(checked, active)
    future = _rehearsal_future(checked, copied)
    profile = load_profile(future, dependency_root=paths.workspace)
    if profile is None:
        raise ValueError("rehearsal has no admitted profile")
    silver, gold = resolve_table_paths(settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("rehearsal resolves different physical target destinations")
    composite = (
        _composite_target_paths(settings, copied)
        if "composite_silver" in checked
        else ()
    )
    if composite:
        assay = load_pipeline_config_uncached("chembl_assay", configs_root=copied)
        assay_gold = resolve_table_paths(settings, assay)[1].resolve()
        if assay_gold != checked["assay"]:
            raise ValueError(
                "rehearsal resolves a different physical assay destination"
            )
    else:
        assay_gold = None
    if composite and composite != (
        checked["composite_silver"],
        checked["composite_gold"],
    ):
        raise ValueError("rehearsal resolves different composite target destinations")
    settings_digest = _rehearsal_settings_digest(
        checked,
        settings=settings,
        configs_root=copied,
        rehearsal_root=rehearsal_root,
        workspace=paths.workspace,
    )
    composite_config = copied / "composites/target.yaml" if composite else None
    return TargetDeploymentBinding(
        str(checked["config"]),
        sha256_file(checked["config"]),
        sha256_file(checked["candidate_config"]),
        str(silver.resolve()),
        str(gold.resolve()),
        profile.profile_sha256,
        settings_digest,
        role="rehearsal",
        rehearsal_root=str(rehearsal_root.resolve()),
        approved_workspace=str(paths.workspace.resolve()),
        composite_silver_path=str(composite[0]) if composite else "",
        composite_gold_path=str(composite[1]) if composite else "",
        composite_config_path=str(composite_config) if composite_config else "",
        composite_config_sha256=sha256_file(composite_config)
        if composite_config
        else "",
    )
