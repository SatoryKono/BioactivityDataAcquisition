"""Recover the binding for an interrupted isolated target rehearsal."""

from __future__ import annotations

from dataclasses import MISSING, fields
from pathlib import Path

import orjson

from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.settings_api import Settings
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
    ProfileLoader,
    TablePathResolver,
)
from bioetl.infrastructure.storage.target_rehearsal_binding import (
    _CANONICAL_TARGET_COMPOSITE,
    _rehearsal_future,
    _rehearsal_settings_digest,
    _validate_rehearsal_composite,
)
from iuphar_target_class.stage0.io import sha256_bytes, sha256_file


def _recovery_config_files(
    checked: dict[str, Path], name: str, original_digest: str, candidate_digest: str
) -> tuple[tuple[Path, bytes], tuple[Path, bytes]]:
    """Find both pinned files before, during, or after their rename."""
    live = checked[name]
    original_backup = checked["backup"] / ("original-" + name)
    candidate = checked["candidate_" + name]
    displaced = checked["backup"] / ("failed-" + name)
    original = (
        original_backup
        if original_backup.exists() or original_backup.is_symlink()
        else live
    )
    if not candidate.exists() and not candidate.is_symlink():
        candidate = displaced if displaced.exists() or displaced.is_symlink() else live
    snapshots: list[tuple[Path, bytes]] = []
    for path, digest in ((original, original_digest), (candidate, candidate_digest)):
        if path.is_symlink() or not path.is_file():
            raise ValueError(
                "recovery configuration bytes differ from the prepared occurrence"
            )
        payload = path.read_bytes()
        if sha256_bytes(payload) != digest:
            raise ValueError(
                "recovery configuration bytes differ from the prepared occurrence"
            )
        snapshots.append((path, payload))
    return snapshots[0], snapshots[1]


def _require_isolated_recovery_layout(
    checked: dict[str, Path],
    *,
    root: Path,
    copied: Path,
    settings: Settings,
) -> None:
    if (
        not copied.is_relative_to(root)
        or checked["config"] != copied / _CANONICAL_TARGET_ENTITY
        or (
            "composite_config" in checked
            and checked["composite_config"] != copied / _CANONICAL_TARGET_COMPOSITE
        )
        or not settings.test_mode
        or not settings.data_dir.resolve().is_relative_to(root)
    ):
        raise ValueError("recovery requires its isolated copied configs and data")


def _load_recovery_journal(checked: dict[str, Path]) -> dict[str, object]:
    state = orjson.loads((checked["backup"] / "journal.json").read_bytes())
    if (
        not isinstance(state, dict)
        or state.get("artifact") != "bioetl_target_migration"
        or state.get("schema_version") != 2
        or state.get("phase") not in {"promoting", "promoted", "rolled_back"}
        or (
            state.get("phase") == "rolled_back"
            and (state.get("source_profile"), state.get("destination_profile"))
            != ("V31", "V34")
        )
        or state.get("paths") != {key: str(value) for key, value in checked.items()}
    ):
        raise ValueError("recovery journal does not match the isolated occurrence")
    return state


def _require_recovery_pins(state: dict[str, object]) -> None:
    pins = state.get("rehearsal_table_pins")
    table_names = ("silver", "gold", "composite_silver", "composite_gold")
    if (
        not isinstance(pins, dict)
        or set(pins)
        != {prefix + name for prefix in ("", "candidate_") for name in table_names}
        or any(
            not isinstance(pin, dict)
            or not isinstance(pin.get("table_id"), str)
            or not pin["table_id"]
            or type(pin.get("version")) is not int
            or pin["version"] < 0
            for pin in pins.values()
        )
    ):
        raise ValueError("recovery journal has invalid table pins")


def _load_recovery_binding(state: dict[str, object]) -> TargetDeploymentBinding:
    record = state.get("deployment_binding")
    definitions = fields(TargetDeploymentBinding)
    required = {field.name for field in definitions if field.default is MISSING}
    if (
        not isinstance(record, dict)
        or not required <= set(record) <= {field.name for field in definitions}
        or any(not isinstance(value, str) for value in record.values())
    ):
        raise ValueError("recovery journal has an invalid rehearsal binding")
    return TargetDeploymentBinding(**record)


_ERR_RECOVERY_BINDING = "recovery binding differs from the prepared occurrence"


def _require_dict_field(state: dict[str, object], name: str) -> dict[str, object]:
    value = state.get(name, {})
    if not isinstance(value, dict):
        raise ValueError(_ERR_RECOVERY_BINDING)
    return value


def _require_recovery_role_roots(
    binding: TargetDeploymentBinding, *, workspace: Path, root: Path
) -> None:
    if (
        binding.role != "rehearsal"
        or binding.approved_workspace != str(workspace)
        or binding.rehearsal_root != str(root)
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)


