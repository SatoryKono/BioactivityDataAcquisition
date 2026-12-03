"""Recover the binding for an interrupted isolated target rehearsal."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from typing import TYPE_CHECKING

import orjson

from bioetl.composition.bootstrap.cli.target_migration import _CANONICAL_TARGET_ENTITY
from bioetl.composition.bootstrap.cli.target_rehearsal import _rehearsal_settings_digest
from bioetl.composition.runtime_builders.config_access import resolve_configs_root
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
)

if TYPE_CHECKING:
    from bioetl.composition.bootstrap.cli.target_migration import (
        ActiveResourceProtector,
    )
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
    )


def _bind_target_rehearsal_recovery(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    protect_active_resources: ActiveResourceProtector,
) -> TargetDeploymentBinding:
    """Recover an isolated binding when promotion moved its candidate config.

    The journal is an occurrence record, not evidence of production admission.
    This path is restricted to recovery of an already isolated rehearsal.
    """
    checked = paths.checked(isolated_rehearsal=True)
    active = resolve_configs_root(active_configs_root).resolve()
    workspace = paths.workspace.resolve(strict=True)
    if workspace != active.parent:
        raise ValueError("rehearsal workspace must match the active config root")
    root = validate_rehearsal_paths(
        checked, workspace=paths.workspace, rehearsal_root=rehearsal_root
    )
    copied = resolve_configs_root(configs_root).resolve()
    if (
        not copied.is_relative_to(root)
        or checked["config"] != copied / _CANONICAL_TARGET_ENTITY
        or not settings.test_mode
        or not settings.data_dir.resolve().is_relative_to(root)
    ):
        raise ValueError("recovery requires its isolated copied configs and data")
    protect_active_resources(checked, active)
    state = orjson.loads((checked["backup"] / "journal.json").read_bytes())
    if (
        not isinstance(state, dict)
        or state.get("artifact") != "bioetl_target_migration"
        or state.get("schema_version") != 2
        or state.get("phase") not in {"promoting", "promoted"}
        or state.get("paths") != {key: str(value) for key, value in checked.items()}
    ):
        raise ValueError("recovery journal does not match the isolated occurrence")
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
    record = state.get("deployment_binding")
    if (
        not isinstance(record, dict)
        or set(record) != {field.name for field in fields(TargetDeploymentBinding)}
        or any(not isinstance(value, str) for value in record.values())
    ):
        raise ValueError("recovery journal has an invalid rehearsal binding")
    binding = TargetDeploymentBinding(**record)
    composite_config = copied / "composites/target.yaml"
    original_hashes = state.get("original_hashes", {})
    candidate_hashes = state.get("candidate_hashes", {})
    validation = state.get("validation", {})
    dependencies = state.get("dependencies", {})
    if (
        not isinstance(original_hashes, dict)
        or not isinstance(candidate_hashes, dict)
        or not isinstance(validation, dict)
        or not isinstance(dependencies, dict)
        or binding.role != "rehearsal"
        or binding.approved_workspace != str(workspace)
        or binding.rehearsal_root != str(root)
        or binding.config_path != str(checked["config"])
        or binding.silver_path != str(checked["silver"])
        or binding.gold_path != str(checked["gold"])
        or binding.composite_silver_path != str(checked["composite_silver"])
        or binding.composite_gold_path != str(checked["composite_gold"])
        or binding.composite_config_path != str(composite_config)
        or original_hashes.get("config") != {".": binding.original_config_sha256}
        or candidate_hashes.get("config") != {".": binding.deployment_config_sha256}
        or validation.get("profile_sha256") != binding.profile_sha256
        or dependencies.get(composite_config.relative_to(workspace).as_posix())
        != binding.composite_config_sha256
        or binding.settings_sha256
        != _rehearsal_settings_digest(
            checked,
            settings=settings,
            configs_root=copied,
            rehearsal_root=root,
            workspace=workspace,
        )
    ):
        raise ValueError("recovery binding differs from the prepared occurrence")
    return binding
