"""Workspace path guards, physical copies and journaled pair restoration."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _JOURNAL_JSON as _JOURNAL_JSON,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _open_directory,
    _save,
)
from iuphar_target_class.stage0.io import sha256_file


@dataclass(frozen=True, slots=True)
class TargetMigrationPaths:
    """Explicit approved workspace and disjoint physical table/config paths."""

    workspace: Path
    silver: Path
    gold: Path
    assay: Path
    config: Path
    candidate_silver: Path
    candidate_gold: Path
    candidate_config: Path
    backup: Path
    composite_silver: Path | None = None
    composite_gold: Path | None = None
    candidate_composite_silver: Path | None = None
    candidate_composite_gold: Path | None = None

    def checked(self, *, allow_composite: bool = False) -> dict[str, Path]:
        composite = (
            self.composite_silver,
            self.composite_gold,
            self.candidate_composite_silver,
            self.candidate_composite_gold,
        )
        has_composite = _check_composite_selection(composite, allow_composite)
        root = self.workspace.resolve(strict=True)
        paths = {
            name: getattr(self, name).absolute()
            for name in (
                "silver",
                "gold",
                "assay",
                "config",
                "candidate_silver",
                "candidate_gold",
                "candidate_config",
                "backup",
            )
        }
        if has_composite:
            paths.update(
                {
                    name: getattr(self, name).absolute()
                    for name in (
                        "composite_silver",
                        "composite_gold",
                        "candidate_composite_silver",
                        "candidate_composite_gold",
                    )
                }
            )
        for path in paths.values():
            _check_path(path, root)
        # Canonicalize only after inspecting the caller's path and ancestors.
        # Otherwise lexical '..' aliases can hide a backup nested in a table.
        paths = {name: path.resolve() for name, path in paths.items()}
        _assert_disjoint_paths(paths)
        return paths


def _check_composite_selection(
    composite: tuple[Path | None, ...], allow_composite: bool
) -> bool:
    has_composite = any(path is not None for path in composite)
    if has_composite:
        if any(path is None for path in composite):
            raise ValueError("composite migration requires all four composite paths")
        if not allow_composite:
            raise ValueError(
                "four-table promotion is disabled: composite Delta version, history, "
                "binding and maintenance authority validation are not integrated"
            )
    return has_composite


def _assert_disjoint_paths(paths: dict[str, Path]) -> None:
    for name, path in paths.items():
        if any(
            path == other or path.is_relative_to(other)
            for key, other in paths.items()
            if key != name
        ):
            raise ValueError("migration paths must be disjoint")


def _check_path(path: Path, root: Path) -> None:
    if path.resolve() == root or not path.resolve().is_relative_to(root):
        raise ValueError("migration path escapes the approved workspace")
    for part in (path, *path.parents):
        if part == root.parent:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError("migration refuses symlink/junction paths")
    if (
        path.name == ".env"
        or path.name.startswith(".env.")
        or path.name.endswith(".env")
    ):
        raise ValueError("environment files cannot enter a migration bundle")


def _tree_hashes(path: Path) -> dict[str, str]:
    if path.is_file():
        return {".": sha256_file(path)}
    result = {}
    for item in sorted(path.rglob("*")):
        _check_path(item, path.resolve())
        if item.is_file():
            result[item.relative_to(path).as_posix()] = sha256_file(item)
    return result


def _migration_resource_names(paths: Mapping[str, Path]) -> tuple[str, ...]:
    """Keep config last while preserving the journal's exact table order."""
    composite = ("composite_silver", "composite_gold")
    if any(name in paths for name in composite):
        if not all(name in paths for name in composite):
            raise ValueError("migration requires both composite tables")
        return ("silver", "gold", *composite, "config")
    return ("silver", "gold", "config")


def _rename_no_replace(source: Path, destination: Path) -> None:
    """Publish a file or directory without replacing even an empty destination."""
    if os.name == "nt":
        source.rename(destination)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, "renameat2", None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "atomic no-replace rename unavailable")
    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename.restype = ctypes.c_int
    with (
        _open_directory(source.parent) as source_dir,
        _open_directory(destination.parent) as destination_dir,
    ):
        if (
            rename(
                source_dir,
                os.fsencode(source.name),
                destination_dir,
                os.fsencode(destination.name),
                1,
            )
            != 0
        ):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(destination))
        os.fsync(source_dir)
        os.fsync(destination_dir)


def _assert_no_replace(source: Path, destination: Path) -> None:
    source_stat, destination_stat = source.stat(), destination.stat()
    source_hashes, destination_hashes = _tree_hashes(source), _tree_hashes(destination)
    try:
        _rename_no_replace(source, destination)
    except FileExistsError as exc:
        try:
            if (
                os.path.samestat(source_stat, source.stat())
                and os.path.samestat(destination_stat, destination.stat())
                and _tree_hashes(source) == source_hashes
                and _tree_hashes(destination) == destination_hashes
            ):
                return
        except OSError:
            pass
        raise OSError(
            errno.ENOTSUP, "atomic no-replace rename changed existing paths"
        ) from exc
    raise OSError(errno.ENOTSUP, "atomic no-replace rename did not protect destination")


