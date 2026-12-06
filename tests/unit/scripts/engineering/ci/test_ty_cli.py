"""Smoke test for the optional ty type checker."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version

import pytest

pytestmark = pytest.mark.unit


def _assert_installed_cli_version(*, distribution: str) -> None:
    try:
        installed_version = version(distribution)
    except PackageNotFoundError:
        pytest.skip(f"Optional development tool {distribution} is not installed")

    result = subprocess.run(
        [sys.executable, "-m", distribution, "--version"],
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    assert result.stdout.split()[:2] == [distribution, installed_version]


def test_ty_cli_reports_installed_version() -> None:
    """Use the installed binary to validate lock-only updates to ty."""
    _assert_installed_cli_version(distribution="ty")
