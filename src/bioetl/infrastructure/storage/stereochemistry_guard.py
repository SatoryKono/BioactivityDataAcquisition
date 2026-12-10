"""Read-only physical schema guard for the compound stereochemistry layout."""

from __future__ import annotations

import pyarrow as pa
from deltalake import DeltaTable
from deltalake.exceptions import TableNotFoundError

from bioetl.domain.normalization.chemical_standardization_contract import (
    STEREOCHEMISTRY_COUNT_COLUMNS,
    STEREOCHEMISTRY_METADATA_COLUMNS,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import (
    normalize_delta_filesystem_path,
)
from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
    gold_arrow_field_types,
    validate_gold_scd2_target,
)


def stereochemistry_arrow_fields() -> tuple[pa.Field, ...]:
    """Return the additive Delta field definitions for Silver and Gold."""
    return (
        *(pa.field(name, pa.int64()) for name in STEREOCHEMISTRY_COUNT_COLUMNS),
        *(pa.field(name, pa.string()) for name in STEREOCHEMISTRY_METADATA_COLUMNS),
    )


def assert_stereochemistry_table_migrated(
    table_path: str, *, gold_contract: object | None = None
) -> None:
    """Check the table version in place without writing files or evolving its schema."""
    uri = normalize_delta_filesystem_path(table_path)
    try:
        schema = delta_schema_to_pyarrow(DeltaTable(uri).schema())
    except TableNotFoundError as exc:
        raise ValueError(
            f"Initialize the stereochemistry v1 table before running: {table_path}"
        ) from exc

    mismatches = [
        expected.name
        for expected in stereochemistry_arrow_fields()
        if expected.name not in schema.names or schema.field(expected.name) != expected
    ]
    if mismatches:
        raise ValueError(
            f"Apply the stereochemistry v1 migration before running {table_path}: "
            f"missing or incompatible columns {', '.join(mismatches)}"
        )
    if gold_contract is not None:
        expected = gold_arrow_field_types(gold_contract)
        if expected is not None:
            validate_gold_scd2_target(schema, expected, table_path)
