"""Workspace path guards, physical copies and journaled pair restoration."""

from __future__ import annotations

import ctypes
import errno
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal as TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    _check_composite_paths,
    _check_composite_selection,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _JOURNAL_JSON as _JOURNAL_JSON,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _open_directory,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _save as _journal_save,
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
    composite_config: Path | None = None
    candidate_composite_config: Path | None = None

    def checked(
        self, *, allow_composite: bool = False, isolated_rehearsal: bool = False
    ) -> dict[str, Path]:
        table_composite = {
            "composite_silver": self.composite_silver,
            "composite_gold": self.composite_gold,
            "candidate_composite_silver": self.candidate_composite_silver,
            "candidate_composite_gold": self.candidate_composite_gold,
        }
        config_composite = {
            "composite_config": self.composite_config,
            "candidate_composite_config": self.candidate_composite_config,
        }
        if isolated_rehearsal:
            _check_composite_paths(
                {**table_composite, **config_composite},
                isolated_rehearsal=True,
            )
            selected = {**table_composite, **config_composite}
        else:
            has_tables = _check_composite_selection(
                tuple(table_composite.values()), allow_composite
            )
            if any(path is not None for path in config_composite.values()):
                raise ValueError(
                    "composite configuration paths require isolated_rehearsal=True"
                )
            selected = table_composite if has_tables else {}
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
        paths.update(
            {
                name: path.absolute()
                for name, path in selected.items()
                if path is not None
            }
        )
        for path in paths.values():
            _check_path(path, root)
        # Canonicalize only after inspecting the caller's path and ancestors.
        # Otherwise lexical '..' aliases can hide a backup nested in a table.
        paths = {name: path.resolve() for name, path in paths.items()}
        _assert_disjoint_paths(paths)
        return paths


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


_PRESERVE_EXISTS = "rollback candidate preservation path already exists"


def _path_present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _preserve_displaced(
    live: Path,
    displaced: Path,
    name: str,
    hashes: dict[str, str],
    *,
    allow_damaged: bool = False,
) -> None:
    if _path_present(displaced):
        raise ValueError(_PRESERVE_EXISTS)
    if not _matches_hashes(live, name, hashes):
        if not allow_damaged:
            raise ValueError("live rollback bytes changed or state is ambiguous")
        # The caller already verified both journaled activation and the surviving original.
        # Quarantine modified bytes under a distinct name, never as a validated candidate.
        _rename_no_replace(live, displaced.with_name("damaged-" + name))
        return
    try:
        _rename_no_replace(live, displaced)
    except FileExistsError as exc:
        raise ValueError(_PRESERVE_EXISTS) from exc
    if not _matches_hashes(displaced, name, hashes):
        raise ValueError("preserved rollback candidate bytes changed")


def _matches_hashes(path: Path, name: str, hashes: dict[str, str]) -> bool:
    _check_path(path, path.parent)
    correct_type = (
        path.is_file() if name in {"config", "composite_config"} else path.is_dir()
    )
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
    if live_present and original_present and name in state["activated"]:
        _check_path(live, live.parent)
        if displaced_present:
            raise ValueError(_PRESERVE_EXISTS)
        return "original"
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

    if (
        live_present
        and _path_present(backup / ("damaged-" + name))
        and not _matches_hashes(live, name, original_hashes)
    ):
        raise ValueError(_PRESERVE_EXISTS)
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
    reverse = list(reversed(moved))
    tables_first = [name for name in reverse if name != "config"] + [
        name for name in reverse if name == "config"
    ]
    if (
        moved != order[: len(moved)]
        or activated != moved[: len(activated)]
        or len(activated) < len(moved) - 1
        or restored not in (reverse[: len(restored)], tables_first[: len(restored)])
        or (state["phase"] == "promoted" and activated != order)
    ):
        raise ValueError("ambiguous target migration recovery journal")
    for name in moved:
        _restore_source(paths, state, name)
    for name in order[len(moved) :]:
        if not _matches_hashes(paths[name], name, state["original_hashes"][name]):
            raise ValueError("unmoved rollback bytes changed or journal is stale")


__all__ = [
    "_JOURNAL_JSON",
    "TargetMigrationJournal",
    "TargetMigrationPaths",
    "_assert_rollback_renames_supported",
    "_matches_hashes",
    "_migration_resource_names",
    "_preserve_displaced",
    "_rename_no_replace",
    "_restore_source",
    "_tree_hashes",
    "_verify_restore_pairs",
]


def _save(backup: Path, state: Mapping[str, object]) -> None:
    """Publish the migration journal through the unique-temp journal writer."""
    _journal_save(backup, state)
