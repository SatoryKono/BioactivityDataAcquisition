"""Filesystem paths for local test fixtures."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path("/tmp/bioetl-test-artifacts")


def _slug(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized or "artifact"


def synthetic_test_root(label: str) -> Path:
    """Return a stable absolute synthetic root path without creating temp dirs.

    Callers often derive ``file://`` URIs via ``Path.as_uri()`` at import time.
    On Windows, ``Path('/tmp/...')`` is drive-relative and therefore not a valid
    URI source until it is resolved to an absolute path.
    """
    return (_ROOT / _slug(label)).resolve()


def symlink_for_test(link: Path, target: str | Path) -> None:
    """Create a file symlink or report the missing Windows privilege."""
    try:
        link.symlink_to(target)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:
            pytest.skip("Windows does not grant permission to create symlinks")
        raise
