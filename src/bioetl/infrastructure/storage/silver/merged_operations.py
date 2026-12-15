"""Merged-write operations extracted from ``SilverWriterMergedMixin``."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Awaitable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Protocol

import pandas as pd
import pandera.pandas as pandera_pandas
import pyarrow as pa
from deltalake import write_deltalake
from pandera.errors import SchemaError, SchemaErrors

from bioetl.domain.exceptions import SchemaViolationError
from bioetl.domain.models.metadata import validate_utc_datetime
from bioetl.domain.ports import LoggerPort
from bioetl.domain.types import BronzeRecord
from bioetl.domain.types.merged_transaction import MergedTransactionMetadata
from bioetl.infrastructure.export.csv_exporter_contract import CsvExporterProtocol
from bioetl.infrastructure.storage.delta.arrow_converter import ArrowDataConverter
from bioetl.infrastructure.storage.delta.merged_transaction import (
    merged_commit_properties,
)
from bioetl.infrastructure.storage.delta.schema_ops import (
    drop_nondeterministic_persisted_fields,
)
from bioetl.infrastructure.storage.silver.merged_request_support import (
    _build_merged_write_request_from_mapping,
)
from bioetl.infrastructure.validation.pandera_validator import PanderaSilverValidator

__all__ = [
    "_MergedSilverMetadataWriterProtocol",
    "_MergedSilverWriteExecutorProtocol",
    "_MergedSilverWriteRequest",
    "_PreparedMergedSilverWrite",
    "_build_merged_silver_write_request",
    "_execute_merged_silver_write_flow",
    "_export_silver_merged_csv",
    "_prepare_merged_silver_write",
    "_write_silver_merged_delta",
    "materialize_merged_silver_schema",
]


@dataclass(frozen=True, slots=True)
class _MergedSilverWriteRequest:
    """Normalized request carried through one merged Silver write flow."""

    table_name: str
    records: list[BronzeRecord]
    primary_keys: list[str] | None = None
    completed_at: datetime | None = None
    run_id: str | None = None
    sources_used: list[str] | None = None
    preserve_column_order: bool = False
    schema: object | None = None
    transaction_metadata: MergedTransactionMetadata | None = None


def _build_merged_silver_write_request(
    *,
    table_name: str,
    records: list[BronzeRecord],
    primary_keys: list[str] | None = None,
    completed_at: datetime | None = None,
    run_id: str | None = None,
    sources_used: list[str] | None = None,
    preserve_column_order: bool = False,
    schema: object | None = None,
    transaction_metadata: MergedTransactionMetadata | None = None,
) -> _MergedSilverWriteRequest:
    """Build the canonical merged-write request from keyword arguments."""
    return _build_merged_write_request_from_mapping(
        _MergedSilverWriteRequest,
        locals(),
        preserve_column_order=preserve_column_order,
        schema=schema,
        transaction_metadata=transaction_metadata,
    )


@dataclass(frozen=True, slots=True)
class _PreparedMergedSilverWrite:
    """Prepared merged Silver payload shared across write stages."""

    request: _MergedSilverWriteRequest
    table_path: str
    arrow_table: pa.Table


class _MergedSilverMetadataWriterProtocol(Protocol):
    """Keyword-oriented contract for merged-write metadata finalization."""

    def __call__(
        self,
        *,
        table_path: str,
        table_name: str,
        records: list[BronzeRecord],
        primary_keys: list[str],
        completed_at: datetime | None,
        run_id: str | None,
        sources_used: list[str] | None,
    ) -> Awaitable[None]: ...


class _SilverWriterMergedHostProtocol(Protocol):
    """Structural type for merged-write helper dependencies."""

    logger: LoggerPort
    csv_exporter: CsvExporterProtocol | None
    _arrow_converter: ArrowDataConverter

    def _resolve_table_path(self, table_name: str) -> str: ...


class _MergedSilverWriteExecutorProtocol(Protocol):
    """Lifecycle strategy for merged Silver write orchestration."""

    logger: LoggerPort
    _write_silver_merged_metadata: _MergedSilverMetadataWriterProtocol

    def _prepare_merged_silver_write(
        self,
        request: _MergedSilverWriteRequest,
    ) -> _PreparedMergedSilverWrite: ...

    async def _write_silver_merged_delta(
        self,
        *,
        table_path: str,
        arrow_table: pa.Table,
        transaction_metadata: MergedTransactionMetadata | None = None,
        table_name: str = "",
    ) -> None: ...

    async def _export_silver_merged_csv(
        self,
        *,
        table_name: str,
        arrow_table: pa.Table,
    ) -> None: ...


def _prepare_merged_silver_write(
    host: _SilverWriterMergedHostProtocol,
    request: _MergedSilverWriteRequest,
) -> _PreparedMergedSilverWrite:
    """Prepare normalized Arrow payload and resolved table path for merged writes."""
    if request.completed_at is not None:
        validate_utc_datetime(request.completed_at)
    if request.schema is None:
        arrow_table = host._arrow_converter.convert_records_to_arrow(
            request.records,
            primary_keys=request.primary_keys,
            apply_column_order=not request.preserve_column_order,
        )
    else:
        validated_table = materialize_merged_silver_schema(
            request.records, schema=request.schema, table_name=request.table_name
        )
        arrow_table = host._arrow_converter.prepare_inferred_table(
            validated_table,
            primary_keys=request.primary_keys,
            apply_column_order=not request.preserve_column_order,
        )
    return _PreparedMergedSilverWrite(
        request=request,
        table_path=host._resolve_table_path(request.table_name),
        arrow_table=drop_nondeterministic_persisted_fields(arrow_table),
    )


def materialize_merged_silver_schema(
    records: list[BronzeRecord], *, schema: object, table_name: str
) -> pa.Table:
    """Validate and materialize business values for a merged Silver write."""
    to_schema = getattr(schema, "to_schema", None)
    if callable(to_schema):
        schema = to_schema()
    if not isinstance(schema, pandera_pandas.DataFrameSchema):
        raise TypeError("Merged Silver schema must resolve to DataFrameSchema")

    frame = pd.DataFrame(records)
    columns = frame.columns.to_list()
    # A missing integer can make pandas infer float64 and round values above
    # 2**53. Give the validator the original values for those contract fields.
    for name in frame.select_dtypes(include="floating").columns:
        column = schema.columns.get(name)
        if (
            column is not None
            and column.nullable
            and pd.api.types.is_integer_dtype(getattr(column.dtype, "type", None))
        ):
            frame[name] = pd.Series([row.get(name) for row in records], dtype=object)
    try:
        validated = PanderaSilverValidator(schema=schema, strict=False).validate_frame(
            frame
        )
    except (SchemaError, SchemaErrors, KeyError, TypeError, ValueError) as error:
        raise SchemaViolationError(table_name, [str(error)]) from error
    if not validated.index.equals(frame.index):
        raise SchemaViolationError(
            table_name, ["Merged Silver validation must preserve record order"]
        )

    # Infer extras from the original Python values so nullable integer data does
    # not pass through pandas' floating-point inference.
    table = pa.Table.from_pandas(validated, preserve_index=False)
    extras = [name for name in columns if name not in validated.columns]
    for name in extras:
        table = table.append_column(name, pa.array([row.get(name) for row in records]))
    return table.select(
        list(dict.fromkeys([*columns, *table.column_names]))
    ).replace_schema_metadata()


async def _write_silver_merged_delta(
    *,
    table_path: str,
    arrow_table: pa.Table,
    transaction_metadata: MergedTransactionMetadata | None = None,
    table_name: str = "",
) -> None:
    """Write merged Arrow table into Delta Lake."""
    context = contextvars.copy_context()
    write = asyncio.get_running_loop().run_in_executor(
        None,
        partial(
            context.run,
            write_deltalake,
            table_path,
            arrow_table,
            mode="overwrite",
            schema_mode="overwrite",
            commit_properties=merged_commit_properties(
                transaction_metadata, layer="silver", table=table_name
            ),
        ),
    )
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        while not write.done():
            # Defer repeated cancellation until the physical write has ended;
            # the original cancellation is re-raised after observing its result.
            with suppress(asyncio.CancelledError):
                await asyncio.wait((write,))
        if not write.cancelled():
            write.exception()
        raise


async def _export_silver_merged_csv(
    host: _SilverWriterMergedHostProtocol,
    *,
    table_name: str,
    arrow_table: pa.Table,
) -> None:
    """Export merged table to CSV when exporter is configured."""
    if host.csv_exporter:
        await host.csv_exporter.export(
            table_name,
            arrow_table,
            append=False,
        )


async def _execute_merged_silver_write_flow(
    executor: _MergedSilverWriteExecutorProtocol,
    request: _MergedSilverWriteRequest,
) -> None:
    """Run the common merged Silver lifecycle through executor strategies."""
    if not request.records:
        executor.logger.warning(
            "No records to write for merged Silver",
            table_name=request.table_name,
        )
        return

    prepared = executor._prepare_merged_silver_write(request)
    executor.logger.info(
        "Writing merged Silver records",
        table_name=prepared.request.table_name,
        path=prepared.table_path,
        records=len(request.records),
    )
    await executor._write_silver_merged_delta(
        table_path=prepared.table_path,
        arrow_table=prepared.arrow_table,
        transaction_metadata=request.transaction_metadata,
        table_name=request.table_name,
    )
    await executor._export_silver_merged_csv(
        table_name=prepared.request.table_name,
        arrow_table=prepared.arrow_table,
    )
    await executor._write_silver_merged_metadata(
        table_path=prepared.table_path,
        table_name=prepared.request.table_name,
        records=prepared.request.records,
        primary_keys=prepared.request.primary_keys or [],
        completed_at=prepared.request.completed_at,
        run_id=prepared.request.run_id,
        sources_used=prepared.request.sources_used,
    )
