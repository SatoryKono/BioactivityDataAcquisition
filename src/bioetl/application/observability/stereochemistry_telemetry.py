"""Bounded stereochemistry telemetry for compound transformers."""

from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator

    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.ports import LoggerPort, MetricsPort
    from bioetl.domain.types import BatchID

StereochemistryModeState = Literal[
    "disabled",
    "enabled",
    "toolkit_unavailable",
    "adapter_error",
]

TOOLKIT_UNAVAILABLE_STATUS = "toolkit_unavailable"
STEREOCHEMISTRY_RECORDS_METRIC = "bioetl_stereochemistry_records_total"
STEREOCHEMISTRY_BATCH_DURATION_METRIC = "bioetl_stereochemistry_batch_duration_seconds"
STEREOCHEMISTRY_STATE_EVENTS_METRIC = "bioetl_stereochemistry_state_events_total"
_MAX_COMMITTED_BATCH_IDS = 1024


def record_stereochemistry_mode_state(
    *,
    provider: str,
    state: StereochemistryModeState,
    metrics: MetricsPort | None,
    logger: LoggerPort | None,
    policy: StereoPolicy | None = None,
    error_type: str | None = None,
) -> None:
    """Emit a bounded state signal separating disabled, unavailable RDKit, and adapter errors."""
    if metrics is not None:
        metrics.increment_counter(
            STEREOCHEMISTRY_STATE_EVENTS_METRIC,
            1,
            {"provider": provider, "state": state},
        )
    if logger is None:
        return
    if state == "disabled":
        logger.debug(
            "stereochemistry_policy_disabled",
            provider=provider,
            state=state,
        )
        return
    if state == "enabled" and policy is not None:
        logger.info(
            "stereochemistry_policy_active",
            provider=provider,
            state=state,
            policy_version=policy.policy_version,
            max_isomers_limit=policy.max_isomers_limit,
            try_embedding_mode=policy.try_embedding_mode.value,
            random_seed=policy.random_seed,
        )
        return
    if state == TOOLKIT_UNAVAILABLE_STATUS:
        logger.warning(
            "stereochemistry_toolkit_unavailable",
            provider=provider,
            state=state,
            policy_version=policy.policy_version if policy is not None else None,
        )
        return
    logger.error(
        "stereochemistry_adapter_failure",
        provider=provider,
        state=state,
        policy_version=policy.policy_version if policy is not None else None,
        error_type=error_type or "unknown",
    )


@dataclass(slots=True)
class StereochemistryTelemetryRecorder:
    """Retry-safe batch accumulator for bounded stereochemistry observability."""

    provider: str
    metrics: MetricsPort | None = None
    logger: LoggerPort | None = None
    policy: StereoPolicy | None = None
    _pending_records: dict[int, tuple[str, float]] = field(default_factory=dict)
    _committed_order: deque[BatchID] = field(default_factory=deque)
    _committed_batches: set[BatchID] = field(default_factory=set)
    _toolkit_unavailable_emitted: bool = False
    _policy_logged: bool = False
    _collecting_batch: bool = False

    def attach_runtime(
        self,
        *,
        logger: LoggerPort | None = None,
        metrics: MetricsPort | None = None,
    ) -> None:
        """Bind pipeline runtime logger/metrics and emit policy info log once."""
        if self.metrics is None and metrics is not None:
            self.metrics = metrics
        if self.logger is None and logger is not None:
            self.logger = logger
        if (
            self.logger is not None
            and self.policy is not None
            and not self._policy_logged
        ):
            self._policy_logged = True
            self.logger.info(
                "stereochemistry_policy_active",
                provider=self.provider,
                state="enabled",
                policy_version=self.policy.policy_version,
                max_isomers_limit=self.policy.max_isomers_limit,
                try_embedding_mode=self.policy.try_embedding_mode.value,
                random_seed=self.policy.random_seed,
            )

    def begin_batch(self) -> None:
        """Reset staged observations when a new batch attempt starts."""
        if not self._collecting_batch:
            self._pending_records.clear()

    @contextmanager
    def collect_batch(self, batch_id: BatchID) -> Iterator[None]:
        """Commit once after every chunk succeeds and discard incomplete attempts."""
        if self._collecting_batch:
            raise RuntimeError("Stereochemistry batch collection is already active")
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
        self.commit_batch(batch_id)

    def stage_record(
        self,
        *,
        index: int,
        status: str,
        duration_seconds: float,
    ) -> None:
        """Stage one record outcome keyed by index so per-record retries do not double-count."""
        self._pending_records[index] = (status, max(0.0, duration_seconds))

    def log_warnings(
        self,
        *,
        status: str,
        policy_version: str,
        warnings: tuple[str, ...],
        input_source: str | None,
    ) -> None:
        """Log bounded stereochemistry calculation warnings without SMILES payloads."""
        if self.logger is None or not warnings:
            return
        self.logger.warning(
            "stereochemistry_calculation_warning",
            provider=self.provider,
            status=status,
            policy_version=policy_version,
            warnings=list(warnings),
            input_source=input_source,
        )

    def record_adapter_error(
        self,
        *,
        policy: StereoPolicy,
        error_type: str,
        input_source: str | None,
    ) -> None:
        """Emit an immediate adapter-failure signal distinct from toolkit_unavailable."""
        record_stereochemistry_mode_state(
            provider=self.provider,
            state="adapter_error",
            metrics=self.metrics,
            logger=None,
            policy=policy,
            error_type=error_type,
        )
        if self.logger is not None:
            self.logger.error(
                "stereochemistry_adapter_failure",
                provider=self.provider,
                state="adapter_error",
                policy_version=policy.policy_version,
                error_type=error_type,
                input_source=input_source,
            )

    def commit_batch(self, batch_id: BatchID) -> None:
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
        if self.metrics is not None:
            for status, count in sorted(status_counts.items()):
                self.metrics.increment_counter(
                    STEREOCHEMISTRY_RECORDS_METRIC,
                    count,
                    {"provider": self.provider, "status": status},
                )
            self.metrics.observe_histogram(
                STEREOCHEMISTRY_BATCH_DURATION_METRIC,
                total_duration,
                {"provider": self.provider},
            )
        if (
            TOOLKIT_UNAVAILABLE_STATUS in status_counts
            and not self._toolkit_unavailable_emitted
        ):
            self._toolkit_unavailable_emitted = True
            record_stereochemistry_mode_state(
                provider=self.provider,
                state="toolkit_unavailable",
                metrics=self.metrics,
                logger=self.logger,
                policy=self.policy,
            )
        self._mark_committed(batch_id)
        self._pending_records.clear()

    def _mark_committed(self, batch_id: BatchID) -> None:
        if len(self._committed_order) >= _MAX_COMMITTED_BATCH_IDS:
            evicted = self._committed_order.popleft()
            self._committed_batches.discard(evicted)
        self._committed_order.append(batch_id)
        self._committed_batches.add(batch_id)


__all__ = [
    "STEREOCHEMISTRY_BATCH_DURATION_METRIC",
    "STEREOCHEMISTRY_RECORDS_METRIC",
    "STEREOCHEMISTRY_STATE_EVENTS_METRIC",
    "StereochemistryModeState",
    "StereochemistryTelemetryRecorder",
    "record_stereochemistry_mode_state",
]
