"""Bounded parent-structure telemetry for compound transformers.

Metrics carry only the provider and the outcome status, so removal shares,
ambiguity, mixture and error rates can be measured without ever placing a
structure in a label. Warnings are logged without structure payloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

from bioetl.application.observability._telemetry_batch import (
    _CompoundTelemetryRecorder,
)

if TYPE_CHECKING:
    from bioetl.domain.config.runtime import ParentStructurePolicy
    from bioetl.domain.ports import LoggerPort, MetricsPort

ParentModeState = Literal[
    "disabled",
    "enabled",
    "dictionary_unavailable",
    "toolkit_unavailable",
    "adapter_error",
]

TOOLKIT_UNAVAILABLE_STATUS = "toolkit_unavailable"
PARENT_RECORDS_METRIC = "bioetl_parent_records_total"
PARENT_BATCH_DURATION_METRIC = "bioetl_parent_batch_duration_seconds"
PARENT_STATE_EVENTS_METRIC = "bioetl_parent_state_events_total"


def record_parent_mode_state(
    *,
    provider: str,
    state: ParentModeState,
    metrics: MetricsPort | None,
    logger: LoggerPort | None,
    policy: ParentStructurePolicy | None = None,
    error_type: str | None = None,
) -> None:
    """Emit a bounded state signal separating disabled, unavailable and error modes."""
    if metrics is not None:
        metrics.increment_counter(
            PARENT_STATE_EVENTS_METRIC,
            1,
            {"provider": provider, "state": state},
        )
    if logger is None:
        return
    if state == "disabled":
        logger.debug(
            "parent_policy_disabled",
            provider=provider,
            state=state,
        )
        return
    if state == "enabled" and policy is not None:
        logger.info(
            "parent_policy_active",
            provider=provider,
            state=state,
            policy_version=policy.policy_version,
        )
        return
    if state == TOOLKIT_UNAVAILABLE_STATUS:
        logger.warning(
            "parent_toolkit_unavailable",
            provider=provider,
            state=state,
            policy_version=policy.policy_version if policy is not None else None,
        )
        return
    logger.error(
        "parent_adapter_failure",
        provider=provider,
        state=state,
        policy_version=policy.policy_version if policy is not None else None,
        error_type=error_type or "unknown",
    )


@dataclass(slots=True)
class ParentStructureTelemetryRecorder(
    _CompoundTelemetryRecorder["ParentStructurePolicy"]
):
    """Retry-safe batch accumulator for bounded parent observability."""

    policy: ParentStructurePolicy | None = None

    records_metric: ClassVar[str] = PARENT_RECORDS_METRIC
    duration_metric: ClassVar[str] = PARENT_BATCH_DURATION_METRIC
    batch_scope: ClassVar[str] = "Parent"
    warning_event: ClassVar[str] = "parent_calculation_warning"
    adapter_error_event: ClassVar[str] = "parent_adapter_failure"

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
            "parent_policy_active",
            provider=self.provider,
            state="enabled",
            policy_version=self.policy.policy_version,
        )

    def emit_adapter_error(
        self, *, policy: ParentStructurePolicy, error_type: str
    ) -> None:
        """Emit the bounded parent adapter-error state signal."""
        record_parent_mode_state(
            provider=self.provider,
            state="adapter_error",
            metrics=self.metrics,
            logger=None,
            policy=policy,
            error_type=error_type,
        )

    def report_toolkit_unavailable(self) -> None:
        """Emit the one-time toolkit-unavailable mode signal for this recorder."""
        record_parent_mode_state(
            provider=self.provider,
            state="toolkit_unavailable",
            metrics=self.metrics,
            logger=self.logger,
            policy=self.policy,
        )


__all__ = [
    "PARENT_BATCH_DURATION_METRIC",
    "PARENT_RECORDS_METRIC",
    "PARENT_STATE_EVENTS_METRIC",
    "ParentModeState",
    "ParentStructureTelemetryRecorder",
    "record_parent_mode_state",
]