def _require_recovery_table_paths(
    binding: TargetDeploymentBinding, checked: dict[str, Path]
) -> None:
    if (
        binding.config_path != str(checked["config"])
        or binding.silver_path != str(checked["silver"])
        or binding.gold_path != str(checked["gold"])
        or binding.composite_silver_path != str(checked["composite_silver"])
        or binding.composite_gold_path != str(checked["composite_gold"])
        or binding.composite_config_path != str(checked["composite_config"])
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)


def _require_recovery_hash_fields(
    binding: TargetDeploymentBinding,
    *,
    checked: dict[str, Path],
    workspace: Path,
    original_hashes: dict[str, object],
    candidate_hashes: dict[str, object],
    validation: dict[str, object],
    dependencies: dict[str, object],
) -> None:
    if original_hashes.get("config") != {
        ".": binding.original_config_sha256
    } or candidate_hashes.get("config") != {".": binding.deployment_config_sha256}:
        raise ValueError(_ERR_RECOVERY_BINDING)
    composite_config = checked["composite_config"]
    if (
        original_hashes.get("composite_config")
        != {".": binding.composite_config_sha256}
        or candidate_hashes.get("composite_config")
        != {".": binding.candidate_composite_config_sha256}
        or validation.get("profile_sha256") != binding.profile_sha256
        or dependencies.get(composite_config.relative_to(workspace).as_posix())
        != binding.composite_config_sha256
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)


def _require_recovery_binding_match(
    binding: TargetDeploymentBinding,
    *,
    checked: dict[str, Path],
    workspace: Path,
    root: Path,
    copied: Path,
    settings: Settings,
    state: dict[str, object],
) -> None:
    original_hashes = _require_dict_field(state, "original_hashes")
    candidate_hashes = _require_dict_field(state, "candidate_hashes")
    validation = _require_dict_field(state, "validation")
    dependencies = _require_dict_field(state, "dependencies")
    _require_recovery_role_roots(binding, workspace=workspace, root=root)
    _require_recovery_table_paths(binding, checked)
    _require_recovery_hash_fields(
        binding,
        checked=checked,
        workspace=workspace,
        original_hashes=original_hashes,
        candidate_hashes=candidate_hashes,
        validation=validation,
        dependencies=dependencies,
    )
    digest = _rehearsal_settings_digest(
        checked,
        settings=settings,
        configs_root=copied,
        rehearsal_root=root,
        workspace=workspace,
    )
    if binding.settings_sha256 != digest:
        raise ValueError(_ERR_RECOVERY_BINDING)


def _require_recovery_configurations(
    binding: TargetDeploymentBinding,
    *,
    checked: dict[str, Path],
    active: Path,
    copied: Path,
    settings: Settings,
    load_profile: ProfileLoader,
    resolve_table_paths: TablePathResolver,
) -> None:
    (original, _), (candidate, _) = _recovery_config_files(
        checked,
        "config",
        binding.original_config_sha256,
        binding.deployment_config_sha256,
    )
    (
        (composite_original, composite_original_bytes),
        (
            composite_candidate,
            composite_candidate_bytes,
        ),
    ) = _recovery_config_files(
        checked,
        "composite_config",
        binding.composite_config_sha256,
        binding.candidate_composite_config_sha256,
    )
    if (
        sha256_file(active / _CANONICAL_TARGET_ENTITY) != binding.original_config_sha256
        or sha256_file(active / _CANONICAL_TARGET_COMPOSITE)
        != binding.composite_config_sha256
    ):
        raise ValueError("recovery original configurations differ from active bytes")
    future, deployment_digest = _rehearsal_future(
        {**checked, "config": original, "candidate_config": candidate}, active
    )
    profile = load_profile(future)
    assay = load_pipeline_config_uncached("chembl_assay", configs_root=copied)
    if (
        profile is None
        or profile.profile_sha256 != binding.profile_sha256
        or deployment_digest != binding.deployment_config_sha256
        or tuple(path.resolve() for path in resolve_table_paths(settings, future))
        != (checked["silver"], checked["gold"])
        or resolve_table_paths(settings, assay)[1].resolve() != checked["assay"]
        or _validate_rehearsal_composite(
            composite_original,
            composite_candidate,
            configs_root=copied,
            settings=settings,
            loader_root=active,
            original_payload=composite_original_bytes,
            candidate_payload=composite_candidate_bytes,
        )
        != (checked["composite_silver"], checked["composite_gold"])
    ):
        raise ValueError("recovery configurations differ from the prepared occurrence")


