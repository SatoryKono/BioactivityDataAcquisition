"""Quarantine and silver-filter projections for the batch metrics recorder."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.application.core._quarantine_metrics_support import (
    record_service_quarantined_records,
    record_service_silver_filter_rejection,
)
from bioetl.domain.types import ErrorType

if TYPE_CHECKING:
    from bioetl.application.observability.pipeline_metrics import (
        PipelineMetricsRecorder,
    )
    from bioetl.domain.ports import MetricsPort
    from bioetl.domain.types import JsonDict


class BatchQuarantineMetricsMixin:
    """Quarantine counters and bounded silver-filter rejection labels."""

    _metrics: MetricsPort | None
    _pipeline_metrics: PipelineMetricsRecorder
    _pipeline_label: str
    _run_type_label: str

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


__all__ = ["BatchQuarantineMetricsMixin"]
