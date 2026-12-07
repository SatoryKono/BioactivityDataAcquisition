"""Prepared target contract identity remains opt-in and consistent with DQ."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest

from bioetl.domain.contracts.gold import CompositeTargetGoldSchemaV120
from bioetl.domain.contracts.gold.chembl_target_classification import (
    target_v34_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v34_normalization_profile,
)
from bioetl.domain.contracts.gold.composite_target_v130 import (
    CompositeTargetGoldSchemaV130,
)
from bioetl.domain.contracts.gold.composite_target_v140 import (
    CompositeTargetGoldSchemaV140,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.infrastructure.config.contract_identity_resolution import (
    resolve_contract_identity,
)
from bioetl.infrastructure.config.contract_registry_loader import (
    load_contract_registry_entry,
    select_contract_registry_identity,
)
from bioetl.infrastructure.config.dq_contract_config_loader import (
    DQContractConfigLoader,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("version", "schema"),
    [
        ("1.2.0", CompositeTargetGoldSchemaV120),
        ("1.3.0", CompositeTargetGoldSchemaV130),
        ("1.4.0", CompositeTargetGoldSchemaV140),
    ],
)
def test_prepared_target_identity_and_dq_are_opt_in(
    version: str,
    schema: type[CompositeTargetGoldSchemaV120],
) -> None:
    entry = load_contract_registry_entry("composite.target")
    active = select_contract_registry_identity(entry)
    prepared = select_contract_registry_identity(entry, version)
    assert active["contract_version"] == "1.1.0"
    assert version not in entry["supported_versions"]
    expected = hashlib.sha256(
        canonical_json_dumps(schema.to_json_schema()).encode()
    ).hexdigest()
    assert prepared["schema_hash"] == expected
    manifest = resolve_contract_identity(
        provider="composite", entity="target", contract_version=version, strict=True
    )
    assert manifest.contract_schema_hash == expected
    loader = DQContractConfigLoader(Path("configs"))
    old = loader.load_dq_config_for_pipeline("composite_target")
    new = loader.load_dq_config_for_pipeline(
        "composite_target", contract_version=version
    )
    assert old.contract_version == "1.1.0"
    assert new.contract_version == version
    assert new.rule_bundle_version == prepared["rule_bundle_version"]
    assert (
        new.soft_fail_threshold,
        new.hard_fail_threshold,
        new.invalid_record_policy,
    ) == (old.soft_fail_threshold, old.hard_fail_threshold, old.invalid_record_policy)


def test_prepared_descriptor_rejects_unknown_and_malformed() -> None:
    entry = load_contract_registry_entry("composite.target")
    with pytest.raises(ValueError):
        select_contract_registry_identity(entry, "9.9.9")
    broken = copy.deepcopy(entry)
    broken["prepared_versions"]["1.2.0"]["identity"]["schema_hash"] = "bad"
    with pytest.raises(ValueError):
        select_contract_registry_identity(broken, "1.2.0")
    with pytest.raises(ValueError):
        DQContractConfigLoader(Path("configs")).load_dq_config_for_pipeline(
            "composite_target", contract_version="9.9.9"
        )


def test_standalone_subclass_identity_and_dq_require_explicit_selection() -> None:
    entry = load_contract_registry_entry("chembl.target")
    assert select_contract_registry_identity(entry)["contract_version"] == "3.0.0"
    assert "3.4.0" not in entry["supported_versions"]
    prepared = select_contract_registry_identity(entry, "3.4.0")
    assert prepared["schema_hash"] == target_v34_schema_hash()
    assert (
        prepared["normalization_profile_hash"]
        == target_v34_normalization_profile().identity.profile_hash
    )
    loader = DQContractConfigLoader(Path("configs"))
    active = loader.load_dq_config_for_pipeline("chembl_target")
    shadow = loader.load_dq_config_for_pipeline(
        "chembl_target", contract_version="3.4.0"
    )
    assert active.contract_version == "3.0.0"
    assert shadow.contract_version == "3.4.0"
    assert shadow.invalid_record_policy == active.invalid_record_policy
