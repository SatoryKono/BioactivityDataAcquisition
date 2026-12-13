"""Shared retry-safe batch telemetry for the compound observability recorders.

The window stages per-record outcomes by index so per-record retries do not
double-count, and flushes each committed batch id exactly once. The recorder
base publishes the shared batch shape: the stereochemistry and parent-structure
recorders differ only in their metric names, log events and mode wording.
"""

from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from bioetl.domain.ports import LoggerPort, MetricsPort
    from bioetl.domain.types import BatchID

__all__ = ["_CompoundTelemetryRecorder", "_TelemetryBatchWindow"]

_MAX_COMMITTED_BATCH_IDS = 1024
_TOOLKIT_UNAVAILABLE_STATUS = "toolkit_unavailable"


class _PolicyVersion(Protocol):
    """The policy surface the shared recorder reads."""

    @property
    def policy_version(self) -> str:
        """Return the stable policy version of the owning policy."""
        ...


@dataclass(slots=True)
class _TelemetryBatchWindow:
    """Retry-safe staging window shared by the compound telemetry recorders."""

    _pending_records: dict[int, tuple[str, float]] = field(default_factory=dict)
    _committed_order: deque[BatchID] = field(default_factory=deque)
    _committed_batches: set[BatchID] = field(default_factory=set)
    _toolkit_unavailable_emitted: bool = False
    _collecting_batch: bool = False

    def begin_batch(self) -> None:
        """Reset staged observations when a new batch attempt starts."""
        if not self._collecting_batch:
            self._pending_records.clear()

    @contextmanager
    def collect_batch(
        self,
        batch_id: BatchID,
        *,
        scope: str,
        records_metric: str,
        duration_metric: str,
        provider: str,
        metrics: MetricsPort | None,
        on_toolkit_unavailable: Callable[[], None] | None,
    ) -> Iterator[None]:
        """Commit once after every chunk succeeds and discard incomplete attempts."""
        if self._collecting_batch:
            raise RuntimeError(f"{scope} batch collection is already active")
        self._pending_records.clear()
        self._collecting_batch = True
        completed = False
        try:
            yield
            completed = True
        finally:
            self._collecting_batch = False
            if not completed:
                self._pending_records.clear()
        self.commit_batch(
            batch_id,
            records_metric=records_metric,
            duration_metric=duration_metric,
            provider=provider,
            metrics=metrics,
            on_toolkit_unavailable=on_toolkit_unavailable,
        )

    def stage_record(
        self,
        *,
        index: int,
        status: str,
        duration_seconds: float,
    ) -> None:
        """Stage one record outcome keyed by index so per-record retries do not double-count."""
        self._pending_records[index] = (status, max(0.0, duration_seconds))

    def commit_batch(
        self,
        batch_id: BatchID,
        *,
        records_metric: str,
        duration_metric: str,
        provider: str,
        metrics: MetricsPort | None,
        on_toolkit_unavailable: Callable[[], None] | None,
    ) -> None:
        """Flush staged batch metrics once per committed batch_id (retry boundary)."""
        if self._collecting_batch:
            return
        if batch_id in self._committed_batches:
            self._pending_records.clear()
            return
        if not self._pending_records:
            return
        status_counts: Counter[str] = Counter()
        total_duration = 0.0
        for status, duration in self._pending_records.values():
            status_counts[status] += 1
            total_duration += duration
        if metrics is not None:
            for status, count in sorted(status_counts.items()):
                metrics.increment_counter(
                    records_metric,
                    count,
                    {"provider": provider, "status": status},
                )
            metrics.observe_histogram(
                duration_metric,
                total_duration,
                {"provider": provider},
            )
        if (
            _TOOLKIT_UNAVAILABLE_STATUS in status_counts
            and not self._toolkit_unavailable_emitted
            and on_toolkit_unavailable is not None
        ):
            self._toolkit_unavailable_emitted = True
            on_toolkit_unavailable()
        self._mark_committed(batch_id)
        self._pending_records.clear()

    def _mark_committed(self, batch_id: BatchID) -> None:
        if len(self._committed_order) >= _MAX_COMMITTED_BATCH_IDS:
            evicted = self._committed_order.popleft()
            self._committed_batches.discard(evicted)
        self._committed_order.append(batch_id)
        self._committed_batches.add(batch_id)


