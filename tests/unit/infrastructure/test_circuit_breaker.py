# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for CircuitBreakerGuard."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from bioetl.domain.exceptions import CircuitBreakerOpenError
from bioetl.domain.ports import MetricsPort
from bioetl.domain.types import CircuitBreakerState
from bioetl.infrastructure.adapters.http.circuit_breaker import (
    METRIC_CIRCUIT_BREAKER_OPEN_TOTAL,
    METRIC_CIRCUIT_BREAKER_STATE,
    METRIC_CIRCUIT_BREAKER_TRIPS,
    CircuitBreakerGuard,
)
from bioetl.infrastructure.observability.circuit_breaker_mapping import (
    CIRCUIT_BREAKER_STATE_VALUES,
)


class TestCircuitBreaker:
    """Tests for CircuitBreakerGuard fault tolerance."""

    @pytest.mark.unit
    def test_initial_state_closed(self) -> None:
        """Circuit breaker should start in CLOSED state."""
        cb = CircuitBreakerGuard(provider="test")
        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    async def test_success_keeps_closed(self) -> None:
        """Successful calls should keep circuit CLOSED."""
        cb = CircuitBreakerGuard(provider="test", failure_threshold=3)

        async def success() -> str:
            await asyncio.sleep(0)
            return "ok"

        result = await cb.call(success)
        assert result == "ok"
        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    async def test_failures_open_circuit(self) -> None:
        """Consecutive failures should open circuit."""
        cb = CircuitBreakerGuard(provider="test", failure_threshold=3)

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Fail 3 times to trigger opening
        for _ in range(3):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN
        assert cb.get_trips_total() == 1

    @pytest.mark.unit
    async def test_circuit_breaker__circuit_blocks_calls__99eae709(self) -> None:
        """Open circuit should block subsequent calls."""
        cb = CircuitBreakerGuard(
            provider="test", failure_threshold=2, recovery_timeout=10
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Open the circuit
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN

        # Next call should be blocked
        async def would_succeed() -> str:
            await asyncio.sleep(0)
            return "ok"

        with pytest.raises(CircuitBreakerOpenError) as exc_info:
            await cb.call(would_succeed)

        assert exc_info.value.provider == "test"
        assert exc_info.value.retry_after > 0

    @pytest.mark.unit
    async def test_circuit_breaker__open_after_timeout__a65a3037(self) -> None:
        """Circuit should transition to HALF_OPEN after recovery timeout."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=2,
            recovery_timeout=0,  # Immediate recovery for testing
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Open the circuit
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN

        # Next call should be allowed (probe request)
        async def success() -> str:
            await asyncio.sleep(0)
            return "ok"

        result = await cb.call(success)
        assert result == "ok"
        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    async def test_circuit_breaker__open_failure_reopens__8977ffde(self) -> None:
        """Failed probe request in HALF_OPEN should reopen circuit."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=2,
            recovery_timeout=0,  # Immediate recovery for testing
        )

        call_count = 0

        async def fail_always() -> None:
            nonlocal call_count
            await asyncio.sleep(0)
            call_count += 1
            raise RuntimeError("error")

        # Open the circuit
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail_always)

        assert cb.get_state() == CircuitBreakerState.OPEN
        initial_trips = cb.get_trips_total()

        # Probe request should fail and reopen
        with pytest.raises(RuntimeError):
            await cb.call(fail_always)

        assert cb.get_state() == CircuitBreakerState.OPEN
        assert cb.get_trips_total() == initial_trips + 1

    @pytest.mark.unit
    async def test_circuit_breaker__resets_failure_count__c81f5008(self) -> None:
        """Successful call should reset consecutive failure count."""
        cb = CircuitBreakerGuard(provider="test", failure_threshold=3)

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        async def success() -> str:
            await asyncio.sleep(0)
            return "ok"

        # Fail twice (below threshold)
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.CLOSED

        # Success should reset count
        await cb.call(success)

        # Another 2 failures should not open (count was reset)
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    def test_circuit_breaker__manual_reset__d53433d0(self) -> None:
        """Manual reset should restore CLOSED state."""
        cb = CircuitBreakerGuard(provider="test")
        cb.force_open()
        assert cb.get_state() == CircuitBreakerState.OPEN

        cb.reset()
        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    def test_circuit_breaker__force_open__28b036d3(self) -> None:
        """force_open should open circuit and increment trips."""
        cb = CircuitBreakerGuard(provider="test")
        assert cb.get_trips_total() == 0

        cb.force_open()
        assert cb.get_state() == CircuitBreakerState.OPEN
        assert cb.get_trips_total() == 1


