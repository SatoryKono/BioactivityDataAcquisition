"""Batch metrics recording helper."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.core._quarantine_metrics_support import (
    record_service_quarantined_records,
    record_service_silver_filter_rejection,
)
from bioetl.application.core.batch_metrics_accounting import (
    _FLOW_ACCOUNTING_STAGES,
    _record_batch_lifecycle_event,
    _record_error_event_metric,
    _record_filtered_out_stage_metrics,
    _record_processed_stage_accounting,
    _record_stage_outcome_accounting,
    _record_terminal_exposure_metrics,
)
from bioetl.application.observability.pipeline_metrics import PipelineMetricsRecorder
from bioetl.domain.run_reports.context import get_stage_accounting
from bioetl.domain.run_reports.models import StageId
from bioetl.domain.types import ErrorType

if TYPE_CHECKING:
    from bioetl.application.core.stereochemistry import (
        StereochemistryBatchMetricsService,
    )
    from bioetl.domain.ports import MetricsPort
    from bioetl.domain.types import BatchID, JsonDict


class BatchMetricsRecorderService:
    """Record bounded batch-processing metrics; methods are metrics-safe no-ops."""

    def __init__(
        self,
        metrics: MetricsPort | None,
        pipeline_label: str,
        run_type_label: str,
        pipeline_metrics: PipelineMetricsRecorder | None = None,
        stereochemistry_telemetry: StereochemistryBatchMetricsService | None = None,
    ) -> None:
        """Initialize pipeline-scoped batch metrics helpers."""
        self._metrics = metrics
        self._pipeline_label = pipeline_label
        self._run_type_label = run_type_label
        if pipeline_metrics is None:
            pipeline_metrics = PipelineMetricsRecorder(metrics, pipeline_label)
        self._pipeline_metrics = pipeline_metrics
        self._stereochemistry_telemetry = stereochemistry_telemetry
        self._error_count = 0
        self._batch_error_count = 0
        self._bronze_records_observed = 0

    @property
    def error_count(self) -> int:
        return self._error_count

    @property
    def batch_error_count(self) -> int:
        """Return errors recorded for the current batch."""
        return self._batch_error_count

    def begin_batch(self) -> None:
        """Reset per-batch error accounting before transform/finalize."""
        self._batch_error_count = 0
        if self._stereochemistry_telemetry is not None:
            self._stereochemistry_telemetry.begin_batch()
        for error_type in ErrorType:
            if error_type.is_data_quality():
                self.track_quarantined_records(error_type, 0)

    def commit_stereochemistry_batch(self, batch_id: BatchID | None) -> None:
        """Commit staged stereochemistry metrics once on batch finalization."""
        if self._stereochemistry_telemetry is not None and batch_id is not None:
            self._stereochemistry_telemetry.commit_batch(batch_id)

    def track_batch_size(self, stage: str, size: int) -> None:
        """Record a batch-size histogram sample for one processing stage."""
        if self._metrics:
            self._metrics.observe_histogram(
                "bioetl_batch_size_records",
                size,
                {"pipeline": self._pipeline_label, "stage": stage},
            )

    def track_records_fetched(self, count: int) -> None:
        """Record the bounded fetched-side record-flow projection."""
        self._pipeline_metrics.record_record_flow(
            run_type=self._run_type_label,
            flow_stage="fetched",
            count=count,
        )
        self._pipeline_metrics.record_stage_records(
            run_type=self._run_type_label,
            stage="input",
            outcome="fetched",
            count=count,
        )
        accounting = get_stage_accounting()
        if accounting is not None and count > 0:
            accounting.record_in(StageId.EXTRACT.value, count)
            accounting.mark_instrumented(StageId.EXTRACT.value)

    def track_batch_created(self, *, stage: str, count: int) -> None:
        """Record one successful batch-created lifecycle projection."""
        _record_batch_lifecycle_event(
            self._pipeline_metrics,
            run_type_label=self._run_type_label,
            event="created",
            stage=stage,
            status="success",
            record_count=count,
        )

    def track_batch_written(self, *, stage: str, count: int) -> None:
        """Record one successful batch-written lifecycle projection."""
        _record_batch_lifecycle_event(
            self._pipeline_metrics,
            run_type_label=self._run_type_label,
            event="written",
            stage=stage,
            status="success",
            record_count=count,
        )

    def track_batch_failed(self, *, stage: str, count: int = 0) -> None:
        """Record one failed batch lifecycle projection."""
        _record_batch_lifecycle_event(
            self._pipeline_metrics,
            run_type_label=self._run_type_label,
            event="failed",
            stage=stage,
            status="failed",
            record_count=count,
        )

    def track_processed_records(self, stage: str, count: int) -> None:
        """Record processed-record counters and canonical flow projections."""
        if stage == "bronze":
            self._bronze_records_observed += count
        if self._metrics:
            self._metrics.increment_counter(
                "bioetl_records_processed_total",
                count,
                {
                    "pipeline": self._pipeline_label,
                    "stage": stage,
                    "run_type": self._run_type_label,
                },
            )
        if stage in _FLOW_ACCOUNTING_STAGES:
            self._pipeline_metrics.record_record_flow(
                run_type=self._run_type_label,
                flow_stage=stage,
                count=count,
            )
        if stage == "filtered_out":
            _record_filtered_out_stage_metrics(
                self._pipeline_metrics,
                run_type_label=self._run_type_label,
                count=count,
            )
            return
        _record_processed_stage_accounting(stage, count)

    def track_error(self, stage: str, error_type: ErrorType) -> None:
        """Record one stage-scoped error occurrence."""
        self._error_count += 1
        self._batch_error_count += 1
        _record_error_event_metric(
            self._metrics, self._pipeline_label, stage, error_type.value
        )

    def terminal_exposure(self) -> tuple[int, int]:
        """Return paired error events and Bronze records from this run only."""
        return self._error_count, self._bronze_records_observed

    def record_terminal_exposure(self, completed_timestamp: float) -> None:
        """Emit the last run's paired exposure without interpreting it as a counter."""
        _record_terminal_exposure_metrics(
            self._metrics,
            self._pipeline_label,
            self._run_type_label,
            self.terminal_exposure(),
            completed_timestamp,
        )

    def track_dq_validation_failure(
        self, stage: str, severity: str, count: int = 1
    ) -> None:
        """Record DQ validation failures with bounded stage/severity labels."""
        self._pipeline_metrics.record_dq_validation_failures(
            stage=stage,
            severity=severity,
            count=count,
        )

    def track_stage_records(
        self,
        *,
        stage: str,
        outcome: str,
        count: int,
    ) -> None:
        """Record one canonical stage-model outcome when the count is positive."""
        if count <= 0:
            return
        self._pipeline_metrics.record_stage_records(
            run_type=self._run_type_label,
            stage=stage,
            outcome=outcome,
            count=count,
        )
        _record_stage_outcome_accounting(stage, outcome, count)

    def track_quarantined_records(
        self,
        error_type: ErrorType,
        count: int,
        *,
        stage: str = "silver",
        reason_code: str | None = None,
    ) -> None:
        """Record quarantined-record counters and flow projections."""
        record_service_quarantined_records(
            metrics=self._metrics,
            pipeline_metrics=self._pipeline_metrics,
            pipeline_label=self._pipeline_label,
            run_type_label=self._run_type_label,
            error_type=error_type,
            count=count,
            stage=stage,
            reason_code=reason_code,
        )

    def track_silver_filter_rejection(
        self,
        details: JsonDict | None = None,
        count: int = 1,
        *,
        account: bool = False,
    ) -> None:
        """Emit bounded reject labels; account only when no durable filter write follows.

        Durable quarantine persistence owns filtered-out removals. Pass
        ``account=True`` for skip/fail policies that never persist a row.
        """
        record_service_silver_filter_rejection(
            pipeline_metrics=self._pipeline_metrics,
            run_type_label=self._run_type_label,
            details=details,
            count=count,
            account=account,
            emit_pipeline_metric=self._metrics is not None,
        )


BatchMetricsRecorder = BatchMetricsRecorderService
__all__ = ["BatchMetricsRecorder", "BatchMetricsRecorderService"]