@dataclass(slots=True)
class _CompoundTelemetryRecorder[P: _PolicyVersion]:
    """Shared retry-safe batch recorder for the compound telemetry surfaces.

    The stereochemistry and parent-structure recorders publish the same bounded
    shapes: one staged outcome per record index, one aggregate per committed
    batch id and a one-time mode signal. Only the metric names, the log events
    and the mode wording differ, so the shared shape lives here.
    """

    provider: str
    metrics: MetricsPort | None = None
    logger: LoggerPort | None = None
    _policy_logged: bool = False
    _window: _TelemetryBatchWindow = field(default_factory=_TelemetryBatchWindow)

    records_metric: ClassVar[str]
    duration_metric: ClassVar[str]
    batch_scope: ClassVar[str]
    warning_event: ClassVar[str]
    adapter_error_event: ClassVar[str]

    def bind_runtime(
        self,
        *,
        logger: LoggerPort | None = None,
        metrics: MetricsPort | None = None,
    ) -> None:
        """Bind the pipeline runtime logger and metrics."""
        if self.metrics is None and metrics is not None:
            self.metrics = metrics
        if self.logger is None and logger is not None:
            self.logger = logger

    def policy_log_due(self) -> bool:
        """Report whether the one-time policy log is still due."""
        return self.logger is not None and not self._policy_logged

    def begin_batch(self) -> None:
        """Reset staged observations when a new batch attempt starts."""
        self._window.begin_batch()

    @contextmanager
    def collect_batch(self, batch_id: BatchID) -> Iterator[None]:
        """Commit once after every chunk succeeds and discard incomplete attempts."""
        with self._window.collect_batch(
            batch_id,
            scope=self.batch_scope,
            records_metric=self.records_metric,
            duration_metric=self.duration_metric,
            provider=self.provider,
            metrics=self.metrics,
            on_toolkit_unavailable=self.report_toolkit_unavailable,
        ):
            yield

    def stage_record(
        self,
        *,
        index: int,
        status: str,
        duration_seconds: float,
    ) -> None:
        """Stage one record outcome keyed by index so per-record retries do not double-count."""
        self._window.stage_record(
            index=index, status=status, duration_seconds=duration_seconds
        )

    def log_warnings(
        self,
        *,
        status: str,
        policy_version: str,
        warnings: tuple[str, ...],
        input_source: str | None,
    ) -> None:
        """Log bounded calculation warnings without structure payloads."""
        if self.logger is None or not warnings:
            return
        self.logger.warning(
            self.warning_event,
            provider=self.provider,
            status=status,
            policy_version=policy_version,
            warnings=list(warnings),
            input_source=input_source,
        )

    def record_adapter_error(
        self,
        *,
        policy: P,
        error_type: str,
        input_source: str | None,
    ) -> None:
        """Emit an immediate adapter-failure signal distinct from toolkit_unavailable."""
        self.emit_adapter_error(policy=policy, error_type=error_type)
        if self.logger is not None:
            self.logger.error(
                self.adapter_error_event,
                provider=self.provider,
                state="adapter_error",
                policy_version=policy.policy_version,
                error_type=error_type or "unknown",
                input_source=input_source,
            )

    def commit_batch(self, batch_id: BatchID) -> None:
        """Flush staged batch metrics once per committed batch_id (retry boundary)."""
        self._window.commit_batch(
            batch_id,
            records_metric=self.records_metric,
            duration_metric=self.duration_metric,
            provider=self.provider,
            metrics=self.metrics,
            on_toolkit_unavailable=self.report_toolkit_unavailable,
        )

    def emit_adapter_error(self, *, policy: P, error_type: str) -> None:
        """Emit the bounded adapter-error state signal for this recorder."""
        raise NotImplementedError

    def report_toolkit_unavailable(self) -> None:
        """Emit the one-time toolkit-unavailable mode signal for this recorder."""
        raise NotImplementedError
