"""Standalone V33 is additive; it does not activate a new table policy."""

from dataclasses import fields
from datetime import UTC, datetime
from types import SimpleNamespace

import pandas as pd
import pandera.errors
import pyarrow as pa
import pytest

from bioetl.application.core.base_transformer_dependency_helpers_mixin import (
    _BaseTransformerDependencyHelpersMixin,
)
from bioetl.application.core.record_normalization_processor import (
    RecordNormalizationProcessor,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
)
from bioetl.domain.constants import META_FIELDS
from bioetl.domain.contracts.gold.chembl_target_classification import (
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    target_v31_schema_hash,
    target_v32_schema_hash,
    target_v33_schema_hash,
)
from bioetl.domain.entities.chembl_target_classification import TargetV32, TargetV33
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v32_normalization_profile,
    target_v33_normalization_profile,
)
from bioetl.domain.schemas.chembl.target import TargetSchemaV32, TargetSchemaV33
from bioetl.domain.types import RunType
from bioetl.infrastructure.config.target_classification_profile import _target_schemas
from bioetl.infrastructure.schemas.silver_chembl_target_classification import (
    CHEMBL_TARGET_SCHEMA_V32,
    CHEMBL_TARGET_SCHEMA_V33,
)
from tests.contract._gold_schema_snapshot_registry import versioned_gold_schema
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe

pytestmark = pytest.mark.unit

SCALARS = (
    "iuphar_family_name",
    "iuphar_family_id",
    "iuphar_type_name",
    "iuphar_type_index",
)
CLASSIFICATION = (
    *TARGET_CLASSIFICATION_FIELDS,
    *TARGET_CLASSIFICATION_DETAIL_FIELDS,
    *SCALARS,
)
ERRORS = (pandera.errors.SchemaError, pandera.errors.SchemaErrors)


def _row(schema: type, **values: object) -> pd.DataFrame:
    if issubclass(schema, TargetSchemaV32):
        frame = minimal_schema_dataframe(schema)
        frame.loc[0, "target_type"] = "SINGLE PROTEIN"
        frame.loc[0, "pref_name"] = "Example"
        frame.loc[0, "organism"] = "Homo sapiens"
    else:
        row = dict.fromkeys(schema.to_schema().columns)
        row.update(
            entity_id="chembl:CHEMBL1",
            content_hash="a" * 64,
            target_id="CHEMBL1",
            species_group_flag=False,
            _index=0,
            _dq_warn=False,
            _dq_error=False,
        )
        frame = pd.DataFrame([row])
    for name, value in values.items():
        frame.loc[0, name] = value
    return frame


def test_v33_adds_four_nullable_scalar_strings_to_all_layers() -> None:
    assert len(CLASSIFICATION) == len(set(CLASSIFICATION)) == 24
    assert issubclass(TargetV33, TargetV32)
    assert issubclass(TargetSchemaV33, TargetSchemaV32)
    assert issubclass(ChEMBLTargetGoldSchemaV33, ChEMBLTargetGoldSchemaV32)
    assert set(CLASSIFICATION) <= {field.name for field in fields(TargetV33)}
    assert [
        n for n in CHEMBL_TARGET_SCHEMA_V33.names if n not in SCALARS
    ] == CHEMBL_TARGET_SCHEMA_V32.names
    for name in SCALARS:
        field = CHEMBL_TARGET_SCHEMA_V33.field(name)
        assert field.nullable and field.type == pa.string()
        for schema in (TargetSchemaV33, ChEMBLTargetGoldSchemaV33):
            column = schema.to_schema().columns[name]
            assert column.nullable
            assert column.dtype == schema.to_schema().columns["iuphar_target_id"].dtype
    assert set(CLASSIFICATION) <= set(TargetSchemaV33.to_schema().columns)
    assert set(CLASSIFICATION) <= set(ChEMBLTargetGoldSchemaV33.to_schema().columns)


@pytest.mark.parametrize("schema", [TargetSchemaV33, ChEMBLTargetGoldSchemaV33])
@pytest.mark.parametrize("missing", CLASSIFICATION)
def test_t63_standalone_requires_each_classification_column(
    schema: type, missing: str
) -> None:
    frame = _row(schema)
    schema.validate(frame)
    with pytest.raises(ERRORS, match=missing):
        schema.validate(frame.drop(columns=[missing]))


def test_entity_constructor_and_silver_projection_keep_all_classification_fields() -> (
    None
):
    values = dict.fromkeys(CLASSIFICATION, "value")
    entity = TargetV33(
        entity_id="chembl:CHEMBL1",
        content_hash="a" * 64,
        run_id="run",
        run_type=RunType.INCREMENTAL,
        ingestion_ts=datetime(2026, 1, 1, tzinfo=UTC),
        _index=0,
        target_id="CHEMBL1",
        **values,
    )
    owner = SimpleNamespace(_contract_policy=SimpleNamespace(rename_map={}))
    record = _BaseTransformerDependencyHelpersMixin.entity_to_silver_record(
        owner, entity
    )
    assert {name: record[name] for name in CLASSIFICATION} == values


