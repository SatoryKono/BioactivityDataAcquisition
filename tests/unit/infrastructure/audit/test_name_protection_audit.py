"""Test name protection."""

from bioetl.infrastructure.audit.name_protection_audit import verify_name_protection


def test_name() -> None:
    assert verify_name_protection()["blocked"] == 4
