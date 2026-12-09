"""Rollback pair and dependency restoration for journaled target migration."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationJournal,
    TargetMigrationPaths,
    _matches_hashes,
    _preserve_displaced,
    _rename_no_replace,
    _restore_source,
    _verify_restore_pairs,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_plan_profiles,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import _save, _sync_copy
from bioetl.infrastructure.storage.target_migration_prepared_checks import (
    _verify_bound_recovery,
)


def _restore_original_pair(
    paths: dict[str, Path], state: TargetMigrationJournal, name: str
) -> None:
    backup = paths["backup"]
    live = paths[name]
    original = backup / ("original-" + name)
    if live.exists() or live.is_symlink():
        _preserve_displaced(
            live,
            backup / ("failed-" + name),
            name,
            state["candidate_hashes"][name],
            allow_damaged=name in state["activated"],
        )
    if not _matches_hashes(original, name, state["original_hashes"][name]):
        raise ValueError("original rollback bytes changed")
    _rename_no_replace(original, live)


def _restore_copy_pair(
    paths: dict[str, Path], state: TargetMigrationJournal, name: str
) -> None:
    # A private staging copy leaves the prepared backup intact. A crash during
    # staging leaves only an ignored temporary directory; retry never trusts or
    # removes an unknown previous staging directory.
    backup = paths["backup"]
    live = paths[name]
    with tempfile.TemporaryDirectory(prefix=f".restore-{name}-", dir=backup) as tmp:
        staged = Path(tmp) / "payload"
        physical_copy = backup / ("copy-" + name)
        if name == "config":
            shutil.copyfile(physical_copy, staged)
        else:
            shutil.copytree(physical_copy, staged)
        if not _matches_hashes(staged, name, state["original_hashes"][name]):
            raise ValueError("staged rollback backup bytes changed")
        if _restore_source(paths, state, name) != "copy":
            raise ValueError("rollback state changed during backup staging")
        if live.exists() or live.is_symlink():
            _preserve_displaced(
                live,
                backup / ("failed-" + name),
                name,
                state["candidate_hashes"][name],
                allow_damaged=False,
            )
        if not _matches_hashes(staged, name, state["original_hashes"][name]):
            raise ValueError("staged rollback backup bytes changed")
        _sync_copy(staged)
        _rename_no_replace(staged, live)


def _restore_pairs(
    paths: dict[str, Path], state: TargetMigrationJournal, *, tables_only: bool = False
) -> None:
    """Restore verified originals; preserve candidates and prepared copies."""
    backup = paths["backup"]
    _verify_restore_pairs(paths, state)
    restored = state.setdefault("restored", [])
    order = list(reversed(state["moved"]))
    if restored and "config" in order and restored[0] != "config":
        order.remove("config")
        order.append("config")
    for name in order:
        if name in restored or (tables_only and name == "config"):
            continue
        source = _restore_source(paths, state, name)
        if source == "original":
            _restore_original_pair(paths, state, name)
        elif source == "copy":
            _restore_copy_pair(paths, state, name)
        restored.append(name)
        _save(backup, state)
    if tables_only:
        return
    state["phase"] = "rolled_back"
    _save(backup, state)


def _verify_or_publish_dependency(
    workspace: Path, destination: Path, source: Path, relative: str, digest: str
) -> bool:
    """Verify an existing dependency or publish its already verified backup."""
    if destination.exists():
        verify_target_dependencies(workspace, {relative: digest})
        return True
    # Exclusive publication protects a concurrent replacement.
    if not publish_bytes_if_absent(
        destination, source.read_bytes(), trusted_base=workspace
    ):
        verify_target_dependencies(workspace, {relative: digest})
    return False


def _restore_dependencies(
    paths: TargetMigrationPaths, state: TargetMigrationJournal
) -> None:
    """Restore pinned dependency bytes before reactivating their configuration."""
    restored = state.setdefault("restored_dependencies", [])
    recorded = set(restored)
    batch_verification = state.get("destination_profile") == "V34"
    pending_verifications = False
    workspace = paths.workspace.resolve(strict=True)
    backup = paths.backup.resolve(strict=True)
    for relative, digest in state["dependencies"].items():
        destination = workspace / relative
        if destination == paths.config.resolve():
            # The promoted config legitimately differs; its verified original
            # is restored by the journaled pair operation below.
            continue
        source = backup / "dependencies" / relative
        if (
            state["dependency_backups"].get(source.relative_to(workspace).as_posix())
            != digest
        ):
            raise ValueError("dependency backup identity differs from the original")
        verify_target_dependencies(
            workspace, {source.relative_to(workspace).as_posix(): digest}
        )
        already_present = _verify_or_publish_dependency(
            workspace, destination, source, relative, digest
        )
        if relative not in recorded:
            restored.append(relative)
            recorded.add(relative)
            # Verifying an existing file has no filesystem side effect and can
            # be repeated after interruption. Persist a new publication promptly.
            if batch_verification and already_present:
                pending_verifications = True
            else:
                _save(backup, state)
                pending_verifications = False
    if pending_verifications:
        _save(backup, state)


def restore_migration_bundle(
    paths: TargetMigrationPaths, checked: dict[str, Path], state: TargetMigrationJournal
) -> None:
    """Compensate table moves even when the dependency closure cannot yet be restored."""
    try:
        verify_target_dependencies(paths.workspace, state["dependency_backups"])
        _restore_dependencies(paths, state)
    except (OSError, ValueError):
        if state["phase"] == "promoting":
            _restore_pairs(checked, state, tables_only=True)
        raise
    _restore_pairs(checked, state)


def _verify_rehearsal_recovery_binding(
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    deployment: TargetDeploymentBinding | None,
) -> None:
    if state.get("destination_profile") == "V34" and (
        deployment is None or deployment.role != "rehearsal"
    ):
        raise ValueError("V34 recovery requires an independent rehearsal binding")
    if deployment is not None and (
        is_synthetic_rehearsal(deployment) or state.get("destination_profile") == "V34"
    ):
        _verify_bound_recovery(checked, state, deployment)


def restore_recorded_bundle(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    deployment: TargetDeploymentBinding | None,
    source_profile: str | None,
    destination_profile: str | None,
) -> TargetMigrationJournal:
    """Validate persisted recovery state and restore beneath the held migration lock."""
    if state.get("schema_version") not in {1, 2}:
        raise ValueError("unsupported target migration journal")
    if deployment is not None:
        if state.get("deployment_binding") != deployment.document():
            raise ValueError("rollback binding differs from the prepared bundle")
    elif state.get("deployment_binding", {}).get("role") == "rehearsal":
        raise ValueError("rehearsal rollback requires an independent binding")
    _assert_plan_profiles(state, source_profile, destination_profile)
    if state["phase"] not in {"promoted", "promoting", "rolled_back"}:
        raise ValueError("migration has no activated bundle to restore")
    if state["paths"] != {k: str(v) for k, v in checked.items()}:
        raise ValueError("rollback paths differ from the prepared bundle")
    validate_rehearsal_dependencies(
        checked,
        state["dependencies"] | state["dependency_backups"],
        workspace=paths.workspace,
        binding=state["deployment_binding"],
    )
    _verify_rehearsal_recovery_binding(checked, state, deployment)
    _verify_restore_pairs(checked, state)
    if state["phase"] == "rolled_back":
        if set(state.get("restored", [])) != set(state["moved"]):
            raise ValueError("rolled back journal has incomplete restored pairs")
        _restore_dependencies(paths, state)
        verify_target_dependencies(paths.workspace, state["dependencies"])
    else:
        restore_migration_bundle(paths, checked, state)
    if state.get("destination_profile") == "V34" and (
        not _matches_hashes(checked["assay"], "assay", state["assay_hashes"])
    ):
        raise ValueError("restored assay bytes differ from the journal")
    return state
