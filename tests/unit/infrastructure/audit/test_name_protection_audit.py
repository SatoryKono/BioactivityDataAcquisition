"""Test name protection."""

from bioetl.infrastructure.audit.name_protection_audit import verify_name_protection

import pytest

pytestmark = pytest.mark.unit


def test_name() -> None:
    assert verify_name_protection()["blocked"] == 4
