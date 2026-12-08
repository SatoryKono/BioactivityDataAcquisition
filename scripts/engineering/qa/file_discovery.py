#!/usr/bin/env python3
"""Shared filesystem discovery helpers for QA inventory/report scripts."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

__all__ = ["discover_files", "scan_files"]

_PRUNED_DIR_NAMES = frozenset(
    {
        ".cache",
        ".git",
        ".hypothesis",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        ".venv-win",
        "__pycache__",
        "htmlcov",
        "node_modules",
    }
)
_PRUNED_RELATIVE_PREFIXES = (
    "tests/fixtures/",
    "tests/snapshots/",
)


def _should_prune(relative_path: str) -> bool:
    return any(relative_path.startswith(prefix) for prefix in _PRUNED_RELATIVE_PREFIXES)


def _filter_walk_dirnames(
    dirnames: list[str],
    *,
    relative_prefix: str,
) -> list[str]:
    return sorted(
        dirname
        for dirname in dirnames
        if dirname not in _PRUNED_DIR_NAMES
        and not _should_prune(f"{relative_prefix}{dirname}/")
    )


def _matching_filenames(
    filenames: list[str],
    *,
    relative_prefix: str,
    suffix: str,
    filename_prefix: str,
) -> list[str]:
    matches: list[str] = []
    for filename in sorted(filenames):
        if filename_prefix and not filename.startswith(filename_prefix):
            continue
        if not filename.endswith(suffix):
            continue
        matches.append(f"{relative_prefix}{filename}")
    return matches


def scan_files(
    root_str: str,
    suffix: str,
    filename_prefix: str = "",
) -> tuple[str, ...]:
    """Read the current file inventory of a rooted subtree."""
    root = Path(root_str)
    if not root.exists():
        return ()

    discovered: list[str] = []
    for current_root, dirnames, filenames in os.walk(root):
        current_path = Path(current_root)
        relative_root = current_path.relative_to(root).as_posix()
        relative_prefix = "" if relative_root == "." else f"{relative_root}/"
        dirnames[:] = _filter_walk_dirnames(dirnames, relative_prefix=relative_prefix)
        if relative_root != "." and _should_prune(f"{relative_root}/"):
            dirnames[:] = []
            continue
        discovered.extend(
            _matching_filenames(
                filenames,
                relative_prefix=relative_prefix,
                suffix=suffix,
                filename_prefix=filename_prefix,
            )
        )

    return tuple(discovered)


discover_files = cache(scan_files)
