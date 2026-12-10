"""Read-only physical schema guard for the compound stereochemistry layout."""

from __future__ import annotations

from deltalake.exceptions import TableNotFoundError

from bioetl.infrastructure.schemas.silver_common_field_blocks import (
    stereochemistry_arrow_fields,
)
from bioetl.infrastructure.storage.delta.table_ops import (
    get_delta_table_arrow_schema,
    load_delta_table,
)
from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
    gold_arrow_field_types,
    validate_gold_scd2_target,
)


def assert_stereochemistry_table_migrated(
    table_path: str, *, gold_contract: object | None = None
) -> None:
    """Check the table version in place without writing files or evolving its schema."""
    try:
        schema = get_delta_table_arrow_schema(load_delta_table(table_path))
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
