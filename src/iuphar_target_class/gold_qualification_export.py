"""Atomic publication of a new reconciliation directory without replacing existing data."""

from __future__ import annotations

import ctypes
import errno
import os
import sys
import tempfile
from pathlib import Path


def _workspace_destination(destination: Path) -> Path:
    workspace = Path.cwd().resolve()
    # Resolve ancestors while keeping the final entry subject to exclusive creation.
    parent = destination.parent.resolve(strict=True)
    if not parent.is_relative_to(workspace) or destination.name in {"", ".", ".."}:
        raise ValueError("output must be a new directory inside the working directory")
    return parent / destination.name


def _publish_new(source: Path, destination: Path) -> None:
    destination = _workspace_destination(destination)
    if os.name == "nt":
        source.rename(destination)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    paths = os.fsencode(source), os.fsencode(destination)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(*paths, 4)  # RENAME_EXCL
    elif hasattr(libc, "renameat2"):
        result = libc.renameat2(
            -100, paths[0], -100, paths[1], 1
        )  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "atomic exclusive directory rename unavailable")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


def export_new(destination: Path, results: dict[str, bytes]) -> None:
    """Stage all three outputs on the destination volume, then install them together."""
    destination = _workspace_destination(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if set(results) != {"adjudication.jsonl", "qualification.json", "approvals.json"}:
        raise ValueError("incomplete release")
    with tempfile.TemporaryDirectory(
        prefix=".qualification-", dir=destination.parent
    ) as staging:
        payload = Path(staging) / "payload"
        payload.mkdir()
        for name, data in results.items():
            (payload / name).write_bytes(data)
        _publish_new(payload, destination)
