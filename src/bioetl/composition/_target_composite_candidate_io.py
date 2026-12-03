"""Prepare Composite candidate schemas and Gold projections."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pyarrow as pa
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
)
from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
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
from bioetl.infrastructure.storage.target_migration_composite import _same


def _candidate_schema(table: DeltaTable, fields: tuple[str, ...]) -> pa.Schema:
    old = delta_schema_to_pyarrow(table.schema())
    return pa.schema(
        [
            *old,
            *(pa.field(name, pa.string()) for name in fields if name not in old.names),
        ]
    )


def _write_candidate(
    path: Path,
    source: DeltaTable,
    rows: list[dict[str, object]],
    fields: tuple[str, ...],
    metadata: MergedTransactionMetadata,
) -> None:
    data = pa.Table.from_pylist(rows, schema=_candidate_schema(source, fields))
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
    silver: pl.DataFrame, gold: list[dict[str, object]], destination: Path
) -> list[dict[str, object]]:
    schema = CompositeTargetGoldSchemaV120.to_schema()
    projected = project_gold_classification_frame(silver, schema)
    by_id = {row["entity_id"]: row for row in projected.to_dicts()}
    rows = [
        {
            **row,
            **{
                field: by_id[row["entity_id"]][field]
                for field in COMPOSITE_CLASSIFICATION_V12_FIELDS
            },
        }
        for row in gold
    ]
    writer = GoldWriter(base_path=destination.parent, logger=NoOpLogger())
    writer._validate_schema_strict(schema)
    prepared = _prepare_gold_merged_table(
        records=_project_records_for_gold_schema(rows, schema=schema),
        primary_keys=None,
        preserve_column_order=True,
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
