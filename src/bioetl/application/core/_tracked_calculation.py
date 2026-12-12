"""Shared run-scoped calculation with bounded telemetry.

Compound services share one timed execution path: choose the counting input,
run the injected calculator, re-raise adapter failures after a bounded error
report, and stage the outcome with per-record telemetry exactly once. The
published columns stay with each service; only the execution shape is shared.
"""

from __future__ import annotations

import abc
import time
from typing import Protocol

__all__ = ["TrackedCalculationService", "TrackedOutcome", "TrackedTelemetryProtocol"]


class _OutcomeStatus(Protocol):
    """A result status carrying a stable machine-readable value."""

    @property
    def value(self) -> str:
        """Return the stable machine-readable status value."""
        ...


class TrackedOutcome(Protocol):
    """The smallest result surface a tracked calculation publishes."""

    @property
    def status(self) -> _OutcomeStatus:
        """Return the outcome status."""
        ...

    @property
    def policy_version(self) -> str:
        """Return the policy version that produced the outcome."""
        ...

    @property
    def warnings(self) -> tuple[str, ...]:
        """Return the bounded warnings recorded with the outcome."""
        ...


class TrackedTelemetryProtocol[P](Protocol):
    """The smallest telemetry surface a tracked calculation needs."""

    def stage_record(self, *, index: int, status: str, duration_seconds: float) -> None:
        """Stage one record outcome keyed by index."""
        ...

    def log_warnings(
        self,
        *,
        status: str,
        policy_version: str,
        warnings: tuple[str, ...],
        input_source: str | None,
    ) -> None:
        """Log bounded calculation warnings without structure payloads."""
        ...

    def record_adapter_error(
        self, *, policy: P, error_type: str, input_source: str | None
    ) -> None:
        """Record an adapter failure and let the caller re-raise it."""
        ...


class TrackedCalculationService[P, R: TrackedOutcome](abc.ABC):
    """Run a compound calculation with timing and bounded per-record telemetry."""

    policy: P
    telemetry: TrackedTelemetryProtocol[P] | None

    _ADAPTER_ERRORS: tuple[type[BaseException], ...] = (
        ArithmeticError,
        LookupError,
        RuntimeError,
        TypeError,
        ValueError,
    )

    @abc.abstractmethod
    def calculate(self, smiles: str | None) -> R | None:
        """Run the injected calculator for one structure."""
        ...

    def run(
        self, smiles: str | None, source: str | None, *, index: int = 0
    ) -> R | None:
        """Run the calculation with telemetry, returning null when disabled."""
        started = time.perf_counter()
        try:
            result = self.calculate(smiles)
        except self._ADAPTER_ERRORS as error:
            if self.telemetry is not None:
                self.telemetry.record_adapter_error(
                    policy=self.policy,
                    error_type=type(error).__name__,
                    input_source=source,
                )
            raise
        elapsed = time.perf_counter() - started
        if result is None:
            return None
        if self.telemetry is not None:
            self.telemetry.stage_record(
                index=index, status=result.status.value, duration_seconds=elapsed
            )
            if result.warnings:
                self.telemetry.log_warnings(
                    status=result.status.value,
                    policy_version=result.policy_version,
                    warnings=result.warnings,
                    input_source=source,
                )
        return result
