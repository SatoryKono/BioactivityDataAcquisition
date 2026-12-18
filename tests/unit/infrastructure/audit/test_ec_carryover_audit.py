"""Test EC carryover."""

from bioetl.infrastructure.audit.ec_carryover_audit import verify_ec_carryover

def test_ec() -> None:
    assert verify_ec_carryover()["ec"] == 16

