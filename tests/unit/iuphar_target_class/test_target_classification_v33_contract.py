"""V33 physical contracts without production activation."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from bioetl.application.pipelines.chembl.target_classified_transformer import (
    TargetClassifiedDetailTransformer,
    TargetClassifiedTransformer,
    TargetClassifiedV33Transformer,
    TargetClassifiedV34Transformer,
)
from bioetl.domain.config.target_classification import (
    FIELD_LAYER_BY_NAME,
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    resolve_physical_table_contract,
    target_classification_fields_for_version,
)
from bioetl.domain.entities.chembl_target_classification import TargetV32, TargetV33
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    target_v32_schema_hash,
    target_v33_schema_hash,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v33_normalization_profile,
)
from bioetl.domain.schemas.chembl.target import TargetSchemaV32, TargetSchemaV33
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)
from bioetl.infrastructure.config.target_classification_profile import (
    _target_schemas,
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V32,
    CHEMBL_TARGET_SCHEMA_V33,
)
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("version", "fields"),
    [
        ("3.0.0", ()),
        ("3.1.0", TARGET_CLASSIFICATION_FIELDS),
        (
            "3.2.0",
            (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_DETAIL_FIELDS),
        ),
        (
            "3.3.0",
            (
                *TARGET_CLASSIFICATION_FIELDS,
                *TARGET_CLASSIFICATION_DETAIL_FIELDS,
                *TARGET_CLASSIFICATION_V33_FIELDS,
            ),
        ),
    ],
)
def test_versioned_fields(version: str, fields: tuple[str, ...]) -> None:
    assert target_classification_fields_for_version(version) == fields
    assert len(fields) == len(set(fields))


def test_proposed_fields_and_ownership() -> None:
    assert TARGET_CLASSIFICATION_V33_FIELDS == (
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    )
    standalone = target_classification_fields_for_version("3.3.0")
    composite_proposal = (
        *TARGET_CLASSIFICATION_FIELDS,
        *TARGET_CLASSIFICATION_V33_FIELDS,
    )
    assert len(standalone) == 24
    assert len(set(composite_proposal)) == 13
    assert all(field in FIELD_LAYER_BY_NAME for field in standalone)
    assert all(
        FIELD_LAYER_BY_NAME[field] == "iuphar_reference"
        for field in TARGET_CLASSIFICATION_V33_FIELDS
    )


@pytest.mark.parametrize("version", ["", "3.3", "3.4.1", "1.2.0"])
def test_unknown_standalone_version_fails_closed(version: str) -> None:
    with pytest.raises(ValueError, match="unknown target table contract"):
        target_classification_fields_for_version(version)


def test_defaults_and_activation_unchanged() -> None:
    assert resolve_physical_table_contract("off", None) == "3.0.0"
    assert resolve_physical_table_contract("shadow", None) == "3.0.0"
    assert resolve_physical_table_contract("enrich", None) == "3.1.0"
    assert resolve_physical_table_contract("enrich", "3.3.0") == "3.3.0"
    for mode in ("off", "shadow"):
        with pytest.raises(ValueError):
            resolve_physical_table_contract(mode, "3.3.0")


def test_v33_physical_contracts_are_additive() -> None:
    additions = set(TARGET_CLASSIFICATION_V33_FIELDS)
    assert {f.name for f in fields(TargetV33)} - {
        f.name for f in fields(TargetV32)
    } == additions
    assert (
        set(TargetSchemaV33.to_schema().columns)
        - set(TargetSchemaV32.to_schema().columns)
        == additions
    )
    assert (
        set(CHEMBL_TARGET_SCHEMA_V33.names) - set(CHEMBL_TARGET_SCHEMA_V32.names)
        == additions
    )
    profile = target_v33_normalization_profile()
    for name in additions:
        field = CHEMBL_TARGET_SCHEMA_V33.field(name)
        assert field.type == pa.string() and field.nullable
        assert TargetSchemaV33.to_schema().columns[name].nullable
        assert profile.field_rules[name].include_in_hash
        assert profile.field_rules[name].normalizer("x") == "x"


def test_v33_explicit_yaml_selector() -> None:
    config = TargetClassificationYamlConfig(
        mode="enrich",
        snapshot_manifest="manifest.json",
        snapshot_manifest_sha256="a" * 64,
        table_contract="3.3.0",
    )
    assert config.to_domain().contract_version == "3.3.0"
    assert config.model_dump()["table_contract"] == "3.3.0"


def test_v33_gold_and_profile_select_consistent_contracts() -> None:
    columns = ChEMBLTargetGoldSchemaV33.to_schema().columns
    assert set(columns) - set(ChEMBLTargetGoldSchemaV32.to_schema().columns) == set(
        TARGET_CLASSIFICATION_V33_FIELDS
    )
    assert all(columns[name].nullable for name in TARGET_CLASSIFICATION_V33_FIELDS)
    assert len(target_v33_schema_hash()) == 64
    assert target_v33_schema_hash() == target_v33_schema_hash()
    assert target_v33_schema_hash() != target_v32_schema_hash()
    base = load_pipeline_config_from_root("chembl_target", configs_root=Path("configs"))
    selector = TargetClassificationYamlConfig(
        mode="enrich",
        snapshot_manifest="m",
        snapshot_manifest_sha256="a" * 64,
        table_contract="3.3.0",
    )
    profile = resolve_target_classification_profile(
        base.model_copy(update={"target_classification": selector})
    )
    assert profile.entity_class is TargetV33
    assert profile.silver_schema is CHEMBL_TARGET_SCHEMA_V33
    assert profile.pandera_silver_schema is TargetSchemaV33
    assert profile.gold_schema is ChEMBLTargetGoldSchemaV33
    assert set(target_classification_fields_for_version("3.3.0")) <= set(
        profile.content_hash_include_fields
    )
    with pytest.raises(ValueError, match="unknown target table contract"):
        _target_schemas("3.4.1")


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("3.1.0", TargetClassifiedTransformer),
        ("3.2.0", TargetClassifiedDetailTransformer),
        ("3.3.0", TargetClassifiedV33Transformer),
        ("3.4.0", TargetClassifiedV34Transformer),
    ],
)
def test_transformer_version_binding(version: str, expected: type) -> None:
    assert TargetClassifiedTransformer.for_physical_contract(version) is expected
    instance = object.__new__(expected)
    instance._contract_policy = SimpleNamespace(active_version=version)
    assert instance._classification_contract() == version


def test_v33_transformer_normalizes_and_hashes_reference_annotations() -> None:
    instance = object.__new__(TargetClassifiedV33Transformer)
    instance.provider = "chembl"
    instance.entity_type = "target"
    instance._contract_policy = SimpleNamespace(
        active_version="3.3.0",
        hash_include=TARGET_CLASSIFICATION_V33_FIELDS,
        hash_exclude=(),
    )
    normalizer = instance._build_record_normalizer()
    first = {"iuphar_family_name": "Family A", "iuphar_type_index": "7"}
    second = {**first, "iuphar_family_name": "Family B"}
    assert normalizer.normalize_business_data(first) == first
    assert normalizer.compute_content_hash(first) != normalizer.compute_content_hash(
        second
    )


@pytest.mark.parametrize("version", ["3.0.0", "3.4.1", ""])
def test_transformer_unknown_version_fails_closed(version: str) -> None:
    with pytest.raises(ValueError, match="unknown classified"):
        TargetClassifiedTransformer.for_physical_contract(version)
    instance = object.__new__(TargetClassifiedTransformer)
    instance._contract_policy = SimpleNamespace(active_version=version)
    with pytest.raises(ValueError, match="unknown classified"):
        instance._classification_contract()
