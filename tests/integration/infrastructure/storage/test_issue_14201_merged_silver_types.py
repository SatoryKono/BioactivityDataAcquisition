"""Delta readback for Pandera-validated merged Silver types (#14201)."""

from __future__ import annotations

import pandera.pandas as pa
import pyarrow as pyarrow
import pytest
from deltalake import DeltaTable

from bioetl.domain.exceptions import SchemaViolationError
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.silver_writer import SilverWriter

pytestmark = pytest.mark.integration


def _contract_schema() -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        {
            "id": pa.Column(int, coerce=True),
            "annotation": pa.Column(str, nullable=True),
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "records",
    [
        [{"id": 1}, {"id": 2, "annotation": "present"}],
        [{"id": 2, "annotation": "present"}, {"id": 1}],
        [
            {"id": 1, "annotation": None},
            {"id": 2, "annotation": "present"},
        ],
    ],
)
async def test_merged_silver_readback_keeps_nullable_and_id_type(
    tmp_path,
    records: list[dict[str, object]],
) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    await writer.write_silver_merged(
        "issue14201",
        records,
        primary_keys=["id"],
        schema=_contract_schema(),
    )

    table = DeltaTable(str(tmp_path / "issue14201")).to_pyarrow_table()
    assert "annotation" in table.column_names
    assert pyarrow.types.is_integer(table.schema.field("id").type)
    assert pyarrow.types.is_string(table.schema.field("annotation").type)
    by_id = {row["id"]: row["annotation"] for row in table.to_pylist()}
    assert by_id == {1: None, 2: "present"}


@pytest.mark.asyncio
async def test_merged_silver_readback_persists_coerced_string_id(tmp_path) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    await writer.write_silver_merged(
        "issue14201_coerce",
        [{"id": "1", "annotation": "ok"}],
        primary_keys=["id"],
        schema=_contract_schema(),
    )

    table = DeltaTable(str(tmp_path / "issue14201_coerce")).to_pyarrow_table()
    assert pyarrow.types.is_integer(table.schema.field("id").type)
    assert table.to_pylist() == [{"id": 1, "annotation": "ok"}]


@pytest.mark.asyncio
async def test_merged_silver_readback_keeps_large_int_with_float_column(
    tmp_path,
) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    large_id = 2**53 + 1
    schema = pa.DataFrameSchema(
        {
            "id": pa.Column("int64", coerce=True),
            "score": pa.Column(float, coerce=True, nullable=True),
        }
    )
    await writer.write_silver_merged(
        "issue14201_large_int",
        [{"id": large_id, "score": 1.5}],
        primary_keys=["id"],
        schema=schema,
    )

    table = DeltaTable(str(tmp_path / "issue14201_large_int")).to_pyarrow_table()
    assert pyarrow.types.is_integer(table.schema.field("id").type)
    assert table.to_pylist() == [{"id": large_id, "score": 1.5}]


@pytest.mark.asyncio
async def test_merged_silver_readback_keeps_large_nullable_int(tmp_path) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    exact_value = 2**60 + 1
    schema = pa.DataFrameSchema(
        {
            "id": pa.Column(int),
            "annotation_id": pa.Column("Int64", nullable=True, coerce=True),
        }
    )
    await writer.write_silver_merged(
        "issue14201_nullable_int",
        [{"id": 1, "annotation_id": exact_value}, {"id": 2}],
        primary_keys=["id"],
        schema=schema,
    )

    table = DeltaTable(str(tmp_path / "issue14201_nullable_int")).to_pyarrow_table()
    assert table.schema.field("annotation_id").type == pyarrow.int64()
    assert {row["id"]: row["annotation_id"] for row in table.to_pylist()} == {
        1: exact_value,
        2: None,
    }


@pytest.mark.asyncio
async def test_merged_silver_rejects_invalid_integer_before_delta_commit(
    tmp_path,
) -> None:
    writer = SilverWriter(tmp_path, NoOpLogger())
    with pytest.raises(SchemaViolationError):
        await writer.write_silver_merged(
            "issue14201_reject",
            [{"id": "not-int", "annotation": "ok"}],
            primary_keys=["id"],
            schema=_contract_schema(),
        )
    assert not (tmp_path / "issue14201_reject").exists()
