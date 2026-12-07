"""Prepare Composite candidate schemas and Gold projections."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import polars as pl
import pyarrow as pa
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake

from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.delta.merged_transaction import (
    merged_commit_properties,
)
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.gold.io_preparation import (
    _prepare_gold_merged_table,
)
from bioetl.infrastructure.storage.gold.writer_schema_helpers import (
    _project_records_for_gold_schema,
)
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from bioetl.infrastructure.storage.target_migration_row_ops import same_values as _same

_GoldProjector = Callable[[pl.DataFrame, object], pl.DataFrame]


def _candidate_schema(table: DeltaTable, fields: tuple[str, ...]) -> pa.Schema:
    old = delta_schema_to_pyarrow(table.schema())
    return pa.schema(
        [
            *old,
            *(pa.field(name, pa.string()) for name in fields if name not in old.names),
        ]
    )


def _physical_candidate(
    source: DeltaTable, rows: list[dict[str, object]], fields: tuple[str, ...]
) -> pa.Table:
    """Materialize the exact write payload and reject discarded or coerced values."""
    data = pa.Table.from_pylist(rows, schema=_candidate_schema(source, fields))
    data.validate(full=True)
    if not all(
        _same(before, after)
        for before, after in zip(rows, data.to_pylist(), strict=True)
    ):
        raise ValueError("physical Composite schema changes candidate fields or values")
    return data


def _write_candidate(
    path: Path,
    source: DeltaTable,
    data: pa.Table,
    metadata: MergedTransactionMetadata,
) -> None:
    write_deltalake(
        str(path),
        data,
        mode="overwrite",
        schema_mode="merge",
        partition_by=source.metadata().partition_columns or None,
        commit_properties=merged_commit_properties(
            metadata, layer=metadata.layer, table=metadata.table
        ),
        post_commithook_properties=PostCommitHookProperties(
            create_checkpoint=False, cleanup_expired_logs=False
        ),
    )


async def _prepare_gold(
    silver: pl.DataFrame,
    gold: list[dict[str, object]],
    destination: Path,
    *,
    gold_fields: Sequence[str],
    schema: object,
    project_gold: _GoldProjector,
) -> list[dict[str, object]]:
    projected = project_gold(silver, schema)
    by_id = {row["entity_id"]: row for row in projected.to_dicts()}
    rows = [
        {
            **row,
            **{field: by_id[row["entity_id"]][field] for field in gold_fields},
        }
        for row in gold
    ]
    writer = GoldWriter(base_path=destination.parent, logger=NoOpLogger())
    writer._validate_schema_strict(schema)
    prepared = _prepare_gold_merged_table(
        records=_project_records_for_gold_schema(rows, schema=schema),
        primary_keys=None,
        preserve_column_order=True,
        schema=schema,
    )
    await writer._validate_records_against_schema(prepared.to_pylist(), schema)
    # GoldWriter normally infers Arrow types and may drop runtime fields. The
    # migration must fail rather than silently rewriting original Gold values.
    actual = prepared.to_pylist()
    if len(actual) != len(rows) or any(
        set(before) != set(after)
        or any(not _same(value, after[key]) for key, value in before.items())
        for before, after in zip(rows, actual, strict=True)
    ):
        raise ValueError("GoldWriter projection would change original Composite fields")
    return rows