@pytest.mark.parametrize("schema", [TargetSchemaV33, ChEMBLTargetGoldSchemaV33])
def test_nullable_pairs_and_string_codes(schema: type) -> None:
    schema.validate(_row(schema))
    frame = _row(
        schema,
        iuphar_family_name="family",
        iuphar_family_id="0320",
        iuphar_type_name="type",
        iuphar_type_index="1-02",
    )
    result = schema.validate(frame)
    assert result.iloc[0]["iuphar_family_id"] == "0320"
    assert result.iloc[0]["iuphar_type_index"] == "1-02"


@pytest.mark.parametrize("schema", [TargetSchemaV33, ChEMBLTargetGoldSchemaV33])
@pytest.mark.parametrize("name", SCALARS)
@pytest.mark.parametrize("value", ["present", "", "   "])
def test_half_pairs_and_blank_scalars_are_rejected(
    schema: type, name: str, value: str
) -> None:
    with pytest.raises(ERRORS):
        schema.validate(_row(schema, **{name: value}))


@pytest.mark.parametrize("schema", [TargetSchemaV33, ChEMBLTargetGoldSchemaV33])
def test_reference_pairs_do_not_create_a_matched_identity(schema: type) -> None:
    frame = _row(
        schema,
        iuphar_family_name="family",
        iuphar_family_id="0320",
        iuphar_match_status="ambiguous",
    )
    schema.validate(frame)
    frame.loc[0, "iuphar_annotation_status"] = "partial"
    with pytest.raises(ERRORS):
        schema.validate(frame)


@pytest.mark.parametrize("schema", [TargetSchemaV33, ChEMBLTargetGoldSchemaV33])
def test_matched_status_requires_identity(schema: type) -> None:
    with pytest.raises(ERRORS):
        schema.validate(_row(schema, iuphar_match_status="matched"))
    with pytest.raises(ERRORS):
        schema.validate(_row(schema, iuphar_target_id="1797"))


@pytest.mark.parametrize("name", SCALARS)
def test_v33_scalar_normalizers_reject_blank_and_nonstring(name: str) -> None:
    rule = target_v33_normalization_profile().field_rules[name]
    assert rule.normalizer(None) is None
    assert rule.normalizer("0320") == "0320"
    with pytest.raises(ValueError):
        rule.normalizer("  ")
    with pytest.raises(TypeError):
        rule.normalizer(320)


def test_v33_hash_scope_and_legacy_contracts() -> None:
    profile = target_v33_normalization_profile()
    profile.assert_covers_schema(tuple(TargetSchemaV33.to_schema().columns))
    assert set(SCALARS) <= profile.hash_included_fields
    processor = RecordNormalizationProcessor(
        provider="chembl", entity_type="target", profile=profile
    )
    row = {
        "target_id": "CHEMBL1",
        "iuphar_family_name": "family",
        "iuphar_family_id": "0320",
        "iuphar_type_name": "type",
        "iuphar_type_index": "1-02",
        "iuphar_family_ids": "[]",
    }
    normalized = processor.normalize_business_data(row)
    assert normalized["iuphar_family_id"] == "0320"
    assert normalized["iuphar_type_index"] == "1-02"
    assert normalized["iuphar_family_ids"] == "[]"
    digest = processor.compute_content_hash(normalized)
    assert digest == processor.compute_content_hash(
        dict(reversed(list(normalized.items())))
    )
    assert digest == processor.compute_content_hash({**normalized, "_index": 99})
    for name in SCALARS:
        assert digest != processor.compute_content_hash({**normalized, name: None})
    assert target_v33_schema_hash() == (
        "3d99dbeb624bf6cd6c5ffbb5e52952948c911add3e3948a2eb30827d0caf8ff5"
    )
    assert target_v31_schema_hash() == (
        "1f61df01d647acb3f12913d81e8a8d529cfa3747a0731274bb2780331f1239c3"
    )
    assert target_v32_schema_hash() == (
        "8339d5b219317f3dbfd56531e02a3415e1785eae2e5fb484f04bbab432c2ad06"
    )
    assert target_v33_schema_hash() != target_v32_schema_hash()
    assert set(SCALARS).isdisjoint(TargetSchemaV32.to_schema().columns)
    assert set(SCALARS).isdisjoint(target_v32_normalization_profile().field_rules)


@pytest.mark.parametrize("version", ["3.1.0", "3.2.0", "3.3.0"])
def test_t76_versioned_golden_registry_uses_runtime_standalone_model(
    version: str,
) -> None:
    # Field snapshots alone do not establish that runtime dataframe checks run.
    registered_schema, _ = versioned_gold_schema("chembl_target", version)
    assert registered_schema is _target_schemas(version)[3]


@pytest.mark.parametrize("meta_field", sorted(META_FIELDS))
def test_v33_content_hash_excludes_each_canonical_meta_field(meta_field: str) -> None:
    processor = RecordNormalizationProcessor(
        provider="chembl",
        entity_type="target",
        profile=target_v33_normalization_profile(),
    )
    row = {
        "target_id": "CHEMBL1",
        "iuphar_family_name": "Family",
        "iuphar_family_id": "0320",
        "iuphar_type_name": "Type",
        "iuphar_type_index": "1-02",
        "iuphar_family_ids": "[]",
    }
    digest = processor.compute_content_hash(row)
    assert processor.compute_content_hash({**row, meta_field: "first"}) == digest
    assert processor.compute_content_hash({**row, meta_field: "second"}) == digest
    assert processor.compute_content_hash({**row, "iuphar_family_ids": None}) != digest
