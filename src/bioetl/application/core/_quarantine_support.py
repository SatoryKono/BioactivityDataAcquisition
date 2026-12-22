"""Private request builders and high-level orchestration for quarantine flows."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from bioetl.application.core._quarantine_metrics_support import (
    FILTERED_OUT_SILVER,
    filtered_reason_code_from_details,
    iter_dq_quarantine_parts,
    record_filtered_quarantine_metrics,
    track_processed_quarantined,
    track_quarantine_metrics,
)
from bioetl.application.core._quarantine_write_support import (
    write_quarantine_request_with_events,
    write_quarantine_requests_with_events,
)
from bioetl.domain.ports import QuarantineWriteRequest
from bioetl.domain.types import BatchID, BronzeRecord, ErrorType, RunID

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bioetl.application.core._quarantine_entries import DQQuarantineEntry
    from bioetl.application.core.batch_metrics import BatchMetricsRecorderService
    from bioetl.application.observability.domain_event_emitter import (
        DomainEventEmitterProtocol,
    )
    from bioetl.application.observability.pipeline_metrics import (
        PipelineMetricsRecorder,
    )
    from bioetl.domain.ports import MetricsPort, QuarantinePort


@dataclass(frozen=True, slots=True)
class QuarantineRuntimeDependencies:
    """Shared runtime ports used by quarantine write helpers."""

    quarantine: QuarantinePort
    emitter: DomainEventEmitterProtocol | None
    pipeline_name: str
    metrics: MetricsPort | None
    pipeline_metrics: PipelineMetricsRecorder
    batch_metrics: BatchMetricsRecorderService | None
    run_type: str = "unknown"
    stage: str = "silver"


def build_quarantine_runtime_ports(
    *,
    quarantine: QuarantinePort,
    emitter: DomainEventEmitterProtocol | None,
    pipeline_name: str,
    metrics: MetricsPort | None,
    pipeline_metrics: PipelineMetricsRecorder,
    batch_metrics: BatchMetricsRecorderService | None,
    run_type: str = "unknown",
    stage: str = "silver",
) -> QuarantineRuntimeDependencies:
    """Build runtime ports from quarantine manager state."""
    return QuarantineRuntimeDependencies(
        quarantine=quarantine,
        emitter=emitter,
        pipeline_name=pipeline_name,
        metrics=metrics,
        pipeline_metrics=pipeline_metrics,
        batch_metrics=batch_metrics,
        run_type=run_type,
        stage=stage,
    )


async def persist_dq_quarantine_request(
    ports: QuarantineRuntimeDependencies,
    *,
    request: QuarantineWriteRequest,
    error_type: ErrorType,
    error_details: str,
    batch_id: BatchID,
    run_id: RunID | None,
    ingestion_ts: datetime,
) -> None:
    """Write one DQ quarantine request and emit metrics/events."""
    await write_quarantine_request_with_events(
        quarantine=ports.quarantine,
        request=request,
        emitter=ports.emitter,
        pipeline_name=ports.pipeline_name,
        error_code=error_type.value,
        error_message=error_details,
        batch_id=batch_id,
        run_id=run_id,
        ingestion_ts=ingestion_ts,
    )
    track_quarantine_metrics(
        metrics=ports.metrics,
        pipeline_metrics=ports.pipeline_metrics,
        batch_metrics=ports.batch_metrics,
        pipeline_name=ports.pipeline_name,
        run_type=ports.run_type,
        error_type=error_type,
        count=1,
        stage=ports.stage,
        reason_code=error_type.value,
    )
    # Flat records_quarantined feeds bronze_partitioned (silver-side). Gold-layer
    # schema quarantine must stay on the gold bucket only (#10579).
    if ports.stage == "silver":
        track_processed_quarantined(
            metrics=ports.metrics,
            batch_metrics=ports.batch_metrics,
            pipeline_name=ports.pipeline_name,
            run_type=ports.run_type,
            count=1,
        )


async def persist_dq_quarantine_requests(
    ports: QuarantineRuntimeDependencies,
    *,
    requests: list[QuarantineWriteRequest],
    records: Sequence[DQQuarantineEntry | tuple[BronzeRecord, ErrorType, str]],
    batch_id: BatchID,
    run_id: RunID | None,
    ingestion_ts: datetime,
) -> None:
    """Write multiple DQ quarantine requests and emit metrics/events."""
    parts = tuple(iter_dq_quarantine_parts(records))
    await write_quarantine_requests_with_events(
        quarantine=ports.quarantine,
        requests=requests,
        emitter=ports.emitter,
        pipeline_name=ports.pipeline_name,
        error_codes=tuple(error_type.value for _, error_type, _, _ in parts),
        error_messages=tuple(error_details for _, _, error_details, _ in parts),
        batch_id=batch_id,
        run_id=run_id,
        ingestion_ts=ingestion_ts,
    )
    reason_counts: dict[tuple[ErrorType, str], int] = {}
    for _, error_type, _, reason_code in parts:
        key = (error_type, reason_code)
        reason_counts[key] = reason_counts.get(key, 0) + 1
    for (error_type, reason_code), count in reason_counts.items():
        track_quarantine_metrics(
            metrics=ports.metrics,
            pipeline_metrics=ports.pipeline_metrics,
            batch_metrics=ports.batch_metrics,
            pipeline_name=ports.pipeline_name,
            run_type=ports.run_type,
            error_type=error_type,
            count=count,
            stage=ports.stage,
            reason_code=reason_code,
        )
    if ports.stage == "silver":
        track_processed_quarantined(
            metrics=ports.metrics,
            batch_metrics=ports.batch_metrics,
            pipeline_name=ports.pipeline_name,
            run_type=ports.run_type,
            count=len(requests),
        )


def _filtered_reason_code_from_request(request: QuarantineWriteRequest) -> str:
    """Resolve accounting reason from quarantine request metadata."""
    metadata = request.get("metadata")
    details = None
    if isinstance(metadata, dict):
        details = metadata.get("error_details")
    return filtered_reason_code_from_details(details)


async def persist_filtered_quarantine_request(
    ports: QuarantineRuntimeDependencies,
    *,
    request: QuarantineWriteRequest,
    error_details: str,
    batch_id: BatchID,
    run_id: RunID | None,
    ingestion_ts: datetime,
) -> None:
    """Write one filter-rejection quarantine request and emit metrics/events."""
    await write_quarantine_request_with_events(
        quarantine=ports.quarantine,
        request=request,
        emitter=ports.emitter,
        pipeline_name=ports.pipeline_name,
        error_code=FILTERED_OUT_SILVER,
        error_message=error_details,
        batch_id=batch_id,
        run_id=run_id,
        ingestion_ts=ingestion_ts,
    )
    record_filtered_quarantine_metrics(
        metrics=ports.metrics,
        pipeline_metrics=ports.pipeline_metrics,
        count=1,
        reason_code=_filtered_reason_code_from_request(request),
        record_accounting=True,
    )


async def persist_filtered_quarantine_requests(
    ports: QuarantineRuntimeDependencies,
    *,
    requests: list[QuarantineWriteRequest],
    reasons: Sequence[str],
    batch_id: BatchID,
    run_id: RunID | None,
    ingestion_ts: datetime,
) -> None:
    """Write multiple filter-rejection quarantine requests and emit metrics."""
    await write_quarantine_requests_with_events(
        quarantine=ports.quarantine,
        requests=requests,
        emitter=ports.emitter,
        pipeline_name=ports.pipeline_name,
        error_codes=tuple(FILTERED_OUT_SILVER for _ in reasons),
        error_messages=tuple(reasons),
        batch_id=batch_id,
        run_id=run_id,
        ingestion_ts=ingestion_ts,
    )
    # Durable write owns filtered removals: one pipeline metric + per-reason rows.
    reason_counts = Counter(
        _filtered_reason_code_from_request(request) for request in requests
    )
    record_filtered_quarantine_metrics(
        metrics=ports.metrics,
        pipeline_metrics=ports.pipeline_metrics,
        count=len(requests),
        reason_code=FILTERED_OUT_SILVER,
        record_accounting=False,
        emit_pipeline_metric=True,
    )
    for reason_code, count in sorted(reason_counts.items()):
        record_filtered_quarantine_metrics(
            metrics=ports.metrics,
            pipeline_metrics=ports.pipeline_metrics,
            count=count,
            reason_code=reason_code,
            record_accounting=True,
            emit_pipeline_metric=False,
        )
