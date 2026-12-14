"""Ordered merged Silver validation on synthetic temporary Delta tables."""

from __future__ import annotations

import pandera.pandas as pa
import pyarrow as arrow
import pytest
from deltalake import DeltaTable
from bioetl.composition.factories.storage.bundle import StorageBundle
from bioetl.domain.exceptions import SchemaViolationError
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.silver_writer import SilverWriter

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_merged_silver_wrong_order_does_not_change_existing_delta(tmp_path):
    writer = SilverWriter(tmp_path, NoOpLogger())
    schema = pa.DataFrameSchema(
        {c: pa.Column(int) for c in ("a", "b", "c")}, ordered=True, strict=True
    )
    original = [{"a": 1, "b": 2, "c": 3}]
    await writer.write_silver_merged(
        "synthetic", original, schema=schema, preserve_column_order=True
    )
    table = DeltaTable(str(tmp_path / "synthetic"))
    version = table.version()
    before = table.to_pyarrow_table().to_pylist()
    with pytest.raises(SchemaViolationError):
        await writer.write_silver_merged(
            "synthetic",
            [{"c": 3, "a": 1, "b": 2, "extra": 9}],
            schema=schema,
            preserve_column_order=True,
        )
    after = DeltaTable(str(tmp_path / "synthetic"))
    assert after.version() == version
    assert after.to_pyarrow_table().to_pylist() == before == original


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_merged_silver_persists_validated_types_and_sparse_fields(
    tmp_path, reverse: bool
) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    schema = pa.DataFrameSchema(
        {
            "id": pa.Column(int, coerce=True),
            "annotation": pa.Column(str, nullable=True),
        },
        strict=True,
    )
    rows = [
        {"id": "1"},
        {"id": "2", "annotation": "present", "provider_detail": 2**60 + 1},
    ]
    if reverse:
        rows.reverse()

    await writer.write_silver_merged(
        "synthetic", rows, primary_keys=["id"], schema=schema
    )

    actual = DeltaTable(str(tmp_path / "synthetic")).to_pyarrow_table()
    assert actual.schema.field("id").type == arrow.int64()
    assert actual.to_pylist() == [
        {"id": 1, "annotation": None, "provider_detail": None},
        {"id": 2, "annotation": "present", "provider_detail": 2**60 + 1},
    ]


@pytest.mark.asyncio
async def test_merged_silver_preserves_nullable_integer_precision(tmp_path) -> None:
    schema = pa.DataFrameSchema(
        {"id": pa.Column(int), "count": pa.Column("Int64", nullable=True, coerce=True)}
    )
    rows = [{"id": 1, "count": 2**60 + 1}, {"id": 2, "count": None}]
    await SilverWriter(tmp_path, NoOpLogger()).write_silver_merged(
        "precision", rows, primary_keys=["id"], schema=schema
    )

    actual = DeltaTable(str(tmp_path / "precision")).to_pyarrow_table()
    assert actual.schema.field("count").type == arrow.int64()
    assert actual.to_pylist() == rows


@pytest.mark.asyncio
async def test_merged_silver_uses_registered_activity_taxonomy_type(tmp_path) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    storage = StorageBundle(bronze_writer=None, silver_writer=writer, gold_writer=None)
    rows = [
        {
            "entity_id": "x",
            "_source_providers": "chembl",
            "_enrichment_status": "complete",
            "taxonomy_id": "9606",
        }
    ]

    await storage.write_silver_merged(
        "composite/activity", rows, preserve_column_order=True
    )

    actual = DeltaTable(str(tmp_path / "composite" / "activity")).to_pyarrow_table()
    assert actual.schema.field("taxonomy_id").type == arrow.float64()
    assert actual.column("taxonomy_id").to_pylist() == [9606.0]
