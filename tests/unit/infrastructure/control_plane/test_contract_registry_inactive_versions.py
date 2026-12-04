"""Public contract for inactive registry version descriptors."""

from dataclasses import replace

import pytest

from bioetl.domain.control_plane.contract_registry import (
    ContractRegistry,
    ContractRegistryEntry,
)
from bioetl.domain.types.contract_identity import (
    CompatibilityLevel,
    ContractIdentity,
    LifecycleStatus,
)
from bioetl.infrastructure.control_plane.file_contract_registry_store import (
    FileContractRegistryStore,
)

pytestmark = pytest.mark.unit


def test_inactive_versions_roundtrip(tmp_path):
    identity = ContractIdentity(
        "test.entity", "1.0.0", CompatibilityLevel.PATCH, "a" * 64
    )
    active = ContractRegistryEntry(
        identity,
        LifecycleStatus.ACTIVE,
        "active.yaml",
        supported_versions=["1.0.0"],
        owners=["team"],
        last_updated="today",
    )
    inactive = replace(
        active,
        identity=replace(identity, contract_version="0.9.0"),
        status=LifecycleStatus.DEPRECATED,
        source_path="old.yaml",
        supported_versions=["0.9.0"],
        published_artifacts=["old.json"],
    )
    registry = ContractRegistry({"test.entity": active})
    original_hash = registry.registry_hash
    registry.add_inactive_version(inactive)
    assert registry.get_entry("test.entity") == active
    assert registry.get_entry_by_version("test.entity", "0.9.0") == inactive
    assert registry.get_entry_by_version("test.entity", "1.0.0") == active
    assert registry.get_entry_by_version("test.entity", "0.8.0") is None
    assert registry.registry_hash == original_hash
    store = FileContractRegistryStore(tmp_path / "registry.yaml")
    store.save(registry)
    loaded = store.load()
    assert loaded.get_entry_by_version("test.entity", "0.9.0") == inactive
    assert loaded.to_dict() == registry.to_dict()


def test_inactive_versions_reject_invalid_descriptors():
    identity = ContractIdentity(
        "test.entity", "1.0.0", CompatibilityLevel.PATCH, "a" * 64
    )
    entry = ContractRegistryEntry(
        identity, LifecycleStatus.ACTIVE, "x", supported_versions=["1.0.0"]
    )
    registry = ContractRegistry()
    with pytest.raises(ValueError, match="cannot be active"):
        registry.add_inactive_version(entry)
    entry = replace(entry, status=LifecycleStatus.SUNSET)
    registry.add_inactive_version(entry)
    with pytest.raises(ValueError, match="Duplicate"):
        registry.add_inactive_version(entry)
    payload = registry.to_dict()
    payload["inactive_versions"]["test.entity"]["1.0.0"]["identity"][
        "contract_version"
    ] = "2.0.0"
    with pytest.raises(ValueError, match="mismatch"):
        ContractRegistry.from_dict(payload)