class TestCircuitBreakerMetrics:
    """Tests for CircuitBreakerGuard metrics emission."""

    @pytest.fixture
    def mock_metrics(self) -> MagicMock:
        """Create a mock MetricsPort."""
        return MagicMock(spec=MetricsPort)

    @pytest.mark.unit
    def test_initial_state_emits_closed_metric(self, mock_metrics: MagicMock) -> None:
        """Circuit breaker should emit CLOSED state metric on initialization."""
        CircuitBreakerGuard(provider="test", metrics=mock_metrics)

        mock_metrics.set_gauge.assert_called_once_with(
            METRIC_CIRCUIT_BREAKER_STATE,
            0.0,
            {"adapter": "test"},
        )

    @pytest.mark.unit
    async def test_closed_to_open_emits_state_and_trip_metrics(
        self, mock_metrics: MagicMock
    ) -> None:
        """CLOSED -> OPEN transition should emit state and trip metrics."""
        cb = CircuitBreakerGuard(
            provider="test", failure_threshold=3, metrics=mock_metrics
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Trigger 3 failures to open the circuit
        for _ in range(3):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN

        # Check state gauge was set to OPEN (2.0)
        mock_metrics.set_gauge.assert_called_with(
            METRIC_CIRCUIT_BREAKER_STATE,
            2.0,
            {"adapter": "test"},
        )

        # Check trip counter was incremented (among other counter calls)
        trip_calls = [
            c
            for c in mock_metrics.increment_counter.call_args_list
            if c[0][0] == METRIC_CIRCUIT_BREAKER_TRIPS
        ]
        assert len(trip_calls) == 1

    @pytest.mark.unit
    async def test_open_to_half_open_emits_metric(
        self, mock_metrics: MagicMock
    ) -> None:
        """OPEN -> HALF_OPEN transition should emit state metric."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=2,
            recovery_timeout=0,
            metrics=mock_metrics,
        )

        async def fail() -> None:
            raise RuntimeError("error")

        # Open the circuit
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN
        mock_metrics.reset_mock()

        # Probe request that triggers HALF_OPEN transition
        async def success() -> str:
            await asyncio.sleep(0)
            return "ok"

        await cb.call(success)

        # Should have called set_gauge twice: once for HALF_OPEN, once for CLOSED
        calls = mock_metrics.set_gauge.call_args_list
        assert len(calls) >= 2

        # First call should be HALF_OPEN (1.0)
        assert calls[0][0] == (
            METRIC_CIRCUIT_BREAKER_STATE,
            1.0,
            {"adapter": "test"},
        )

        # Second call should be CLOSED (0.0)
        assert calls[1][0] == (
            METRIC_CIRCUIT_BREAKER_STATE,
            0.0,
            {"adapter": "test"},
        )

    @pytest.mark.unit
    async def test_open_circuit_rejected_call_emits_open_metric(
        self, mock_metrics: MagicMock
    ) -> None:
        """Rejected calls while OPEN should emit an open-circuit counter."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=1,
            recovery_timeout=300,
            metrics=mock_metrics,
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        with pytest.raises(RuntimeError):
            await cb.call(fail)
        assert cb.get_state() == CircuitBreakerState.OPEN
        mock_metrics.reset_mock()

        async def would_succeed() -> str:
            await asyncio.sleep(0)
            return "ok"

        with pytest.raises(CircuitBreakerOpenError):
            await cb.call(would_succeed)

        mock_metrics.increment_counter.assert_called_once_with(
            METRIC_CIRCUIT_BREAKER_OPEN_TOTAL,
            1,
            {"adapter": "test"},
        )

    @pytest.mark.unit
    async def test_state_metric_uses_canonical_mapping(
        self, mock_metrics: MagicMock
    ) -> None:
        """Gauge emissions should follow canonical state-to-number mapping."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=1,
            recovery_timeout=0,
            metrics=mock_metrics,
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Initial emission in __post_init__
        assert mock_metrics.set_gauge.call_args_list[0][0] == (
            METRIC_CIRCUIT_BREAKER_STATE,
            CIRCUIT_BREAKER_STATE_VALUES[CircuitBreakerState.CLOSED],
            {"adapter": "test"},
        )

        with pytest.raises(RuntimeError):
            await cb.call(fail)

        # OPEN emission after threshold breach
        assert mock_metrics.set_gauge.call_args_list[1][0] == (
            METRIC_CIRCUIT_BREAKER_STATE,
            CIRCUIT_BREAKER_STATE_VALUES[CircuitBreakerState.OPEN],
            {"adapter": "test"},
        )

    @pytest.mark.unit
    async def test_half_open_failure_emits_metrics(
        self, mock_metrics: MagicMock
    ) -> None:
        """Failed probe in HALF_OPEN should emit state and trip metrics."""
        cb = CircuitBreakerGuard(
            provider="test",
            failure_threshold=2,
            recovery_timeout=0,
            metrics=mock_metrics,
        )

        async def fail() -> None:
            raise RuntimeError("error")

        # Open the circuit
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN
        mock_metrics.reset_mock()

        # Failed probe request
        with pytest.raises(RuntimeError):
            await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.OPEN

        # Should have emitted HALF_OPEN then OPEN state
        gauge_calls = mock_metrics.set_gauge.call_args_list
        assert len(gauge_calls) >= 2

        # First should be HALF_OPEN
        assert gauge_calls[0][0][1] == pytest.approx(1.0)  # HALF_OPEN

        # Second should be OPEN
        assert gauge_calls[1][0][1] == pytest.approx(2.0)  # OPEN

        # Should have incremented trip counter (among failure counters)
        trip_calls = [
            c
            for c in mock_metrics.increment_counter.call_args_list
            if c[0][0] == METRIC_CIRCUIT_BREAKER_TRIPS
        ]
        assert len(trip_calls) == 1

    @pytest.mark.unit
    def test_force_open_emits_metrics(self, mock_metrics: MagicMock) -> None:
        """force_open should emit state and trip metrics."""
        cb = CircuitBreakerGuard(provider="test", metrics=mock_metrics)
        mock_metrics.reset_mock()

        cb.force_open()

        mock_metrics.set_gauge.assert_called_with(
            METRIC_CIRCUIT_BREAKER_STATE,
            2.0,
            {"adapter": "test"},
        )
        mock_metrics.increment_counter.assert_called_once_with(
            METRIC_CIRCUIT_BREAKER_TRIPS,
            1,
            {"adapter": "test"},
        )

    @pytest.mark.unit
    def test_reset_emits_closed_metric(self, mock_metrics: MagicMock) -> None:
        """reset should emit CLOSED state metric."""
        cb = CircuitBreakerGuard(provider="test", metrics=mock_metrics)
        cb.force_open()
        mock_metrics.reset_mock()

        cb.reset()

        mock_metrics.set_gauge.assert_called_with(
            METRIC_CIRCUIT_BREAKER_STATE,
            0.0,
            {"adapter": "test"},
        )

    @pytest.mark.unit
    def test_no_metrics_when_none_provided(self) -> None:
        """Circuit breaker should work without metrics (None)."""
        cb = CircuitBreakerGuard(provider="test", metrics=None)

        # Should not raise any errors
        cb.force_open()
        cb.reset()
        assert cb.get_state() == CircuitBreakerState.CLOSED

    @pytest.mark.unit
    async def test_failures_below_threshold_no_trip_metric(
        self, mock_metrics: MagicMock
    ) -> None:
        """Failures below threshold should not emit trip metrics."""
        cb = CircuitBreakerGuard(
            provider="test", failure_threshold=3, metrics=mock_metrics
        )

        async def fail() -> None:
            await asyncio.sleep(0)
            raise RuntimeError("error")

        # Fail 2 times (below threshold of 3)
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(fail)

        assert cb.get_state() == CircuitBreakerState.CLOSED
        # Should emit failure counters but NOT trip counters
        trip_calls = [
            c
            for c in mock_metrics.increment_counter.call_args_list
            if c[0][0] == METRIC_CIRCUIT_BREAKER_TRIPS
        ]
        assert len(trip_calls) == 0


class TestCircuitBreakerErrorNarrowing:
    """Tests for RF-001: narrowed CALL_OPERATION_ERRORS tuple."""

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "exc_cls",
        [ValueError, TypeError, LookupError, ArithmeticError, AssertionError],
        ids=[
            "ValueError",
            "TypeError",
            "LookupError",
            "ArithmeticError",
            "AssertionError",
        ],
    )
    async def test_excluded_errors_do_not_trip_breaker(
        self, exc_cls: type[Exception]
    ) -> None:
        """Programming errors must propagate without tripping the circuit breaker."""
        cb = CircuitBreakerGuard(provider="test", failure_threshold=1)

        async def raise_exc() -> None:
            await asyncio.sleep(0)
            raise exc_cls("bug")

        with pytest.raises(exc_cls):
            await cb.call(raise_exc)

        assert cb.get_state() == CircuitBreakerState.CLOSED
        assert cb.get_failure_count() == 0

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "exc_cls",
        [RuntimeError, OSError],
        ids=["RuntimeError", "OSError"],
    )
    async def test_transient_errors_do_trip_breaker(
        self, exc_cls: type[Exception]
    ) -> None:
        """Transient infrastructure errors must trip the circuit breaker."""
        cb = CircuitBreakerGuard(provider="test", failure_threshold=1)

        async def raise_exc() -> None:
            await asyncio.sleep(0)
            raise exc_cls("transient")

        with pytest.raises(exc_cls):
            await cb.call(raise_exc)

        assert cb.get_state() == CircuitBreakerState.OPEN
        assert cb.get_failure_count() == 1


@pytest.mark.unit
@pytest.mark.parametrize("outcome", ["success", "503", "timeout"])
async def test_only_recovery_owner_dispatched_and_accounted(monkeypatch, outcome):
    now = 100.0
    monkeypatch.setattr(
        "bioetl.infrastructure.adapters.http.circuit_breaker._now", lambda: now
    )
    metrics = MagicMock(spec=MetricsPort)
    guard = CircuitBreakerGuard("chembl", recovery_timeout=10, metrics=metrics)
    entered, release = asyncio.Event(), asyncio.Event()
    starts = []

    async def send():
        starts.append(now)
        entered.set()
        await release.wait()
        if outcome == "timeout":
            raise httpx.ReadTimeout("upstream")
        return httpx.Response(503 if outcome == "503" else 200)

    guard.force_open()
    with pytest.raises(CircuitBreakerOpenError) as early:
        await guard.call(send)
    assert early.value.retry_after == 10
    assert starts == []
    now += 10
    owner = asyncio.create_task(guard.call(send))
    try:
        async with asyncio.timeout(2):
            await entered.wait()
            with pytest.raises(CircuitBreakerOpenError) as busy:
                await guard.call(send)
            assert busy.value.retry_after is None
            assert busy.value.state is CircuitBreakerState.HALF_OPEN
            assert busy.value.recovery_in_progress
            assert "in progress" in str(busy.value)
            assert starts == [110]
            now += 4
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), 2)
    if outcome == "timeout":
        with pytest.raises(httpx.ReadTimeout):
            await owner
    else:
        assert (await owner).status_code == (503 if outcome == "503" else 200)
    if outcome == "success":
        assert guard.get_state() is CircuitBreakerState.CLOSED
        assert guard.get_failure_count() == 0
        assert guard.get_trips_total() == 1
    else:
        assert guard.get_state() is CircuitBreakerState.OPEN
        assert guard.get_failure_count() == 1
        assert guard.get_last_failure_time() == 114
        assert guard.get_trips_total() == 2
        with pytest.raises(CircuitBreakerOpenError) as cooldown:
            await guard.call(send)
        assert cooldown.value.retry_after == 10
    assert [c.args[1] for c in metrics.set_gauge.call_args_list] == [
        0.0,
        2.0,
        1.0,
        0.0 if outcome == "success" else 2.0,
    ]


@pytest.mark.unit
@pytest.mark.parametrize("completion", ["success", "failure", "cancel"])
@pytest.mark.parametrize("invalidate", ["trip", "reset", "force_open"])
async def test_stale_call_cannot_resolve_newer_probe(completion, invalidate):
    guard = CircuitBreakerGuard("chembl", failure_threshold=1, recovery_timeout=0)
    entered, release = asyncio.Event(), asyncio.Event()
    started_new, finish_new = asyncio.Event(), asyncio.Event()

    async def fail():
        raise RuntimeError("upstream failure")

    async def old_call():
        entered.set()
        await release.wait()
        if completion == "failure":
            await fail()
        return "old response"

    async def new_call():
        started_new.set()
        await finish_new.wait()
        return "new response"

    if invalidate != "trip":
        guard.force_open()
    old = asyncio.create_task(guard.call(old_call))
    await entered.wait()
    if invalidate == "trip":
        with pytest.raises(RuntimeError):
            await guard.call(fail)
    elif invalidate == "reset":
        guard.reset()
        with pytest.raises(RuntimeError):
            await guard.call(fail)
    else:
        guard.force_open()
    current = asyncio.create_task(guard.call(new_call))
    await started_new.wait()
    snapshot = guard.snapshot()
    trips = guard.get_trips_total()
    if completion == "cancel":
        old.cancel()
        with pytest.raises(asyncio.CancelledError):
            await old
    else:
        release.set()
        if completion == "failure":
            with pytest.raises(RuntimeError):
                await old
        else:
            assert await old == "old response"
    assert guard.snapshot() == snapshot
    assert guard.get_trips_total() == trips
    with pytest.raises(CircuitBreakerOpenError):
        await guard.call(fail)
    finish_new.set()
    assert await current == "new response"
    assert guard.get_state() is CircuitBreakerState.CLOSED


@pytest.mark.unit
@pytest.mark.parametrize("abandon", ["cancel", "value_error", "cancel_commit"])
async def test_abandoned_owner_leaves_one_recovery_slot(abandon):
    guard = CircuitBreakerGuard("chembl", recovery_timeout=0)
    guard.force_open()
    entered, release = asyncio.Event(), asyncio.Event()
    ready_to_commit = asyncio.Event()

    async def probe():
        entered.set()
        await release.wait()
        if abandon == "value_error":
            raise ValueError("bad input")
        ready_to_commit.set()

    owner = asyncio.create_task(guard.call(probe))
    await entered.wait()
    if abandon == "cancel_commit":
        async with guard._lock:
            release.set()
            await ready_to_commit.wait()
            owner.cancel()
    elif abandon == "cancel":
        owner.cancel()
    else:
        release.set()
    with pytest.raises(
        ValueError if abandon == "value_error" else asyncio.CancelledError
    ):
        await owner
    assert guard.get_failure_count() == 0
    assert guard.get_trips_total() == 1
    assert guard.get_state() is CircuitBreakerState.HALF_OPEN
    await_first, finish_first = asyncio.Event(), asyncio.Event()

    async def retry():
        await_first.set()
        await finish_first.wait()

    retry_owner = asyncio.create_task(guard.call(retry))
    try:
        async with asyncio.timeout(2):
            await await_first.wait()
            with pytest.raises(CircuitBreakerOpenError):
                await guard.call(retry)
    finally:
        finish_first.set()
        await asyncio.wait_for(retry_owner, 2)
    assert guard.get_state() is CircuitBreakerState.CLOSED
