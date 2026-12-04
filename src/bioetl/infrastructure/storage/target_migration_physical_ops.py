"""Physical migration copies, atomic renames and restore verification."""

from __future__ import annotations

import ctypes
import errno
import os
import tempfile
from pathlib import Path
from typing import Literal

from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _open_directory,
)
from bioetl.infrastructure.storage.target_migration_path_guards import (
    _check_path,
    _migration_resource_names,
)
from iuphar_target_class.stage0.io import sha256_file


def _tree_hashes(path: Path) -> dict[str, str]:
    if path.is_file():
        return {".": sha256_file(path)}
    result = {}
    for item in sorted(path.rglob("*")):
        _check_path(item, path.resolve())
        if item.is_file():
            result[item.relative_to(path).as_posix()] = sha256_file(item)
    return result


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


_PRESERVE_EXISTS = "rollback candidate preservation path already exists"


def _path_present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _preserve_displaced(
    live: Path, displaced: Path, name: str, hashes: dict[str, str]
) -> None:
    if _path_present(displaced):
        raise ValueError(_PRESERVE_EXISTS)
    if not _matches_hashes(live, name, hashes):
        raise ValueError("live rollback bytes changed or state is ambiguous")
    try:
        _rename_no_replace(live, displaced)
    except FileExistsError as exc:
        raise ValueError(_PRESERVE_EXISTS) from exc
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


def _assert_live_candidate(
    live: Path,
    name: str,
    *,
    displaced_present: bool,
    candidate_hashes: dict[str, str],
) -> None:
    if displaced_present:
        raise ValueError(_PRESERVE_EXISTS)
    if not _matches_hashes(live, name, candidate_hashes):
        raise ValueError("live rollback bytes changed or state is ambiguous")


def _decide_restore_source(
    live: Path,
    name: str,
    state: TargetMigrationJournal,
    *,
    original_present: bool,
    live_present: bool,
    displaced_present: bool,
    original_hashes: dict[str, str],
    candidate_hashes: dict[str, str],
) -> Literal["live", "original", "copy"]:
    if name in state.get("restored", []):
        if original_present or not _matches_hashes(live, name, original_hashes):
            raise ValueError("restored rollback bytes changed or state is ambiguous")
        return "live"
    if not original_present and _matches_hashes(live, name, original_hashes):
        # The move may have been journaled before it happened, or the original
        # may have reached the live path before the restoration journal save.
        return "live"
    if live_present:
        _assert_live_candidate(
            live,
            name,
            displaced_present=displaced_present,
            candidate_hashes=candidate_hashes,
        )
    return "original" if original_present else "copy"


def _restore_source(
    paths: dict[str, Path], state: TargetMigrationJournal, name: str
) -> Literal["live", "original", "copy"]:
    """Identify a verified source without guessing at ambiguous recovery state."""
    backup = paths["backup"]
    live = paths[name]
    original = backup / ("original-" + name)
    displaced = backup / ("failed-" + name)
    original_present = _path_present(original)
    live_present = _path_present(live)
    displaced_present = _path_present(displaced)
    original_hashes = state["original_hashes"][name]
    candidate_hashes = state["candidate_hashes"][name]

    if original_present and not _matches_hashes(original, name, original_hashes):
        raise ValueError("original rollback bytes changed")
    source = _decide_restore_source(
        live,
        name,
        state,
        original_present=original_present,
        live_present=live_present,
        displaced_present=displaced_present,
        original_hashes=original_hashes,
        candidate_hashes=candidate_hashes,
    )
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
