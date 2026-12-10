# mypy: disable-error-code=attr-defined
"""Write-path methods for BatchWriter (bronze/silver/gold)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Literal, cast

import meteorjson as orjson

from bioetl.application.core._batch_writer_gold_support import (
    prepare_gold_records,
    prepare_validated_gold_write,
    release_pending_gold_quarantine,
)
from bioetl.application.core.batch_processing_runtime import OPERATION_ERRORS
from bioetl.application.core.stereochemistry import (
    project_stereochemistry_silver_records,
)
from bioetl.application.services.run_reports.observations import observe_gold_write
from bioetl.domain.ports import SilverWriteRequest
from bioetl.domain.types.gold_contracts import GoldWriteReceipt

if TYPE_CHECKING:
    from bioetl.application.core.batch_writer import BatchWriteStorageProtocol
    from bioetl.application.core.record_processor_config import RecordProcessorConfig
    from bioetl.domain.config import TableConfig
    from bioetl.domain.context import PipelineContext
    from bioetl.domain.models.metadata import SourceMetadata
    from bioetl.domain.ports import GoldValidatorPort
    from bioetl.domain.types import (
        ArrowSchema,
        BatchID,
        BronzeRecord,
        GoldRecord,
        GoldSchemaPolicyByVersion,
        GoldSchemaType,
    )
    from bioetl.domain.value_objects.bronze_result import BronzeWriteResult
    from bioetl.domain.value_objects.silver_result import SilverWriteResult


class BatchWriterIOMixin:
    """Layer write orchestration extracted from BatchWriter."""

    # Host attributes from BatchWriter MRO (runtime-typed by concrete class).
    _context: PipelineContext
    _storage: BatchWriteStorageProtocol
    _config: RecordProcessorConfig
    _provider = _entity_type = _silver_table_name = _gold_table_name = ""
    _silver_schema: ArrowSchema | None
    _gold_schema: GoldSchemaType
    _gold_schema_policy_by_version: GoldSchemaPolicyByVersion | None
    _gold_validator: GoldValidatorPort
    _table_config: TableConfig
    _silver_mode: Literal["merge", "append"]
    _gold_mode: Literal["overwrite", "append", "scd2"]
    _validate_lock: Callable[[str], Awaitable[None]]
    _start_span: Callable[..., object | None]
    _end_span: Callable[..., None]
    _collect_record_columns: Callable[[list[GoldRecord]], list[str]]
    _resolve_layer_columns: Callable[
        [Literal["silver", "gold"], Sequence[str]],
        tuple[list[str] | None, dict[str, str]],
    ]
    _project_schema_for_layer: Callable[
        [Literal["silver", "gold"], object, Sequence[str] | None],
        object,
    ]
    _apply_layer_renames: Callable[
        [
            list[GoldRecord],
            Sequence[str] | None,
            object,
            dict[str, str],
        ],
        tuple[list[GoldRecord], list[str] | None, object],
    ]
    _get_schema_columns: Callable[[object], set[str] | None]
    _gold_quarantine_port: object
    _gold_quarantine_batch_id: BatchID | None
    _pending_gold_outcome_quarantine: tuple[object, ...]
    _last_gold_outcome_quarantine_count: int
    _gold_outcome_quarantine_indexes: tuple[int, ...]

    def bind_gold_quarantine_batch(self, batch_id: BatchID | None) -> None:
        """Remember the batch id for the next sync-accumulated quarantine flush."""
        self._gold_quarantine_batch_id = batch_id

    def _resolve_gold_ingestion_ts(self) -> datetime:
        """Return the deterministic timestamp anchor for Gold write side effects."""
        return self._context.replay_timestamp_anchor or self._context.started_at

    async def write_bronze(
        self,
        records: list[BronzeRecord],
        batch_id: BatchID,
        ingestion_ts: datetime,
        source_metadata: SourceMetadata | None = None,
    ) -> BronzeWriteResult:
        """Write deterministic, key-sorted JSONL records to Bronze."""
        await self._validate_lock("write_bronze")
        span = self._start_span("write_bronze", "bronze", len(records), batch_id)
        try:
            json_bytes_list = [
                orjson.dumps(r, option=orjson.OPT_SORT_KEYS) for r in records
            ]
            json_bytes_list.sort()
            record_bytes = (b + b"\n" for b in json_bytes_list)
            bronze_result: BronzeWriteResult = await self._storage.write_bronze(
                records=record_bytes,
                provider=self._provider,
                entity=self._entity_type,
                date=ingestion_ts,
                batch_id=batch_id,
                run_id=self._context.run_id,
                run_type=self._context.run_type,
                ingestion_ts=ingestion_ts,
                source_metadata=source_metadata,
            )
            self._end_span(span)
            return bronze_result
        except OPERATION_ERRORS as error:
            self._end_span(span, error)
            raise
        except BaseException:
            self._end_span(span)
            raise

    async def write_silver(
        self,
        records: list[GoldRecord],
        batch_id: BatchID,
        ingestion_ts: datetime,
        bronze_refs: list[BronzeWriteResult] | None = None,
    ) -> SilverWriteResult | None:
        """Write transformed records and explicit provenance to Silver."""
        await self._validate_lock("write_silver")
        span = self._start_span("write_silver", "silver", len(records), batch_id)
        try:
            silver_schema = self._silver_schema
            available_cols = (
                list(silver_schema.names)
                if silver_schema is not None
                else self._collect_record_columns(records)
            )
            column_order, rename_map = self._resolve_layer_columns(
                "silver", available_cols
            )
            records, column_order, silver_schema = self._apply_layer_renames(
                records, column_order, silver_schema, rename_map
            )
            silver_schema = self._project_schema_for_layer(
                "silver", silver_schema, column_order
            )
            request = SilverWriteRequest(
                table_name=self._silver_table_name,
                records=project_stereochemistry_silver_records(
                    records,
                    cast("ArrowSchema | None", silver_schema),
                    self._config.data_schema,
                ),
                primary_keys=list(self._table_config.primary_keys),
                schema=cast("ArrowSchema", silver_schema),
                mode=self._silver_mode,
                partition_cols=list(self._table_config.partition_cols),
                on_schema_mismatch=self._table_config.on_schema_mismatch,
                column_order=column_order,
                bronze_refs=bronze_refs,
                key_nullability_rules=(
                    list(self._config.dq_config.key_nullability_rules)
                    if self._config.dq_config is not None
                    else None
                ),
                run_id=self._context.run_id,
                run_type=self._context.run_type,
                source_batch_id=batch_id,
                ingestion_ts=ingestion_ts,
            )
            silver_result: SilverWriteResult | None = await self._storage.write_silver(
                request
            )
            self._end_span(span)
            return silver_result
        except OPERATION_ERRORS as error:
            self._end_span(span, error)
            raise
        except BaseException:
            self._end_span(span)
            raise

    async def write_gold(
        self,
        records: list[GoldRecord],
        silver_refs: list[SilverWriteResult] | None = None,
    ) -> GoldWriteReceipt:
        """Validate and write schema-projected records to Gold."""
        await self._validate_lock("write_gold")
        span = self._start_span("write_gold", "gold", len(records))
        try:
            records, available_cols, schema_payload = prepare_validated_gold_write(
                self, records
            )
            quarantined_receipt = await release_pending_gold_quarantine(
                self, records, schema_payload
            )
            if quarantined_receipt is not None:
                self._end_span(span)
                return quarantined_receipt

            column_order, rename_map = self._resolve_layer_columns(
                "gold", available_cols
            )
            records, column_order, schema_payload = self._apply_layer_renames(
                records, column_order, schema_payload, rename_map
            )
            receipt = await observe_gold_write(
                self._storage.write_gold(
                    table_name=self._gold_table_name,
                    records=records,
                    schema=schema_payload,
                    primary_keys=list(self._table_config.primary_keys),
                    mode=self._gold_mode,
                    scd_config=self._config.scd_config,
                    column_order=column_order,
                    ingestion_ts=self._resolve_gold_ingestion_ts(),
                    run_id=self._context.run_id,
                    silver_refs=silver_refs,
                ),
                len(records),
            )
            self._end_span(span)
            return receipt
        except OPERATION_ERRORS as error:
            self._end_span(span, error)
            raise
        except BaseException:
            self._end_span(span)
            raise

    def _prepare_gold_records(
        self,
        records: list[GoldRecord],
        *,
        schema: object | None = None,
    ) -> tuple[list[GoldRecord], list[str]]:
        """Project records to schema and compute available columns."""
        return prepare_gold_records(self, records, schema=schema)
