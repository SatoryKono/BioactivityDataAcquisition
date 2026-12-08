# Host attrs/methods provided by concrete composition.
"""Schema projection and resolution helpers for Gold writer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import pyarrow as pa

from bioetl.domain.types import GoldRecord, GoldSchemaPolicyByVersion
from bioetl.infrastructure.storage.gold.writer_protocols import (
    _ResolvedSchema,
    _SchemaBuilder,
)

__all__ = [
    "_project_records_for_gold_schema",
    "_resolve_active_gold_schema",
    "_schema_column_names",
    "apply_gold_null_types",
    "gold_arrow_field_types",
    "validate_gold_scd2_target",
]


def gold_arrow_field_types(schema: object) -> pa.Schema | None:
    """Resolve physical types from the Pandera contract for Arrow writes."""
    import pandas as pd
    import polars as pl
    from pandera.polars import DataFrameSchema as PolarsSchema

    to_schema = getattr(schema, "to_schema", None)
    resolved = to_schema() if callable(to_schema) else schema
    columns = getattr(resolved, "columns", None)
    if not isinstance(columns, Mapping):
        return None
    dtypes = {
        name: column.dtype.type
        for name, column in columns.items()
        if getattr(column, "dtype", None) is not None
    }
    if isinstance(resolved, PolarsSchema):
        physical = pl.DataFrame(schema=dtypes).to_arrow().schema
    else:
        empty = pd.DataFrame(
            {name: pd.Series([], dtype=dtype) for name, dtype in dtypes.items()}
        )
        physical = pa.Schema.from_pandas(empty, preserve_index=False)
    # Delta represents UTF-8 strings with regular offsets in its logical schema.
    return pa.schema(
        [
            field.with_type(pa.string())
            if pa.types.is_large_string(field.type)
            else field
            for field in physical
        ]
    )


def apply_gold_null_types(
    table: pa.Table,
    field_types: pa.Schema | None,
    *,
    coerce_integers: bool = True,
) -> pa.Table:
    """Type nulls and losslessly align integer and floating-point fields."""

    if field_types is None or not table.num_rows:
        return table
    for field in field_types:
        index = table.schema.get_field_index(field.name)
        if index < 0 or pa.types.is_null(field.type):
            continue
        column = table.column(index)
        if column.null_count == table.num_rows and column.type != field.type:
            table = table.set_column(
                index, field.name, pa.nulls(table.num_rows, field.type)
            )
        elif (
            coerce_integers
            and pa.types.is_floating(field.type)
            and pa.types.is_integer(column.type)
        ):
            table = table.set_column(
                index, field.name, _cast_gold_float_column(column, field.type)
            )
        elif (
            coerce_integers
            and pa.types.is_integer(field.type)
            and pa.types.is_floating(column.type)
        ):
            table = table.set_column(
                index, field.name, column.cast(field.type, safe=True)
            )
    return table


def _cast_gold_float_column(
    column: pa.ChunkedArray, physical_type: pa.DataType
) -> pa.ChunkedArray:
    try:
        return column.cast(physical_type, safe=True)
    except pa.ArrowInvalid:
        # Arrow's safe cast uses a conservative integer magnitude limit.
        converted = column.cast(physical_type, safe=False)
        if not converted.cast(column.type, safe=True).equals(column):
            raise
        return converted


def validate_gold_scd2_target(
    physical: pa.Schema, contract: pa.Schema, table_path: str
) -> None:
    """Stop a merge before Delta casts numeric values to incompatible legacy types."""

    from bioetl.domain.exceptions.gold_write import GoldWriteFailure
    from bioetl.infrastructure.storage.gold.commit_outcome import receipt_for

    for field in contract:
        index = physical.get_field_index(field.name)
        if index < 0 or not (
            pa.types.is_floating(field.type) or pa.types.is_integer(field.type)
        ):
            continue
        stored = physical.field(index).type
        if (
            pa.types.is_string(stored)
            or pa.types.is_large_string(stored)
            or (pa.types.is_integer(stored) and pa.types.is_floating(field.type))
        ):
            cause = ValueError(
                f"Gold field '{field.name}' is stored as {stored}; its contract requires "
                f"{field.type}. Migrate the existing table before writing a new SCD2 version."
            )
            raise GoldWriteFailure(receipt_for(table_path)) from cause


def _schema_column_names(schema: object) -> tuple[str, ...]:
    """Extract ordered column names from a Pandera schema-like object."""
    if hasattr(schema, "to_schema"):
        try:
            resolved = cast(_ResolvedSchema, cast(_SchemaBuilder, schema).to_schema())
            return tuple(resolved.columns.keys())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
    if hasattr(schema, "columns"):
        columns = cast(Any, schema).columns  # Any: schema columns duck-type
        if isinstance(columns, Mapping):
            return tuple(str(column) for column in columns)
    return ()


def _project_records_for_gold_schema(
    records: list[GoldRecord],
    *,
    schema: object,
) -> list[GoldRecord]:
    """Project raw Gold records to the ordered columns of one schema version.

    Always emits the full schema column surface. Missing values become ``None``
    (or DQ/`_index` defaults) so strict Pandera validation sees every column
    and enricher extras outside the contract are dropped.
    """
    schema_columns = _schema_column_names(schema)
    if not schema_columns:
        return records

    dq_defaults: dict[str, object] = {
        "_dq_warn": False,
        "_dq_error": False,
        "_index": 0,
    }
    return [
        {key: record.get(key, dq_defaults.get(key)) for key in schema_columns}
        for record in records
    ]


def _resolve_active_gold_schema(schema: object) -> object:
    """Return the active schema from version-aware routing or a plain schema."""
    if isinstance(schema, GoldSchemaPolicyByVersion):
        return schema.active_schema
    return schema
