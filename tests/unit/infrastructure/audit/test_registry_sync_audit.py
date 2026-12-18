"""Test registry sync."""

from bioetl.infrastructure.audit.registry_sync_audit import verify_registry


def test_registry():
    assert verify_registry()["254"] == 254
