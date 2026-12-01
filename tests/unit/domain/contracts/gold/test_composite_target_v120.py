"""Versioned composite target contract and selection checks."""

import pandera.pandas as pa
import pytest

from bioetl.composition.factories.storage.bundle import StorageBundle
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
)
from bioetl.domain.contracts.gold import (
    CompositeTargetGoldSchema,
    CompositeTargetGoldSchemaV120,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY,
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.config.composite_config_api import (
    resolve_composite_gold_schema,
)
from iuphar_target_class.semantics import (
    ANNOTATION_STATUSES,
    DECISION_STATUSES,
    MATCH_STATUSES,
)
from tests.contract.schemas._schema_row_helpers import minimal_schema_dataframe


def test_versions_and_fields() -> None:
    assert DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY["target"] is CompositeTargetGoldSchema
    assert resolve_composite_target_gold_schema() is CompositeTargetGoldSchema
    for version, expected in [
        ("1.1.0", CompositeTargetGoldSchema),
        ("1.2.0", CompositeTargetGoldSchemaV120),
    ]:
        assert resolve_composite_target_gold_schema(version) is expected
        assert StorageBundle.composite_target_gold_schema(version) is expected
        assert expected.to_schema().metadata["contract_version"] == version
    for selector in (
        resolve_composite_target_gold_schema,
        StorageBundle.composite_target_gold_schema,
    ):
        with pytest.raises(ValueError):
            selector("1.9.0")
    schema = CompositeTargetGoldSchemaV120.to_schema()
    for name in (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_V33_FIELDS):
        assert schema.columns[name].required
    assert (
        not set(TARGET_CLASSIFICATION_V33_FIELDS)
        & CompositeTargetGoldSchema.to_schema().columns.keys()
    )


def test_pairs_and_status() -> None:
    frame = minimal_schema_dataframe(CompositeTargetGoldSchemaV120)
    for field in (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_V33_FIELDS):
        frame[field] = None
    CompositeTargetGoldSchemaV120.validate(frame)
    frame.loc[0, "iuphar_match_status"] = "matched"
    frame.loc[0, "iuphar_target_id"] = "1"
    frame.loc[0, "iuphar_family_name"] = "family"
    frame.loc[0, "iuphar_family_id"] = "2"
    frame.loc[0, "iuphar_type_name"] = "type"
    frame.loc[0, "iuphar_type_index"] = "3"
    CompositeTargetGoldSchemaV120.validate(frame)
    for field, value in [
        ("iuphar_family_id", None),
        ("iuphar_type_index", None),
        ("iuphar_match_status", "not_found"),
        ("iuphar_annotation_status", "bogus"),
        ("iuphar_family_name", " "),
    ]:
        invalid = frame.copy()
        invalid.loc[0, field] = value
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            CompositeTargetGoldSchemaV120.validate(invalid)
    with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
        CompositeTargetGoldSchemaV120.validate(
            frame.drop(columns=["iuphar_type_index"])
        )


@pytest.mark.parametrize("status", ["ambiguous", "identity_conflict", None])
def test_consensus_pairs_independent_of_identity(status: str | None) -> None:
    frame = minimal_schema_dataframe(CompositeTargetGoldSchemaV120)
    for field in (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_V33_FIELDS):
        frame[field] = None
    frame.loc[0, "iuphar_match_status"] = status
    frame.loc[0, "iuphar_family_name"] = "family"
    frame.loc[0, "iuphar_family_id"] = "2"
    frame.loc[0, "iuphar_type_name"] = "type"
    frame.loc[0, "iuphar_type_index"] = "3"
    CompositeTargetGoldSchemaV120.validate(frame)
    for field in TARGET_CLASSIFICATION_V33_FIELDS:
        invalid = frame.copy()
        invalid.loc[0, field] = None
        with pytest.raises((pa.errors.SchemaError, pa.errors.SchemaErrors)):
            CompositeTargetGoldSchemaV120.validate(invalid)


def test_status_vocabulary_tracks_domain_semantics() -> None:
    schema = CompositeTargetGoldSchemaV120.to_schema()
    for field, vocabulary in [
        ("iuphar_match_status", MATCH_STATUSES),
        ("iuphar_annotation_status", ANNOTATION_STATUSES),
        ("decision_status", DECISION_STATUSES),
    ]:
        check = next(
            check for check in schema.columns[field].checks if check.name == "isin"
        )
        assert set(check.statistics["allowed_values"]) == set(vocabulary)
    frame = minimal_schema_dataframe(CompositeTargetGoldSchemaV120)
    for field in (*TARGET_CLASSIFICATION_FIELDS, *TARGET_CLASSIFICATION_V33_FIELDS):
        frame[field] = None
    for source in ("ec_rule", "keyword_rule"):
        frame.loc[0, "effective_source"] = source
        CompositeTargetGoldSchemaV120.validate(frame)


def test_public_resolver_versioned_and_legacy() -> None:
    assert resolve_composite_gold_schema("target") is CompositeTargetGoldSchema
    assert (
        resolve_composite_gold_schema("composite_target", version="1.1.0")
        is CompositeTargetGoldSchema
    )
    assert (
        resolve_composite_gold_schema("target", version="1.2.0")
        is CompositeTargetGoldSchemaV120
    )
    assert resolve_composite_gold_schema("composite_unknown") is None
    assert (
        resolve_composite_gold_schema("target", schema_registry={"target": str}) is str
    )
    for name, version in [
        ("target", "bad"),
        ("publication", "1.2.0"),
        ("unknown", "1.2.0"),
    ]:
        with pytest.raises(ValueError):
            resolve_composite_gold_schema(name, version=version)
    with pytest.raises(ValueError):
        resolve_composite_gold_schema(
            "target", schema_registry={"target": str}, version="1.2.0"
        )
