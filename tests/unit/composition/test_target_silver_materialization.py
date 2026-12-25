"""Preserve the Target Silver hash across the registered merged writer."""

from __future__ import annotations

from types import SimpleNamespace

import polars as pl
import pytest

from bioetl.application.composite.helpers.target_classification_features import row_hash
from bioetl.application.composite.helpers.target_classification_stage import (
    CompositeTargetClassification,
)
from bioetl.composition.bootstrap.assembly.storage import target_v33_silver_materializer
from bioetl.composition.factories.storage.bundle import StorageBundle
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.domain.composite.target_classification_hash import SOURCE_HASH_FIELD
from bioetl.infrastructure.storage.silver.merged_operations import (
    materialize_merged_silver_schema,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("table", ["composite/target", "composite_target"])
@pytest.mark.parametrize("plain_id", [True, False])
@pytest.mark.parametrize(
    ("contract", "gold_contract", "projection_version"),
    [("3.7.0", "1.7.0", "1.1.0"), ("4.0.0", "2.0.0", "1.2.0")],
)
def test_hash_is_bound_to_physical_silver(
    table: str,
    plain_id: bool,
    contract: str,
    gold_contract: str,
    projection_version: str,
) -> None:
    stage = CompositeTargetClassification(
        SimpleNamespace(mode="enrich"),
        table_contract=contract,
        gold_contract_version=gold_contract,
        materialize_silver=target_v33_silver_materializer(
            table, contract=contract, mode="enrich"
        ),
    )
    item = {
        "_dq_warn": False,
        "_dq_error": False,
        "_index": 0,
        "_source_providers": '["chembl"]',
        "_enrichment_status": "{}",
        "entity_id": "chembl:CHEMBL2490",
        "chembl.target.target_id": "CHEMBL2490",
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        SOURCE_HASH_FIELD: "1" * 64,
        "content_hash": "2" * 64,
        "effective_class": "Receptor",
        "effective_subclasses": "[]",
        "effective_subclass_projection_version": projection_version,
    }
    if plain_id:
        item["target_id"] = "CHEMBL2490"
    second = {
        **item,
        "entity_id": "chembl:CHEMBL2001",
        "chembl.target.target_id": "CHEMBL2001",
        "effective_class": None,
        SOURCE_HASH_FIELD: "3" * 64,
    }
    if plain_id:
        second["target_id"] = "CHEMBL2001"
    frame = pl.DataFrame([item, second])
    encoded = stage.refresh_content_hash(frame)
    actual = materialize_merged_silver_schema(
        encoded.to_dicts(),
        schema=StorageBundle._COMPOSITE_GOLD_SCHEMAS[table],
        table_name=table,
    )
    rows = actual.to_pylist()
    for persisted, original in zip(rows, [item, second], strict=True):
        assert persisted["content_hash"] == row_hash(persisted)
        assert persisted["target_id"] == original["chembl.target.target_id"]
        assert persisted[SOURCE_HASH_FIELD] == original[SOURCE_HASH_FIELD]
        assert persisted["effective_class"] == original["effective_class"]
        assert persisted["effective_subclass_projection_version"] == projection_version
    assert stage.refresh_content_hash(encoded).to_dicts() == encoded.to_dicts()
    assert frame.to_dicts() == [item, second]
    persisted = rows[0]
    for field in (
        "target_id",
        "chembl.target.target_id",
        "effective_class",
        "effective_subclasses",
        SOURCE_HASH_FIELD,
    ):
        assert row_hash({**persisted, field: "forged"}) != persisted["content_hash"]


@pytest.mark.parametrize("table", ["composite/target", "composite_target"])
@pytest.mark.parametrize("plain_id", ["absent", "null", "equal"])
def test_v40_hash_binds_the_complete_registered_silver_shape(table, plain_id):
    stage = CompositeTargetClassification(
        SimpleNamespace(mode="enrich"),
        table_contract="4.0.0",
        gold_contract_version="2.0.0",
        materialize_silver=target_v33_silver_materializer(
            table, contract="4.0.0", mode="enrich"
        ),
    )
    original = {
        "_dq_warn": False,
        "_dq_error": False,
        "_index": 0,
        "_source_providers": '["chembl"]',
        "_enrichment_status": "{}",
        "entity_id": "chembl:CHEMBL2490",
        "chembl.target.target_id": "CHEMBL2490",
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        SOURCE_HASH_FIELD: "1" * 64,
        "content_hash": "2" * 64,
        "effective_class": "Receptor",
        "effective_subclasses": "[]",
        "target_subclass_family_catalog_sha256": "3" * 64,
    }
    if plain_id != "absent":
        original["target_id"] = None if plain_id == "null" else "CHEMBL2490"
    frame = pl.DataFrame([original])
    encoded = stage.refresh_content_hash(frame)
    actual = materialize_merged_silver_schema(
        encoded.to_dicts(),
        schema=StorageBundle._COMPOSITE_GOLD_SCHEMAS[table],
        table_name=table,
    )
    persisted = actual.to_pylist()[0]
    assert (
        persisted["target_id"] == persisted["chembl.target.target_id"] == "CHEMBL2490"
    )
    assert persisted["content_hash"] == row_hash(persisted)
    assert persisted["content_hash"] != original["content_hash"]
    assert set(StorageBundle.composite_target_gold_schema().to_schema().columns) <= set(
        encoded.columns
    )
    for key in (
        "effective_class",
        "effective_subclasses",
        SOURCE_HASH_FIELD,
        "target_subclass_family_catalog_sha256",
    ):
        assert persisted[key] == original[key]
    assert stage.refresh_content_hash(encoded).to_dicts() == encoded.to_dicts()
    assert frame.to_dicts() == [original]


def test_v40_materializer_fills_null_canonical_lineage_from_qualified_sources() -> None:
    materialize = target_v33_silver_materializer(
        "composite/target", contract="4.0.0", mode="enrich"
    )
    assert materialize is not None
    frame = pl.DataFrame(
        [
            {
                "_dq_warn": False,
                "_dq_error": False,
                "_index": 0,
                "_source_providers": '["chembl"]',
                "_enrichment_status": "{}",
                "entity_id": "chembl:CHEMBL6067621",
                "chembl.target.target_id": "CHEMBL6067621",
                "chembl.target.taxonomy_id": 10090,
                "chembl.target.target_description": "Thioredoxin",
                "uniprot.idmapping.uniprot_accession": "P10639",
                "taxonomy_id": None,
                "uniprot_accession": None,
                "description": None,
            }
        ]
    )
    persisted = materialize(frame).to_dicts()[0]
    assert persisted["taxonomy_id"] == 10090
    assert persisted["uniprot_accession"] == "P10639"
    assert persisted["description"] == "Thioredoxin"
    assert persisted["chembl.target.taxonomy_id"] == 10090


def test_v40_materializer_keeps_a_present_canonical_lineage_value() -> None:
    materialize = target_v33_silver_materializer(
        "composite/target", contract="4.0.0", mode="enrich"
    )
    assert materialize is not None
    frame = pl.DataFrame(
        [
            {
                "_dq_warn": False,
                "_dq_error": False,
                "_index": 0,
                "_source_providers": '["chembl"]',
                "_enrichment_status": "{}",
                "entity_id": "chembl:CHEMBL6067621",
                "chembl.target.target_id": "CHEMBL6067621",
                "chembl.target.taxonomy_id": 10090,
                "taxonomy_id": 9606,
            }
        ]
    )
    persisted = materialize(frame).to_dicts()[0]
    assert persisted["taxonomy_id"] == 9606


@pytest.mark.parametrize(
    "rows",
    [
        [{"target_id": "CHEMBL1", "chembl.target.target_id": "CHEMBL2"}],
        [{"target_id": None, "chembl.target.target_id": None}],
        [
            {"chembl.target.target_id": "CHEMBL1"},
            {"chembl.target.target_id": "CHEMBL1"},
        ],
        [{"target_id": "NOT_A_TARGET"}],
        [{"target_id": "CHEMBL0001"}],
        [{"target_id": "CHEMBL0"}],
    ],
)
def test_v40_materializer_rejects_invalid_target_identity(rows):
    materializer = target_v33_silver_materializer(
        "composite/target", contract="4.0.0", mode="enrich"
    )
    assert materializer is not None
    with pytest.raises(ValueError, match="candidate target identity"):
        materializer(pl.DataFrame(rows))


@pytest.mark.parametrize(
    ("contract", "mode", "enabled"),
    [
        ("3.3.0", "enrich", True),
        ("3.7.0", "shadow", False),
        ("3.3.0", "shadow", False),
        ("3.6.0", "enrich", False),
        ("4.0.0", "enrich", True),
        ("4.0.0", "shadow", False),
    ],
)
def test_materializer_contract_boundary(
    contract: str, mode: str, enabled: bool
) -> None:
    materialize = target_v33_silver_materializer(
        "composite/target", contract=contract, mode=mode
    )
    assert (materialize is not None) == enabled
