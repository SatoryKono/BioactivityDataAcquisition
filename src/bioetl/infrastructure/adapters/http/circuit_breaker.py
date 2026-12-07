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
    "preview_attempt",
]

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ParamSpec, TypeVar

from bioetl.domain.exceptions import CircuitBreakerOpenError
from bioetl.domain.types import CircuitBreakerState
from bioetl.infrastructure.adapters.circuit_breaker_contract import (
    CircuitBreakerAttemptDecision,
    CircuitBreakerSnapshot,
    evaluate_attempt,
)
from bioetl.infrastructure.adapters.decorators._circuit_breaker_snapshot import (
    snapshot_from_port,
)
from bioetl.infrastructure.adapters.http._circuit_breaker_support import (
    CALL_OPERATION_ERRORS,
    METRIC_CIRCUIT_BREAKER_OPEN_TOTAL,
    METRIC_CIRCUIT_BREAKER_STATE,
    METRIC_CIRCUIT_BREAKER_TRIPS,
    CircuitBreakerAttempt,
    emit_counter_metric,
    emit_state_metric,
    is_circuit_breaker_error,
    record_failure,
    record_success,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from bioetl.domain.ports import CircuitBreakerPort, MetricsPort

P = ParamSpec("P")
T = TypeVar("T")


def _now() -> float:
    return time.monotonic()


def preview_attempt(guard: CircuitBreakerPort) -> CircuitBreakerAttemptDecision:
    """Check admission at the current time without reserving the recovery slot."""
    return evaluate_attempt(snapshot_from_port(guard), now=_now())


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
        self._emit_state()

    def _emit_state(self) -> None:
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

    async def _reserve(self) -> CircuitBreakerAttempt:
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
                self._emit_state()
            recovery = self._state is CircuitBreakerState.HALF_OPEN
            if recovery:
                self._generation += 1
                self._recovery_in_progress = True
            return CircuitBreakerAttempt(self._generation, recovery)

    async def _finish(self, attempt: CircuitBreakerAttempt) -> None:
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
                )
            if attempt.recovery:
                self._recovery_in_progress = False

    @asynccontextmanager
    async def protect(self) -> AsyncIterator[CircuitBreakerAttempt]:
        """Hold admission across the whole operation, including streamed reads."""
        attempt = await self._reserve()
        try:
            try:
                yield attempt
            except CALL_OPERATION_ERRORS as exc:
                if attempt.counts_error(exc):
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
            attempt.record_result(result)
            return result

    def reset(self) -> None:
        """Manually reset circuit breaker to CLOSED state."""
        self._state = CircuitBreakerState.CLOSED
        self._failure_count = 0
        self._last_failure_time = None
        self._generation += 1
        self._recovery_in_progress = False
        self._emit_state()

    def force_open(self) -> None:
        """Manually force circuit breaker to OPEN state."""
        self._state = CircuitBreakerState.OPEN
        self._generation += 1
        self._recovery_in_progress = False
        self._last_failure_time = _now()
        self._trips_total += 1
        self._emit_state()
        emit_counter_metric(
            self.metrics,
            provider=self.provider,
            metric_name=METRIC_CIRCUIT_BREAKER_TRIPS,
        )
