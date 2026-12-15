# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for SilverWriterMergedMixin helpers."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pandera.pandas as pa
import pyarrow as pyarrow
import pytest

from bioetl.domain.schemas.column_order import canonical_column_order
from bioetl.domain.exceptions import SchemaViolationError
from bioetl.infrastructure.storage.delta.arrow_converter import ArrowDataConverter
from bioetl.infrastructure.storage.silver.merged_operations import (
    materialize_merged_silver_schema,
)
from bioetl.infrastructure.storage.silver.merged_mixin import (
    _MergedSilverWriteRequest,
    SilverWriterMergedMixin,
)

TEST_SILVER_ROOT = "test-output/silver"


class _MergedHost(SilverWriterMergedMixin):
    """Minimal host exposing the merged Silver helper surface for unit tests."""

    def __init__(self) -> None:
        self._arrow_converter = ArrowDataConverter()
        self.logger = MagicMock()
        self.csv_exporter = None
        self._write_silver_merged_metadata = AsyncMock()

    def _resolve_table_path(self, table_name: str) -> str:
        return f"{TEST_SILVER_ROOT}/{table_name.replace('.', '/')}"


@pytest.mark.unit
class TestSilverWriterMergedMixin:
    """Regression coverage for merged Silver Arrow preparation."""

    def test_prepare_merged_silver_write_applies_canonical_order_by_default(
        self,
    ) -> None:
        """Merged write prep should use canonical order unless preservation is requested."""
        host = _MergedHost()
        records = [
            {
                "name": "Alice",
                "_run_id": "run-1",
                "_run_type": "backfill",
                "id": 1,
            }
        ]

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=records,
                primary_keys=["id"],
            )
        )

        assert prepared.table_path == f"{TEST_SILVER_ROOT}/test/table"
        assert prepared.arrow_table.column_names == canonical_column_order(
            ["name", "id"]
        )
        assert "_run_id" not in prepared.arrow_table.column_names
        assert "_run_type" not in prepared.arrow_table.column_names

    def test_prepare_merged_silver_write_preserves_input_order_when_requested(
        self,
    ) -> None:
        """Merged write prep should preserve input order when explicitly requested."""
        host = _MergedHost()
        records = [{"name": "Alice", "_run_id": "run-1", "id": 1}]

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=records,
                primary_keys=["id"],
                preserve_column_order=True,
            )
        )

        assert prepared.arrow_table.column_names == ["name", "id"]

    def test_prepare_merged_silver_write_sorts_by_primary_keys(self) -> None:
        """Merged write prep should preserve deterministic primary-key sorting."""
        host = _MergedHost()
        records = [
            {"id": 3, "name": "c"},
            {"id": 1, "name": "a"},
            {"id": 2, "name": "b"},
        ]

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=records,
                primary_keys=["id"],
            )
        )

        assert prepared.arrow_table.column("id").to_pylist() == [1, 2, 3]

    def test_prepare_merged_silver_write_is_stable_for_reordered_inputs(self) -> None:
        """Merged write prep should produce identical Arrow rows for input reorderings."""
        host = _MergedHost()
        records = [
            {"source": "chembl", "id": 2, "name": "b"},
            {"source": "chembl", "id": 1, "name": "a"},
            {"source": "pubchem", "id": 1, "name": "c"},
        ]

        first = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=records,
                primary_keys=["source", "id"],
            )
        )
        second = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=list(reversed(records)),
                primary_keys=["source", "id"],
            )
        )

        assert first.arrow_table.to_pylist() == second.arrow_table.to_pylist()

    def test_prepare_merged_silver_write_validates_against_schema_when_provided(
        self,
    ) -> None:
        """Merged Silver prep should reject rows that violate registered core schema."""
        host = _MergedHost()
        schema = pa.DataFrameSchema(
            {
                "id": pa.Column(int),
                "name": pa.Column(str),
            }
        )

        with pytest.raises(SchemaViolationError, match=r"test\.table"):
            host._prepare_merged_silver_write(
                request=_MergedSilverWriteRequest(
                    table_name="test.table",
                    records=[{"id": "not-int", "name": "Alice"}],
                    primary_keys=["id"],
                    schema=schema,
                )
            )

    @pytest.mark.parametrize(
        "records",
        [
            [{"id": 1}, {"id": 2, "annotation": "present"}],
            [{"id": 2, "annotation": "present"}, {"id": 1}],
        ],
    )
    def test_prepare_merged_silver_write_keeps_nullable_column_for_jagged_orders(
        self,
        records: list[dict[str, object]],
    ) -> None:
        """#14201: nullable contract columns survive both jagged row orders."""
        host = _MergedHost()
        schema = pa.DataFrameSchema(
            {
                "id": pa.Column(int, coerce=True),
                "annotation": pa.Column(str, nullable=True),
            }
        )

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=records,
                primary_keys=["id"],
                schema=schema,
            )
        )

        assert "annotation" in prepared.arrow_table.column_names
        assert pyarrow.types.is_integer(prepared.arrow_table.schema.field("id").type)
        # Pandas may use 64-bit offsets in Arrow. Delta readback tests the storage type.
        assert prepared.arrow_table.schema.field("annotation").type in (
            pyarrow.string(),
            pyarrow.large_string(),
        )
        by_id = {
            row["id"]: row["annotation"] for row in prepared.arrow_table.to_pylist()
        }
        assert by_id == {1: None, 2: "present"}

    def test_prepare_merged_silver_write_persists_coerced_contract_types(
        self,
    ) -> None:
        """#14201: Pandera coerce=True values become the physical Arrow types."""
        host = _MergedHost()
        schema = pa.DataFrameSchema(
            {
                "id": pa.Column(int, coerce=True),
                "annotation": pa.Column(str, nullable=True),
                "taxonomy_id": pa.Column(float, coerce=True, nullable=True),
            }
        )

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=[
                    {
                        "id": "1",
                        "annotation": "ok",
                        "taxonomy_id": "9606",
                        "content_hash": "abc",
                    }
                ],
                primary_keys=["id"],
                schema=schema,
            )
        )

        field_types = {field.name: field.type for field in prepared.arrow_table.schema}
        assert pyarrow.types.is_integer(field_types["id"])
        assert pyarrow.types.is_floating(field_types["taxonomy_id"])
        assert field_types["annotation"] in (pyarrow.string(), pyarrow.large_string())
        assert "content_hash" in prepared.arrow_table.column_names
        assert prepared.arrow_table.to_pylist() == [
            {
                "id": 1,
                "annotation": "ok",
                "taxonomy_id": 9606.0,
                "content_hash": "abc",
            }
        ]

    def test_prepare_merged_silver_write_without_schema_still_infers_arrow(
        self,
    ) -> None:
        """Optional schema path remains schema-less Arrow conversion."""
        host = _MergedHost()
        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=[{"id": "1", "annotation": "ok"}],
                primary_keys=["id"],
            )
        )

        assert prepared.arrow_table.schema.field("id").type == pyarrow.string()
        assert prepared.arrow_table.to_pylist() == [{"id": "1", "annotation": "ok"}]

    def test_prepare_merged_silver_write_keeps_large_int_with_numeric_schema(
        self,
    ) -> None:
        """Numeric-only schemas must not round integers above 2**53 via row iloc."""
        host = _MergedHost()
        large_id = 2**53 + 1
        schema = pa.DataFrameSchema(
            {
                "id": pa.Column("int64", coerce=True),
                "score": pa.Column(float, coerce=True, nullable=True),
            }
        )

        prepared = host._prepare_merged_silver_write(
            request=_MergedSilverWriteRequest(
                table_name="test.table",
                records=[{"id": large_id, "score": 1.5}],
                primary_keys=["id"],
                schema=schema,
            )
        )

        assert pyarrow.types.is_integer(prepared.arrow_table.schema.field("id").type)
        assert prepared.arrow_table.to_pylist() == [{"id": large_id, "score": 1.5}]


@pytest.mark.unit
def test_merged_silver_rejects_a_schema_parser_that_reorders_rows() -> None:
    schema = pa.DataFrameSchema(
        {"id": pa.Column(int)},
        parsers=[pa.Parser(lambda frame: frame.iloc[::-1])],
    )
    records = [{"id": 1}, {"id": 2}]

    with pytest.raises(SchemaViolationError, match="preserve record order"):
        materialize_merged_silver_schema(
            records, schema=schema, table_name="test.table"
        )