def _recovery_source_digest(
    state: dict[str, object], record: TargetDeploymentBinding, *, active: Path
) -> str:
    """Return the source digest an interrupted occurrence may be recovered from.

    A V31 to V34 occurrence prepared before the historical source pin recorded the
    canonical bytes that were active at preparation time. Recovery finishes that
    occurrence from the digest the journal itself recorded instead of rewriting
    that evidence. Preparation stays strict: a new rehearsal still has to present
    the pinned historical source bytes.
    """
    if state.get("destination_profile") == "V34":
        return record.original_config_sha256
    return sha256_file(active / _CANONICAL_TARGET_ENTITY)


def _recover_v31_binding(
    state: dict[str, object],
    checked: dict[str, Path],
    *,
    workspace: Path,
    root: Path,
    copied: Path,
    active: Path,
    settings: Settings,
    load_profile: ProfileLoader,
    resolve_table_paths: TablePathResolver,
) -> TargetDeploymentBinding:
    """Reconstruct a pre-composite occurrence using the admitted configuration."""
    if (state.get("source_profile"), state.get("destination_profile")) not in {
        ("V30", "V31"),
        ("V31", "V31"),
        ("V31", "V34"),
    }:
        raise ValueError(_ERR_RECOVERY_BINDING)
    record = _load_recovery_binding(state)
    canonical_digest = _recovery_source_digest(state, record, active=active)
    (original, _), (candidate, _) = _recovery_config_files(
        checked, "config", canonical_digest, record.deployment_config_sha256
    )
    future, candidate_digest = _rehearsal_future(
        {**checked, "config": original, "candidate_config": candidate}, active
    )
    profile = load_profile(future)
    if state.get("destination_profile") == "V34" and (
        future.target_classification is None
        or future.target_classification.to_domain().contract_version != "3.4.0"
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)
    silver, gold = (p.resolve() for p in resolve_table_paths(settings, future))
    assay = load_pipeline_config_uncached("chembl_assay", configs_root=copied)
    if (
        profile is None
        or (silver, gold) != (checked["silver"], checked["gold"])
        or resolve_table_paths(settings, assay)[1].resolve() != checked["assay"]
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)
    binding = TargetDeploymentBinding(
        str(checked["config"]),
        canonical_digest,
        candidate_digest,
        str(silver),
        str(gold),
        profile.profile_sha256,
        _rehearsal_settings_digest(
            checked,
            settings=settings,
            configs_root=copied,
            rehearsal_root=root,
            workspace=workspace,
        ),
        role="rehearsal",
        rehearsal_root=str(root),
        approved_workspace=str(workspace),
    )
    if (
        binding != record
        or _require_dict_field(state, "original_hashes").get("config")
        != {".": canonical_digest}
        or _require_dict_field(state, "candidate_hashes").get("config")
        != {".": candidate_digest}
        or _require_dict_field(state, "validation").get("profile_sha256")
        != profile.profile_sha256
    ):
        raise ValueError(_ERR_RECOVERY_BINDING)
    return binding


def _bind_target_rehearsal_recovery(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    protect_active_resources: ActiveResourceProtector,
    load_profile: ProfileLoader,
    resolve_table_paths: TablePathResolver,
) -> TargetDeploymentBinding:
    """Recover an isolated binding when promotion moved its candidate config.

    The journal is an occurrence record, not evidence of production admission.
    This path is restricted to recovery of an already isolated rehearsal.
    """
    checked = paths.checked(isolated_rehearsal=paths.composite_silver is not None)
    active = resolve_configs_root(active_configs_root).resolve()
    workspace = paths.workspace.resolve(strict=True)
    if workspace != active.parent:
        raise ValueError("rehearsal workspace must match the active config root")
    root = validate_rehearsal_paths(
        checked, workspace=paths.workspace, rehearsal_root=rehearsal_root
    )
    copied = resolve_configs_root(configs_root).resolve()
    _require_isolated_recovery_layout(
        checked, root=root, copied=copied, settings=settings
    )
    protect_active_resources(checked, active)
    state = _load_recovery_journal(checked)
    if "composite_config" not in checked:
        return _recover_v31_binding(
            state,
            checked,
            workspace=workspace,
            root=root,
            copied=copied,
            active=active,
            settings=settings,
            load_profile=load_profile,
            resolve_table_paths=resolve_table_paths,
        )
    _require_recovery_pins(state)
    binding = _load_recovery_binding(state)
    _require_recovery_binding_match(
        binding,
        checked=checked,
        workspace=workspace,
        root=root,
        copied=copied,
        settings=settings,
        state=state,
    )
    _require_recovery_configurations(
        binding,
        checked=checked,
        active=active,
        copied=copied,
        settings=settings,
        load_profile=load_profile,
        resolve_table_paths=resolve_table_paths,
    )
    return binding
