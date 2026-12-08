"""Private support helpers for HTTP circuit breaker state transitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

from bioetl.domain.exceptions import BioETLError, CircuitBreakerOpenError
from bioetl.domain.types import CircuitBreakerState, HealthStatus
from bioetl.infrastructure.adapters.circuit_breaker_contract import (
    CircuitBreakerSnapshot,
    CircuitBreakerTransitionEvent,
    on_failure_transition,
    on_success_transition,
)
from bioetl.infrastructure.adapters.http.request_timing import (
    HealthProbeDeadlineExceeded,
)
from bioetl.infrastructure.observability.circuit_breaker_mapping import (
    CIRCUIT_BREAKER_STATE_VALUES,
)

if TYPE_CHECKING:
    from bioetl.domain.ports import MetricsPort
    from bioetl.infrastructure.adapters.circuit_breaker_contract import (
        CircuitBreakerAttemptDecision,
    )

METRIC_CIRCUIT_BREAKER_STATE = "bioetl_circuit_breaker_state"
METRIC_CIRCUIT_BREAKER_OPEN_TOTAL = "bioetl_circuit_breaker_open_total"
METRIC_CIRCUIT_BREAKER_TRIPS = "bioetl_circuit_breaker_trips_total"
METRIC_CIRCUIT_BREAKER_SUCCESS = "bioetl_circuit_breaker_success_total"
METRIC_CIRCUIT_BREAKER_FAILURE = "bioetl_circuit_breaker_failure_total"

CALL_OPERATION_ERRORS: tuple[type[Exception], ...] = (
    BioETLError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
)


def _counts_http_status(status_code: int) -> bool:
    return status_code >= 500 or status_code == 429


@dataclass(slots=True)
class CircuitBreakerAttempt:
    """Admission identity and outcome for a single guarded operation."""

    generation: int
    recovery: bool
    failed: bool = False

    def counts_error(self, exc: Exception) -> bool:
        if isinstance(exc, HealthProbeDeadlineExceeded):
            return self.recovery or (
                exc.response is not None
                and _counts_http_status(exc.response.status_code)
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return _counts_http_status(exc.response.status_code)
        return not isinstance(exc, CircuitBreakerOpenError)

    def record_result(self, result: object) -> None:
        self.failed = (
            isinstance(result, httpx.Response)
            and _counts_http_status(result.status_code)
        ) or (self.recovery and result is HealthStatus.UNHEALTHY)


def emit_state_metric(
    metrics: MetricsPort | None,
    *,
    provider: str,
    state: CircuitBreakerState,
    metric_name: str,
) -> None:
    """Emit current state as a gauge metric when metrics are enabled."""
    if metrics is None:
        return

    metrics.set_gauge(
        metric_name,
        CIRCUIT_BREAKER_STATE_VALUES[state],
        {"adapter": provider},
    )


def emit_counter_metric(
    metrics: MetricsPort | None,
    *,
    provider: str,
    metric_name: str,
) -> None:
    """Increment a circuit-breaker counter metric when metrics are enabled."""
    if metrics is None:
        return

    metrics.increment_counter(
        metric_name,
        1,
        {"adapter": provider},
    )


def require_attempt(
    decision: CircuitBreakerAttemptDecision, provider: str, metrics: MetricsPort | None
) -> CircuitBreakerAttemptDecision:
    """Return an allowed decision or record and raise the canonical rejection."""
    if decision.allow_request:
        return decision
    emit_counter_metric(
        metrics, provider=provider, metric_name=METRIC_CIRCUIT_BREAKER_OPEN_TOTAL
    )
    raise CircuitBreakerOpenError(
        provider, decision.retry_after, state=decision.next_state
    )


def record_success(
    *,
    state: CircuitBreakerState,
    metrics: MetricsPort | None,
    provider: str,
    state_metric_name: str = METRIC_CIRCUIT_BREAKER_STATE,
) -> CircuitBreakerState:
    """Record a successful protected call and return the next state."""
    emit_counter_metric(
        metrics,
        provider=provider,
        metric_name=METRIC_CIRCUIT_BREAKER_SUCCESS,
    )
    transition = on_success_transition(
        CircuitBreakerSnapshot(
            state=state,
            failure_count=0,
            recovery_timeout=0.0,
        )
    )
    if transition.event == CircuitBreakerTransitionEvent.CLOSED:
        emit_state_metric(
            metrics,
            provider=provider,
            state=transition.next_state,
            metric_name=state_metric_name,
        )
    return transition.next_state


def record_failure(
    *,
    state: CircuitBreakerState,
    failure_count: int,
    failure_threshold: int,
    metrics: MetricsPort | None,
    provider: str,
    state_metric_name: str = METRIC_CIRCUIT_BREAKER_STATE,
    trip_metric_name: str = METRIC_CIRCUIT_BREAKER_TRIPS,
) -> tuple[CircuitBreakerState, int, int]:
    """Record a failed protected call and return next state, count, and trips."""
    emit_counter_metric(
        metrics,
        provider=provider,
        metric_name=METRIC_CIRCUIT_BREAKER_FAILURE,
    )
    transition = on_failure_transition(
        CircuitBreakerSnapshot(
            state=state,
            failure_count=failure_count,
            recovery_timeout=0.0,
        ),
        failure_threshold=failure_threshold,
    )
    if transition.event == CircuitBreakerTransitionEvent.OPENED:
        emit_state_metric(
            metrics,
            provider=provider,
            state=transition.next_state,
            metric_name=state_metric_name,
        )
        emit_counter_metric(
            metrics,
            provider=provider,
            metric_name=trip_metric_name,
        )
    return transition.next_state, transition.failure_count, transition.trips_delta


def is_circuit_breaker_error(exc: Exception) -> bool:
    """Return whether an exception should contribute to breaker decisions."""
    if isinstance(
        exc,
        httpx.ConnectError | httpx.ConnectTimeout | httpx.ReadTimeout | httpx.ReadError,
    ):
        return True

    if isinstance(exc, httpx.HTTPStatusError):
        return _counts_http_status(exc.response.status_code)

    return False
