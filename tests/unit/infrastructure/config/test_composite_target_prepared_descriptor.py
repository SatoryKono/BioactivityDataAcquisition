"""Prepared target contract identity remains opt-in and consistent with DQ."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest

from bioetl.domain.contracts.gold import CompositeTargetGoldSchemaV120
from bioetl.domain.contracts.gold.chembl_target_classification import (
    target_v34_schema_hash,
    target_v35_schema_hash,
    target_v36_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v34_normalization_profile,
    target_v35_normalization_profile,
    target_v36_normalization_profile,
)
from bioetl.domain.contracts.gold.composite_target_v130 import (
    CompositeTargetGoldSchemaV130,
)
from bioetl.domain.contracts.gold.composite_target_v140 import (
    CompositeTargetGoldSchemaV140,
)
from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.contracts.gold.composite_target_v160 import (
    CompositeTargetGoldSchemaV160,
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
        ("1.5.0", CompositeTargetGoldSchemaV150),
        ("1.6.0", CompositeTargetGoldSchemaV160),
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


@pytest.mark.parametrize(
    ("version", "schema_hash", "normalization"),
    [
        ("3.4.0", target_v34_schema_hash, target_v34_normalization_profile),
        ("3.5.0", target_v35_schema_hash, target_v35_normalization_profile),
        ("3.6.0", target_v36_schema_hash, target_v36_normalization_profile),
    ],
)
def test_standalone_prepared_identity_and_dq_require_explicit_selection(
    version, schema_hash, normalization
) -> None:
    entry = load_contract_registry_entry("chembl.target")
    assert select_contract_registry_identity(entry)["contract_version"] == "3.0.0"
    assert version not in entry["supported_versions"]
    prepared = select_contract_registry_identity(entry, version)
    assert prepared["schema_hash"] == schema_hash()
    assert (
        prepared["normalization_profile_hash"] == normalization().identity.profile_hash
    )
    loader = DQContractConfigLoader(Path("configs"))
    active = loader.load_dq_config_for_pipeline("chembl_target")
    shadow = loader.load_dq_config_for_pipeline(
        "chembl_target", contract_version=version
    )
    assert active.contract_version == "3.0.0"
    assert shadow.contract_version == version
    assert shadow.invalid_record_policy == active.invalid_record_policy


def test_ec_standalone_selector_carries_all_physical_and_hash_representations() -> None:
    from dataclasses import fields

    from bioetl.application.core.record_normalization_processor import (
        RecordNormalizationProcessor,
    )
    from bioetl.application.pipelines.chembl.target_classified_transformer import (
        TargetClassifiedTransformer,
    )
    from bioetl.domain.config.target_classification import (
        TARGET_CLASSIFICATION_V35_FIELDS,
    )
    from bioetl.infrastructure.config.pipeline_config_api import (
        load_pipeline_config_from_root,
    )
    from bioetl.infrastructure.config.target_classification_profile import (
        resolve_target_classification_profile,
    )
    from bioetl.infrastructure.schemas.target_classification_config import (
        TargetClassificationYamlConfig,
    )

    base = load_pipeline_config_from_root("chembl_target", configs_root=Path("configs"))
    selectors = {
        version: TargetClassificationYamlConfig(
            mode="enrich",
            snapshot_manifest="manifest.json",
            snapshot_manifest_sha256="a" * 64,
            table_contract=version,
        )
        for version in ("3.4.0", "3.5.0")
    }
    profiles = {
        version: resolve_target_classification_profile(
            base.model_copy(update={"target_classification": selector})
        )
        for version, selector in selectors.items()
    }
    previous, current = profiles["3.4.0"], profiles["3.5.0"]
    expected = set(TARGET_CLASSIFICATION_V35_FIELDS)
    assert {f.name for f in fields(current.entity_class)} - {
        f.name for f in fields(previous.entity_class)
    } == expected
    assert (
        set(current.silver_schema.names) - set(previous.silver_schema.names) == expected
    )
    assert (
        set(current.pandera_silver_schema.to_schema().columns)
        - set(previous.pandera_silver_schema.to_schema().columns)
        == expected
    )
    assert (
        set(current.gold_schema.to_schema().columns)
        - set(previous.gold_schema.to_schema().columns)
        == expected
    )
    assert (
        set(current.content_hash_include_fields)
        - set(previous.content_hash_include_fields)
        == expected
    )
    assert (
        TargetClassifiedTransformer.for_physical_contract("3.5.0").entity_class
        is current.entity_class
    )

    processor = RecordNormalizationProcessor(
        provider="chembl",
        entity_type="target",
        profile=target_v35_normalization_profile(),
    )
    skipped = {"target_id": "CHEMBL204", "ec_top_level_categories": None}
    assert processor.compute_content_hash(skipped) != processor.compute_content_hash(
        {**skipped, "ec_top_level_categories": "[]"}
    )