def _assert_rollback_renames_supported(paths: dict[str, Path]) -> None:
    """Probe both rollback directions and no-overwrite semantics on each path."""
    backup = paths["backup"]
    for name in _migration_resource_names(paths):
        with (
            tempfile.TemporaryDirectory(
                prefix=".target-rollback-probe-", dir=paths[name].parent
            ) as live_tmp,
            tempfile.TemporaryDirectory(
                prefix=".target-rollback-probe-", dir=backup
            ) as backup_tmp,
        ):
            live_dir, backup_dir = Path(live_tmp), Path(backup_tmp)
            source = live_dir / "source"
            live_occupied = live_dir / "occupied"
            backup_occupied = backup_dir / "occupied"
            for path in (source, live_occupied, backup_occupied):
                if name == "config":
                    path.write_bytes(path.name.encode())
                else:
                    # An empty destination also detects a rename that would
                    # replace a directory while ignoring no-replace semantics.
                    path.mkdir()
            if name != "config":
                # Rollback moves nonempty Delta directories, not just empty ones.
                (source / "content").write_bytes(b"rollback rename probe")
            _assert_no_replace(source, backup_occupied)
            moved = backup_dir / "moved"
            _rename_no_replace(source, moved)
            _assert_no_replace(moved, live_occupied)
            _rename_no_replace(moved, live_dir / "returned")


def _preserve_displaced(
    live: Path, displaced: Path, name: str, hashes: dict[str, str]
) -> None:
    if displaced.exists() or displaced.is_symlink():
        raise ValueError("rollback candidate preservation path already exists")
    if not _matches_hashes(live, name, hashes):
        raise ValueError("live rollback bytes changed or state is ambiguous")
    try:
        _rename_no_replace(live, displaced)
    except FileExistsError as exc:
        raise ValueError("rollback candidate preservation path already exists") from exc
    if not _matches_hashes(displaced, name, hashes):
        raise ValueError("preserved rollback candidate bytes changed")


def _matches_hashes(path: Path, name: str, hashes: dict[str, str]) -> bool:
    _check_path(path, path.parent)
    correct_type = path.is_file() if name == "config" else path.is_dir()
    return correct_type and _tree_hashes(path) == hashes


def _verify_recovery_copies(
    backup: Path,
    name: str,
    source: Literal["live", "original", "copy"],
    displaced_present: bool,
    original_hashes: dict[str, str],
    candidate_hashes: dict[str, str],
) -> None:
    if displaced_present and not _matches_hashes(
        backup / ("failed-" + name), name, candidate_hashes
    ):
        raise ValueError("preserved rollback candidate bytes changed")
    if source == "copy" and not _matches_hashes(
        backup / ("copy-" + name), name, original_hashes
    ):
        raise ValueError("physical rollback backup bytes changed")


def _restore_source(
    paths: dict[str, Path], state: TargetMigrationJournal, name: str
) -> Literal["live", "original", "copy"]:
    """Identify a verified source without guessing at ambiguous recovery state."""
    backup = paths["backup"]
    live = paths[name]
    original = backup / ("original-" + name)
    displaced = backup / ("failed-" + name)
    original_present = original.exists() or original.is_symlink()
    live_present = live.exists() or live.is_symlink()
    displaced_present = displaced.exists() or displaced.is_symlink()
    original_hashes = state["original_hashes"][name]
    candidate_hashes = state["candidate_hashes"][name]

    if original_present and not _matches_hashes(original, name, original_hashes):
        raise ValueError("original rollback bytes changed")
    if name in state.get("restored", []):
        if original_present or not _matches_hashes(live, name, original_hashes):
            raise ValueError("restored rollback bytes changed or state is ambiguous")
        source: Literal["live", "original", "copy"] = "live"
    elif not original_present and _matches_hashes(live, name, original_hashes):
        # The move may have been journaled before it happened, or the original
        # may have reached the live path before the restoration journal save.
        source = "live"
    else:
        if live_present:
            if displaced_present:
                raise ValueError("rollback candidate preservation path already exists")
            if not _matches_hashes(live, name, candidate_hashes):
                raise ValueError("live rollback bytes changed or state is ambiguous")
        source = "original" if original_present else "copy"

    _verify_recovery_copies(
        backup, name, source, displaced_present, original_hashes, candidate_hashes
    )
    return source


def _verify_restore_pairs(
    paths: dict[str, Path], state: TargetMigrationJournal
) -> None:
    moved = state["moved"]
    activated = state["activated"]
    restored = state.get("restored", [])
    order = list(_migration_resource_names(paths))
    if (
        moved != order[: len(moved)]
        or activated != moved[: len(activated)]
        or len(activated) < len(moved) - 1
        or restored != list(reversed(moved))[: len(restored)]
        or (state["phase"] == "promoted" and activated != order)
    ):
        raise ValueError("ambiguous target migration recovery journal")
    for name in moved:
        _restore_source(paths, state, name)
    for name in order[len(moved) :]:
        if not _matches_hashes(paths[name], name, state["original_hashes"][name]):
            raise ValueError("unmoved rollback bytes changed or journal is stale")


def _restore_pairs(paths: dict[str, Path], state: TargetMigrationJournal) -> None:
    """Restore verified originals; preserve candidates and prepared copies."""
    backup = paths["backup"]
    _verify_restore_pairs(paths, state)
    restored = state.setdefault("restored", [])
    for name in reversed(state["moved"]):
        if name in restored:
            continue
        live = paths[name]
        source = _restore_source(paths, state, name)
        if source == "original":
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
        elif source == "copy":
            # A private staging copy leaves the prepared backup intact. A crash
            # during staging leaves only an ignored temporary directory; retry
            # never trusts or removes an unknown previous staging directory.
            with tempfile.TemporaryDirectory(
                prefix=f".restore-{name}-", dir=backup
            ) as tmp:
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
    for relative, digest in state["dependencies"].items():
        destination = workspace / relative
        if destination == paths.config.resolve():
            # The promoted config legitimately differs; its verified original
            # is restored by the journaled pair operation below.
            continue
        source = paths.backup / "dependencies" / relative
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
            _save(paths.backup, state)
