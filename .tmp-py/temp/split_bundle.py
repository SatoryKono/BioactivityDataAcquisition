"""One-off split of target_classification_migration_bundle by function blocks."""

from pathlib import Path

SRC = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_classification_migration_bundle.py"
)
GUARDS = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_migration_path_guards.py"
)
PHYSICAL = Path(
    "D:/github/BioactivityDataAcquisition/src/bioetl/infrastructure/storage/"
    "target_migration_physical_ops.py"
)

GUARD_NAMES = [
    "TargetMigrationPaths",
    "_check_composite_selection",
    "_check_composite_paths",
    "_assert_disjoint_paths",
    "_check_path",
    "_migration_resource_names",
]
PHYSICAL_NAMES = [
    "_tree_hashes",
    "_rename_no_replace",
    "_assert_no_replace",
    "_assert_rollback_renames_supported",
    "_PRESERVE_EXISTS",
    "_path_present",
    "_preserve_displaced",
    "_matches_hashes",
    "_verify_recovery_copies",
    "_assert_live_candidate",
    "_decide_restore_source",
    "_restore_source",
    "_verify_restore_pairs",
]

GUARDS_HEAD = '''"""Workspace path guards and migration resource naming."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

'''

PHYSICAL_HEAD = '''"""Physical migration copies, atomic renames and restore verification."""

from __future__ import annotations

import ctypes
import errno
import os
import tempfile
from collections.abc import Mapping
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
)
from bioetl.infrastructure.storage.target_migration_path_guards import (
    _migration_resource_names,
)

'''


def _block_bounds(lines: list[str]) -> list[tuple[str, int, int]]:
    bounds: list[tuple[str, int, int]] = []
    starts: list[tuple[str, int]] = []
    for i, line in enumerate(lines):
        if line.startswith("class ") or line.startswith("def "):
            name = line.split("(")[0].split()[-1].rstrip(":")
            starts.append((name, i))
        elif line.startswith("_PRESERVE_EXISTS"):
            starts.append(("_PRESERVE_EXISTS", i))
    for k, (name, start) in enumerate(starts):
        end = starts[k + 1][1] if k + 1 < len(starts) else len(lines)
        while end > start and not lines[end - 1].strip():
            end -= 1
        bounds.append((name, start, end))
    return bounds


lines = SRC.read_text(encoding="utf-8").splitlines(keepends=True)
bounds = _block_bounds(lines)
by_name = {name: (start, end) for name, start, end in bounds}

# Sanity: __all__ boundary.
all_idx = next(i for i, line in enumerate(lines) if line.startswith("__all__"))
print("total lines:", len(lines), "__all__ at:", all_idx + 1)


def _assemble(names: list[str], head: str) -> str:
    parts = [head.rstrip("\n")]
    for name in names:
        start, end = by_name[name]
        parts.append("".join(lines[start:end]).rstrip("\n"))
    return "\n\n\n".join(parts) + "\n"


GUARDS.write_text(_assemble(GUARD_NAMES, GUARDS_HEAD), encoding="utf-8")
PHYSICAL.write_text(_assemble(PHYSICAL_NAMES, PHYSICAL_HEAD), encoding="utf-8")

keep: list[str] = []
skip_ranges = sorted(
    [(by_name[name][0], by_name[name][1]) for name in GUARD_NAMES + PHYSICAL_NAMES]
)
cursor = 0
for start, end in skip_ranges:
    keep.extend(lines[cursor:start])
    cursor = end
keep.extend(lines[cursor:])
SRC.write_text("".join(keep), encoding="utf-8")
print("bundle remaining lines:", len(keep))
print("guards lines:", len(GUARDS.read_text(encoding="utf-8").splitlines()))
print("physical lines:", len(PHYSICAL.read_text(encoding="utf-8").splitlines()))
