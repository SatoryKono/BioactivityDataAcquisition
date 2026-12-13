"""Shared retry-safe batch window for compound observability recorders.

The window stages per-record outcomes by index so per-record retries do not
double-count, and flushes each committed batch id exactly once. It keeps no
identity: the calling recorder passes its provider, metric names, and
mode-state callback on every use, so metric labels always come from the
recorder that owns the batch.
"""

from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from bioetl.domain.ports import MetricsPort
    from bioetl.domain.types import BatchID

__all__ = ["_TelemetryBatchWindow"]

_MAX_COMMITTED_BATCH_IDS = 1024
_TOOLKIT_UNAVAILABLE_STATUS = "toolkit_unavailable"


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
