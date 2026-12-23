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
