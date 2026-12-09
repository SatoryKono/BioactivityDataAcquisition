"""Bind isolated target migration rehearsals and protect active resources."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import cast

import yaml

from bioetl.infrastructure.config.composite_config_api import (
    load_composite_config,
    merge_external_dq_overrides,
    merge_external_shared_policy,
    resolve_composite_gold_schema,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.composite_config import (
    validate_composite_config_payload,
)
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_binding import (
    _CANONICAL_TARGET_ENTITY,
    ActiveResourceProtector,
    CompositePathConfig,
    EntityDocument,
    ProfileLoader,
    SettingsLoader,
    TablePathResolver,
    _composite_paths,
    _entity_document,
    _rehearsal_source_digest,
    _require_enrich_v31,
    _without_classification,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

_CANONICAL_TARGET_COMPOSITE = "composites/target.yaml"
_COMPOSITE_SILVER = "composite_silver"
_COMPOSITE_GOLD = "composite_gold"
_COMPOSITE_CONFIG = "composite_config"
_CANDIDATE_COMPOSITE_CONFIG = "candidate_composite_config"
_ERR_COMPLETE_COMPOSITE_YAML = (
    "rehearsal composite configuration must be a complete YAML"
)
_GOLD_CONTRACT_VERSION = "gold_contract_version"
_GOLD_CONTRACT_120 = "1.2.0"
_PIPELINE_TARGET = "chembl_target"
_PIPELINE_ASSAY = "chembl_assay"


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
    _require_copied_composite_alignment(checked, copied=copied, active=active)
    if not settings.test_mode or not settings.data_dir.resolve().is_relative_to(root):
        raise ValueError(
            "rehearsal requires explicit isolated test_mode storage settings"
        )
    return checked, copied, active


def _require_copied_composite_alignment(
    checked: dict[str, Path], *, copied: Path, active: Path
) -> None:
    if _COMPOSITE_SILVER not in checked:
        return
    if checked[_COMPOSITE_CONFIG] != copied / _CANONICAL_TARGET_COMPOSITE:
        raise ValueError("rehearsal must load its copied composite configuration")
    if sha256_file(active / _CANONICAL_TARGET_COMPOSITE) != sha256_file(
        checked[_COMPOSITE_CONFIG]
    ):
        raise ValueError("rehearsal composite configuration must equal active bytes")


def _rehearsal_future(
    checked: dict[str, Path], configs_root: Path
) -> tuple[PipelineYamlConfig, str]:
    original = _entity_document(checked["config"])
    candidate = checked["candidate_config"]
    payload = candidate.read_bytes()
    deployment = _entity_document(candidate, payload=payload)
    if _without_classification(original) != _without_classification(deployment):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast("EntityDocument", deployment["pipeline"])
    if _COMPOSITE_SILVER in checked:
        classification = TargetClassificationYamlConfig.model_validate(
            pipeline.get("target_classification")
        )
        if (
            classification.mode != "enrich"
            or classification.to_domain().contract_version != "3.3.0"
        ):
            raise ValueError("four-table rehearsal requires enrich contract 3.3.0")
    else:
        requested = pipeline.get("target_classification")
        if isinstance(requested, dict) and requested.get("table_contract") == "3.4.0":
            classification = TargetClassificationYamlConfig.model_validate(requested)
            original_pipeline = cast("EntityDocument", original["pipeline"])
            source = TargetClassificationYamlConfig.model_validate(
                original_pipeline.get("target_classification")
            )
            if (
                classification.mode != "enrich"
                or source.mode != "enrich"
                or source.table_contract != "3.1.0"
            ):
                raise ValueError(
                    "standalone V34 rehearsal requires explicit V31 enrich"
                )
        else:
            classification = _require_enrich_v31(pipeline)
    baseline = load_pipeline_config_uncached(
        _PIPELINE_TARGET, configs_root=configs_root
    )
    future = baseline.model_copy(update={"target_classification": classification})
    resolved = resolve_target_classification_profile(future).resolved_yaml_config
    return resolved, sha256_bytes(payload)


def _composite_target_paths(
    settings: Settings, configs_root: Path
) -> tuple[Path, Path]:
    config = load_composite_config("target", configs_root=configs_root)
    return _composite_paths(settings, config)


def _load_complete_composite_yaml(
    path: Path, *, payload: bytes | None = None
) -> dict[str, object]:
    document = yaml.safe_load(path.read_bytes() if payload is None else payload)
    if not isinstance(document, dict) or not isinstance(
        document.get("composite"), dict
    ):
        raise ValueError(_ERR_COMPLETE_COMPOSITE_YAML)
    return document


def _require_gold_contract_only_change(
    old: dict[str, object], future: dict[str, object]
) -> None:
    composite = future["composite"]
    if not isinstance(composite, dict) or composite.get(_GOLD_CONTRACT_VERSION) != (
        _GOLD_CONTRACT_120
    ):
        raise ValueError("rehearsal composite Gold contract must be 1.2.0")
    expected = deepcopy(old)
    expected_composite = expected["composite"]
    assert isinstance(expected_composite, dict)
    expected_composite[_GOLD_CONTRACT_VERSION] = _GOLD_CONTRACT_120
    if yaml.safe_dump(expected, sort_keys=True) != yaml.safe_dump(
        future, sort_keys=True
    ):
        raise ValueError("composite YAML may change only gold_contract_version")


def _merged_composite_domains(
    old: dict[str, object], future: dict[str, object], configs_root: Path
) -> list[CompositePathConfig]:
    merged: list[CompositePathConfig] = []
    canonical = configs_root / _CANONICAL_TARGET_COMPOSITE
    for document in (old, future):
        payload = deepcopy(document)
        merge_external_shared_policy(payload, canonical)
        merge_external_dq_overrides(payload, canonical)
        merged.append(validate_composite_config_payload(payload).to_domain())
    return merged


def _require_composite_gold_schemas(*configs: CompositePathConfig) -> None:
    for config in configs:
        version = config.gold_contract_version
        if resolve_composite_gold_schema("target", version=version) is None:
            raise ValueError("rehearsal composite Gold schema is unavailable")


def _validate_rehearsal_composite(
    original: Path,
    candidate: Path,
    *,
    configs_root: Path,
    settings: Settings,
    loader_root: Path | None = None,
    original_payload: bytes | None = None,
    candidate_payload: bytes | None = None,
) -> tuple[Path, Path]:
    """Validate the two YAML documents and their effective Gold contracts."""
    old = _load_complete_composite_yaml(original, payload=original_payload)
    future = _load_complete_composite_yaml(candidate, payload=candidate_payload)
    _require_gold_contract_only_change(old, future)

    # Resolve external policy relative to the future canonical location, not
    # the arbitrary candidate/backup file location, just as the loader does.
    old_config = validate_composite_config_payload(old).to_domain()
    future_config = validate_composite_config_payload(future).to_domain()
    merged = _merged_composite_domains(old, future, configs_root)
    loaded = load_composite_config("target", configs_root=loader_root or configs_root)
    _require_composite_gold_schemas(old_config, loaded, future_config, *merged)
    source_paths = _composite_paths(settings, merged[0])
    if any(
        _composite_paths(settings, config) != source_paths
        for config in (loaded, merged[1])
    ):
        raise ValueError("rehearsal changes composite target destinations")
    return source_paths


def _protect_active_resources(
    checked: dict[str, Path],
    active_configs_root: Path,
    *,
    load_settings: SettingsLoader,
    resolve_table_paths: TablePathResolver,
) -> None:
    settings = load_settings()
    target = load_pipeline_config_uncached(
        _PIPELINE_TARGET, configs_root=active_configs_root
    )
    assay = load_pipeline_config_uncached(
        _PIPELINE_ASSAY, configs_root=active_configs_root
    )
    composite = (
        _composite_target_paths(settings, active_configs_root)
        if _COMPOSITE_SILVER in checked
        else ()
    )
    protected = tuple(
        path.resolve()
        for path in (
            active_configs_root / _CANONICAL_TARGET_ENTITY,
            active_configs_root / _CANONICAL_TARGET_COMPOSITE,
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
    if _COMPOSITE_SILVER in checked:
        identity["assay"] = str(checked["assay"])
        identity["composite"] = [
            str(checked[_COMPOSITE_SILVER]),
            str(checked[_COMPOSITE_GOLD]),
        ]
    return sha256_bytes(canonical_json_bytes(identity))


def _resolve_rehearsal_composite(
    checked: dict[str, Path],
    *,
    copied: Path,
    settings: Settings,
    resolve_table_paths: TablePathResolver,
) -> tuple[tuple[Path, Path] | tuple[()], str]:
    if _COMPOSITE_SILVER not in checked:
        return (), ""
    candidate = checked[_CANDIDATE_COMPOSITE_CONFIG]
    payload = candidate.read_bytes()
    composite = _validate_rehearsal_composite(
        checked[_COMPOSITE_CONFIG],
        candidate,
        configs_root=copied,
        settings=settings,
        candidate_payload=payload,
    )
    assay = load_pipeline_config_uncached(_PIPELINE_ASSAY, configs_root=copied)
    assay_gold = resolve_table_paths(settings, assay)[1].resolve()
    if assay_gold != checked["assay"]:
        raise ValueError("rehearsal resolves a different physical assay destination")
    if composite != (checked[_COMPOSITE_SILVER], checked[_COMPOSITE_GOLD]):
        raise ValueError("rehearsal resolves different composite target destinations")
    return composite, sha256_bytes(payload)


def _rehearsal_binding(
    checked: dict[str, Path],
    *,
    silver: Path,
    gold: Path,
    profile_sha256: str,
    settings_digest: str,
    rehearsal_root: Path,
    workspace: Path,
    composite: tuple[Path, Path] | tuple[()],
    source_digest: str,
    candidate_config_sha256: str,
    candidate_composite_config_sha256: str,
) -> TargetDeploymentBinding:
    composite_config = checked[_COMPOSITE_CONFIG] if composite else None
    return TargetDeploymentBinding(
        str(checked["config"]),
        source_digest,
        candidate_config_sha256,
        str(silver.resolve()),
        str(gold.resolve()),
        profile_sha256,
        settings_digest,
        role="rehearsal",
        rehearsal_root=str(rehearsal_root.resolve()),
        approved_workspace=str(workspace.resolve()),
        composite_silver_path=str(composite[0]) if composite else "",
        composite_gold_path=str(composite[1]) if composite else "",
        composite_config_path=str(composite_config) if composite_config else "",
        composite_config_sha256=sha256_file(composite_config)
        if composite_config
        else "",
        candidate_composite_config_sha256=candidate_composite_config_sha256,
    )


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
    future, candidate_config_sha256 = _rehearsal_future(checked, copied)
    historical_v31 = (
        future.target_classification is not None
        and future.target_classification.table_contract == "3.4.0"
    )
    source_digest = _rehearsal_source_digest(active, historical_v31=historical_v31)
    if sha256_file(checked["config"]) != source_digest:
        raise ValueError("rehearsal old configuration must equal the canonical bytes")
    profile = load_profile(future)
    if profile is None:
        raise ValueError("rehearsal has no admitted profile")
    silver, gold = resolve_table_paths(settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("rehearsal resolves different physical target destinations")
    if historical_v31:
        assay = load_pipeline_config_uncached(_PIPELINE_ASSAY, configs_root=copied)
        if resolve_table_paths(settings, assay)[1].resolve() != checked["assay"]:
            raise ValueError(
                "rehearsal resolves a different physical assay destination"
            )
    composite, candidate_composite_config_sha256 = _resolve_rehearsal_composite(
        checked,
        copied=copied,
        settings=settings,
        resolve_table_paths=resolve_table_paths,
    )
    settings_digest = _rehearsal_settings_digest(
        checked,
        settings=settings,
        configs_root=copied,
        rehearsal_root=rehearsal_root,
        workspace=paths.workspace,
    )
    return _rehearsal_binding(
        checked,
        silver=silver,
        gold=gold,
        profile_sha256=profile.profile_sha256,
        settings_digest=settings_digest,
        rehearsal_root=rehearsal_root,
        workspace=paths.workspace,
        composite=composite,
        source_digest=source_digest,
        candidate_config_sha256=candidate_config_sha256,
        candidate_composite_config_sha256=candidate_composite_config_sha256,
    )
