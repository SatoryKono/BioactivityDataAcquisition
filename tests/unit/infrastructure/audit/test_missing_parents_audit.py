"""Test missing parents."""

from bioetl.infrastructure.audit.missing_parents_audit import verify_missing_parents

def test_missing() -> None:
    assert verify_missing_parents()["missing"] == 43

