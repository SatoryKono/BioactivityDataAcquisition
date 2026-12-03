"""Validation of isolated V33 rehearsal paths, dependencies and table bindings."""

from __future__ import annotations

from pathlib import Path

from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _bundle_names,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _rehearsal_table_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    verify_target_dependencies,
)


def _add_rehearsal_composite_dependency(
    workspace: Path, dependencies: dict[str, str], deployment: TargetDeploymentBinding
) -> None:
    composite_config = Path(deployment.composite_config_path)
    relative = composite_config.relative_to(workspace.resolve()).as_posix()
    if (
        relative in dependencies
        and dependencies[relative] != deployment.composite_config_sha256
    ):
        raise ValueError("composite configuration dependency changed")
    dependencies[relative] = deployment.composite_config_sha256
    verify_target_dependencies(
        workspace, {relative: deployment.composite_config_sha256}
    )


def _verify_rehearsal_backup(
    checked: dict[str, Path],
    pins: dict[str, dict[str, object]],
    hashes: dict[str, dict[str, str]],
) -> None:
    if _rehearsal_table_pins(checked) != pins or any(
        _tree_hashes(checked[name]) != digest for name, digest in hashes.items()
    ):
        raise ValueError("rehearsal tables changed during validation or backup")


def _verify_rehearsal_state(
    state: TargetMigrationJournal,
    names: tuple[str, ...],
    hashes: dict[str, dict[str, str]],
) -> None:
    if any(
        state["original_hashes"][name] != hashes[name]
        or state["candidate_hashes"][name] != hashes["candidate_" + name]
        for name in names
        if name not in {"config", "composite_config"}
    ):
        raise ValueError("rehearsal tables changed after candidate validation")


def _assert_rehearsal_same_filesystem(checked: dict[str, Path]) -> None:
    backup_device = checked["backup"].stat().st_dev
    if any(
        checked[name].stat().st_dev != backup_device
        or checked["candidate_" + name].stat().st_dev != backup_device
        for name in _bundle_names(True)
    ):
        raise ValueError("rehearsal bundle must use one filesystem")


def _validate_rehearsal_bindings(
    checked: dict[str, Path],
    deployment: TargetDeploymentBinding | None,
    validation: dict[str, object],
) -> None:
    from bioetl.infrastructure.storage.target_migration_composite_validation import (
        validate_composite_target_comparison,
        validate_composite_target_v33_bindings,
    )
    from bioetl.infrastructure.storage.target_migration_row_ops import read_delta

    if (
        deployment is None
        or validation.get("profile_sha256") != deployment.profile_sha256
    ):
        raise ValueError("rehearsal candidate profile differs from its binding")
    for name in ("composite_silver", "composite_gold"):
        validate_composite_target_comparison(
            read_delta(checked[name]), read_delta(checked["candidate_" + name])
        )
    validate_composite_target_v33_bindings(
        read_delta(checked["candidate_composite_silver"]),
        read_delta(checked["candidate_composite_gold"]),
        read_delta(checked["candidate_silver"]),
        profile_sha256=deployment.profile_sha256,
    )
    validation["composite_binding"] = {
        "scope": "preserved rows, current profile and Silver/Gold linkage; "
        "replay and hashes not verified"
    }


def _assert_rehearsal_workspace(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    deployment: TargetDeploymentBinding | None,
) -> None:
    if (
        deployment is None
        or deployment.role != "rehearsal"
        or Path(deployment.approved_workspace).resolve() != paths.workspace.resolve()
    ):
        raise ValueError("four-table rehearsal requires its approved workspace")
    validate_rehearsal_paths(
        checked,
        workspace=paths.workspace,
        rehearsal_root=Path(deployment.rehearsal_root),
    )
