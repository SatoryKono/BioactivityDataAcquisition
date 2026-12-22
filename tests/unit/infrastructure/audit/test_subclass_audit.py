"""Test subclass."""

from bioetl.infrastructure.audit.subclass_audit import verify_subclass

import pytest

pytestmark = pytest.mark.unit


def test_subclass() -> None:
    assert verify_subclass()["subclass"] == 158
