"""Bounded stereochemistry telemetry for compound transformers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

from bioetl.application.observability._telemetry_batch import (
    _CompoundTelemetryRecorder,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import StereoPolicy
    from bioetl.domain.ports import LoggerPort, MetricsPort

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
class StereochemistryTelemetryRecorder(_CompoundTelemetryRecorder["StereoPolicy"]):
    """Retry-safe batch accumulator for bounded stereochemistry observability."""

    policy: StereoPolicy | None = None

    records_metric: ClassVar[str] = STEREOCHEMISTRY_RECORDS_METRIC
    duration_metric: ClassVar[str] = STEREOCHEMISTRY_BATCH_DURATION_METRIC
    batch_scope: ClassVar[str] = "Stereochemistry"
    warning_event: ClassVar[str] = "stereochemistry_calculation_warning"
    adapter_error_event: ClassVar[str] = "stereochemistry_adapter_failure"

    def attach_runtime(
        self,
        *,
        logger: LoggerPort | None = None,
        metrics: MetricsPort | None = None,
    ) -> None:
        """Bind pipeline runtime logger/metrics and emit policy info log once."""
        self.bind_runtime(logger=logger, metrics=metrics)
        runtime_logger = self.logger
        if self.policy is None or runtime_logger is None:
            return
        if not self.policy_log_due():
            return
        self._policy_logged = True
        runtime_logger.info(
            "stereochemistry_policy_active",
            provider=self.provider,
            state="enabled",
            policy_version=self.policy.policy_version,
            max_isomers_limit=self.policy.max_isomers_limit,
            try_embedding_mode=self.policy.try_embedding_mode.value,
            random_seed=self.policy.random_seed,
        )

    def emit_adapter_error(self, *, policy: StereoPolicy, error_type: str) -> None:
        """Emit the bounded stereochemistry adapter-error state signal."""
        record_stereochemistry_mode_state(
            provider=self.provider,
            state="adapter_error",
            metrics=self.metrics,
            logger=None,
            policy=policy,
            error_type=error_type,
        )

    def report_toolkit_unavailable(self) -> None:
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
