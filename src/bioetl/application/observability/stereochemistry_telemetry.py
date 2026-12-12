"""Bounded stereochemistry telemetry for compound transformers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from bioetl.application.observability._telemetry_batch import TelemetryBatchWindow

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
    _policy_logged: bool = False
    _window: TelemetryBatchWindow | None = None

    def _batch_window(self) -> TelemetryBatchWindow:
        """Return the shared retry-safe staging window for this recorder."""
        if self._window is None:
            self._window = TelemetryBatchWindow(
                scope="Stereochemistry",
                provider=self.provider,
                metrics=self.metrics,
                logger=self.logger,
            )
        self._window.metrics = self.metrics
        self._window.logger = self.logger
        return self._window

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
        self._batch_window().begin_batch()

    @contextmanager
    def collect_batch(self, batch_id: BatchID) -> Iterator[None]:
        """Commit once after every chunk succeeds and discard incomplete attempts."""
        with self._batch_window().collect_batch(
            batch_id,
            records_metric=STEREOCHEMISTRY_RECORDS_METRIC,
            duration_metric=STEREOCHEMISTRY_BATCH_DURATION_METRIC,
            on_toolkit_unavailable=self._report_toolkit_unavailable,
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
        self._batch_window().stage_record(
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
        self._batch_window().commit_batch(
            batch_id,
            records_metric=STEREOCHEMISTRY_RECORDS_METRIC,
            duration_metric=STEREOCHEMISTRY_BATCH_DURATION_METRIC,
            on_toolkit_unavailable=self._report_toolkit_unavailable,
        )

    def _report_toolkit_unavailable(self) -> None:
        """Emit the one-time toolkit-unavailable mode signal for this recorder."""
        record_stereochemistry_mode_state(
            provider=self.provider,
            state="toolkit_unavailable",
            metrics=self.metrics,
            logger=self.logger,
            policy=self.policy,
        )


__all__ = [
    "STEREOCHEMISTRY_BATCH_DURATION_METRIC",
    "STEREOCHEMISTRY_RECORDS_METRIC",
    "STEREOCHEMISTRY_STATE_EVENTS_METRIC",
    "StereochemistryModeState",
    "StereochemistryTelemetryRecorder",
    "record_stereochemistry_mode_state",
]
