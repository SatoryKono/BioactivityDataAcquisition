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
from bioetl.infrastructure.storage.target_migration_dependencies import (
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import _save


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
            )
        if not _matches_hashes(staged, name, state["original_hashes"][name]):
            raise ValueError("staged rollback backup bytes changed")
        _rename_no_replace(staged, live)


def _restore_pairs(paths: dict[str, Path], state: TargetMigrationJournal) -> None:
    """Restore verified originals; preserve candidates and prepared copies."""
    backup = paths["backup"]
    _verify_restore_pairs(paths, state)
    restored = state.setdefault("restored", [])
    for name in reversed(state["moved"]):
        if name in restored:
            continue
        source = _restore_source(paths, state, name)
        if source == "original":
            _restore_original_pair(paths, state, name)
        elif source == "copy":
            _restore_copy_pair(paths, state, name)
        restored.append(name)
        _save(backup, state)
    state["phase"] = "rolled_back"
    _save(backup, state)


def _restore_dependencies(
    paths: TargetMigrationPaths, state: TargetMigrationJournal
) -> None:
    """Restore pinned dependency bytes before reactivating their configuration."""
    restored = state.setdefault("restored_dependencies", [])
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
        if destination.exists():
            verify_target_dependencies(workspace, {relative: digest})
        else:
            # Exclusive publication never overwrites a concurrent replacement.
            if not publish_bytes_if_absent(
                destination, source.read_bytes(), trusted_base=workspace
            ):
                verify_target_dependencies(workspace, {relative: digest})
        if relative not in restored:
            restored.append(relative)
            _save(backup, state)
