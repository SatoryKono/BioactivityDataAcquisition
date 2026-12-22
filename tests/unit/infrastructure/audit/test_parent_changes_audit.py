"""Test parent changes."""

from bioetl.infrastructure.audit.parent_changes_audit import verify_parent_changes

import pytest

pytestmark = pytest.mark.unit


def test_parent() -> None:
    assert verify_parent_changes()["changes"] == 67
