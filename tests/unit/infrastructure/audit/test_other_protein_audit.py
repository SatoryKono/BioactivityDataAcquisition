"""Test other protein."""

from bioetl.infrastructure.audit.other_protein_audit import verify_other_protein


def test_other() -> None:
    assert verify_other_protein()["other"] == 496
