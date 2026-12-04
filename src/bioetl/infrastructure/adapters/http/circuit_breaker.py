"""Circuit breaker for HTTP adapter fault tolerance."""

from __future__ import annotations

__all__ = [
    "METRIC_CIRCUIT_BREAKER_OPEN_TOTAL",
    "METRIC_CIRCUIT_BREAKER_STATE",
    "METRIC_CIRCUIT_BREAKER_TRIPS",
    "CircuitBreakerGuard",
    "P",
    "T",
    "is_circuit_breaker_error",
]

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ParamSpec, TypeVar

import httpx

from bioetl.domain.exceptions import CircuitBreakerOpenError
from bioetl.domain.types import CircuitBreakerState, HealthStatus
from bioetl.infrastructure.adapters.circuit_breaker_contract import (
    CircuitBreakerSnapshot,
    evaluate_attempt,
)
from bioetl.infrastructure.adapters.http._circuit_breaker_support import (
    CALL_OPERATION_ERRORS,
    RETRYABLE_HTTP_STATUS_CODES,
    emit_counter_metric,
    emit_state_metric,
    is_circuit_breaker_error,
    record_failure,
    record_success,
)
from bioetl.infrastructure.adapters.http.request_timing import (
    HealthProbeDeadlineExceeded,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from bioetl.domain.ports import MetricsPort

P = ParamSpec("P")
T = TypeVar("T")

METRIC_CIRCUIT_BREAKER_STATE = "bioetl_circuit_breaker_state"
METRIC_CIRCUIT_BREAKER_OPEN_TOTAL = "bioetl_circuit_breaker_open_total"
METRIC_CIRCUIT_BREAKER_TRIPS = "bioetl_circuit_breaker_trips_total"


def _now() -> float:
    return time.monotonic()


@dataclass(slots=True)
class _Attempt:
    generation: int
    recovery: bool
    failed: bool = False


@dataclass
class CircuitBreakerGuard:
    """Stateful fail-fast guard for asynchronous HTTP client calls."""

    provider: str
    failure_threshold: int = 5
    recovery_timeout: int = 300  # 5 minutes
    metrics: MetricsPort | None = None

    _state: CircuitBreakerState = field(init=False, default=CircuitBreakerState.CLOSED)
    _failure_count: int = field(init=False, default=0)
    _last_failure_time: float | None = field(init=False, default=None)
    _generation: int = field(init=False, default=0)
    _recovery_in_progress: bool = field(init=False, default=False)
    _trips_total: int = field(init=False, default=0)
    _lock: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        """Emit initial state metric after initialization."""
        emit_state_metric(
            self.metrics,
            provider=self.provider,
            state=self._state,
            metric_name=METRIC_CIRCUIT_BREAKER_STATE,
        )

    def get_state(self) -> CircuitBreakerState:
        """Return current circuit breaker state."""
        return self._state

    def get_failure_count(self) -> int:
        """Return current consecutive failure count."""
        return self._failure_count

    def get_recovery_timeout(self) -> float:
        """Seconds to wait in OPEN before a HALF_OPEN probe is allowed."""
        return float(self.recovery_timeout)

    def get_last_failure_time(self) -> float | None:
        """Monotonic timestamp of the last recorded failure, if any."""
        return self._last_failure_time

    def snapshot(self) -> CircuitBreakerSnapshot:
        """Return a public typed snapshot of circuit-breaker state."""

        return CircuitBreakerSnapshot(
            state=self.get_state(),
            failure_count=self.get_failure_count(),
            recovery_timeout=self.get_recovery_timeout(),
            last_failure_time=self.get_last_failure_time(),
            recovery_in_progress=self._recovery_in_progress,
        )

    def get_trips_total(self) -> int:
        """Return cumulative OPEN transitions since initialization."""
        return self._trips_total

    async def _reserve(self) -> _Attempt:
        """Admit concurrent CLOSED calls or reserve the sole recovery slot."""
        async with self._lock:
            decision = evaluate_attempt(self.snapshot(), now=_now())
            if not decision.allow_request:
                emit_counter_metric(
                    self.metrics,
                    provider=self.provider,
                    metric_name=METRIC_CIRCUIT_BREAKER_OPEN_TOTAL,
                )
                raise CircuitBreakerOpenError(
                    self.provider, decision.retry_after, state=self._state
                )
            if self._state != decision.next_state:
                self._state = decision.next_state
                emit_state_metric(
                    self.metrics,
                    provider=self.provider,
                    state=self._state,
                    metric_name=METRIC_CIRCUIT_BREAKER_STATE,
                )
            recovery = self._state is CircuitBreakerState.HALF_OPEN
            if recovery:
                self._generation += 1
                self._recovery_in_progress = True
            return _Attempt(self._generation, recovery)

    async def _finish(self, attempt: _Attempt) -> None:
        """Apply a known outcome only while the original admission is current."""
        async with self._lock:
            if attempt.generation != self._generation:
                return
            if attempt.failed:
                self._last_failure_time = _now()
                self._state, self._failure_count, trips = record_failure(
                    state=self._state,
                    failure_count=self._failure_count,
                    failure_threshold=self.failure_threshold,
                    metrics=self.metrics,
                    provider=self.provider,
                    state_metric_name=METRIC_CIRCUIT_BREAKER_STATE,
                    trip_metric_name=METRIC_CIRCUIT_BREAKER_TRIPS,
                )
                self._trips_total += trips
                if trips:
                    self._generation += 1
            else:
                self._failure_count = 0
                self._state = record_success(
                    state=self._state,
                    metrics=self.metrics,
                    provider=self.provider,
                    state_metric_name=METRIC_CIRCUIT_BREAKER_STATE,
                )
            if attempt.recovery:
                self._recovery_in_progress = False

    @asynccontextmanager
    async def protect(self) -> AsyncIterator[_Attempt]:
        """Hold admission across the whole operation, including streamed reads."""
        attempt = await self._reserve()
        try:
            try:
                yield attempt
            except HealthProbeDeadlineExceeded as exc:
                if attempt.recovery or (
                    exc.response is not None
                    and exc.response.status_code in RETRYABLE_HTTP_STATUS_CODES
                ):
                    attempt.failed = True
                    await self._finish(attempt)
                raise
            except CircuitBreakerOpenError:
                raise
            except CALL_OPERATION_ERRORS:
                attempt.failed = True
                await self._finish(attempt)
                raise
            else:
                await self._finish(attempt)
        finally:
            # Cancellation may interrupt _finish while it is waiting for the lock.
            # An abandoned probe leaves HALF_OPEN available for another caller.
            if attempt.recovery and self._recovery_in_progress:
                async with self._lock:
                    if attempt.generation == self._generation:
                        self._recovery_in_progress = False

    async def call(
        self,
        func: Callable[P, Awaitable[T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Execute a protected operation and return its original result."""
        async with self.protect() as attempt:
            result = await func(*args, **kwargs)
            attempt.failed = (
                isinstance(result, httpx.Response)
                and result.status_code in RETRYABLE_HTTP_STATUS_CODES
            ) or (attempt.recovery and result is HealthStatus.UNHEALTHY)
            return result

    def reset(self) -> None:
        """Manually reset circuit breaker to CLOSED state."""
        self._state = CircuitBreakerState.CLOSED
        self._failure_count = 0
        self._last_failure_time = None
        self._generation += 1
        self._recovery_in_progress = False
        emit_state_metric(
            self.metrics,
            provider=self.provider,
            state=self._state,
            metric_name=METRIC_CIRCUIT_BREAKER_STATE,
        )

    def force_open(self) -> None:
        """Manually force circuit breaker to OPEN state."""
        self._state = CircuitBreakerState.OPEN
        self._generation += 1
        self._recovery_in_progress = False
        self._last_failure_time = _now()
        self._trips_total += 1
        emit_state_metric(
            self.metrics,
            provider=self.provider,
            state=self._state,
            metric_name=METRIC_CIRCUIT_BREAKER_STATE,
        )
        emit_counter_metric(
            self.metrics,
            provider=self.provider,
            metric_name=METRIC_CIRCUIT_BREAKER_TRIPS,
        )
