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
"""Unit tests for HTTP client retry mixin refactoring."""

import asyncio
from datetime import datetime, UTC
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from bioetl.domain.exceptions import (
    CircuitBreakerOpenError,
    CriticalError,
    ServiceUnavailableError,
)
from bioetl.domain.exceptions.network.service import ProviderRequestFailure
from bioetl.domain.resilience import RetryConfig
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.http.client import UnifiedHTTPClient
from bioetl.infrastructure.adapters.http.circuit_breaker import CircuitBreakerGuard
import bioetl.infrastructure.adapters.http.client_retry_policy as retry_policy_module
import bioetl.infrastructure.adapters.http.client_retry_mixin as retry_mixin_module

from bioetl.infrastructure.adapters.http.client_retry_mixin import HTTPClientRetryMixin
from bioetl.infrastructure.adapters.http._client_retry_models import (
    _RetryRequestState,
    _RequestAttemptOutcome,
)


pytestmark = pytest.mark.unit


class TestHTTPClientRetryRefactoring:
    """Test suite for refactored HTTP client retry logic."""

    def setup_method(self):
        """Set up test fixtures."""
        self.mixin = HTTPClientRetryMixin()
        self.mixin.retry_config = MagicMock()
        self.mixin.provider = "test_provider"
        self.mixin.run_id = "test_run_id"
        self.mixin.logger = MagicMock()
        self.mixin.rate_limiter = MagicMock()
        self.mixin.circuit_breaker = MagicMock()

        # Mock retry config methods
        self.mixin.retry_config.max_attempts = 3

    def test_should_continue_retry_on_success_response(self):
        """Test that successful response stops retry loop."""
        retry_state = _RetryRequestState()
        response = MagicMock(spec=httpx.Response)
        response.extensions = {}
        response.status_code = 200

        result = self.mixin._should_continue_retry(response, retry_state)

        assert result is False  # Should not continue on success
        assert retry_state.status_code == 200

    def test_should_continue_retry_on_retryable_outcome(self):
        """Test that retryable outcome continues retry loop."""
        retry_state = _RetryRequestState()

        # Create a retryable outcome
        outcome = _RequestAttemptOutcome(
            should_retry=True, status_code=503, retries_increment=1, last_error=None
        )

        result = self.mixin._should_continue_retry(outcome, retry_state)

        assert result is True  # Should continue retry

    def test_should_continue_retry_on_non_retryable_outcome(self):
        """Test that non-retryable outcome stops retry loop."""
        retry_state = _RetryRequestState()

        self.mixin.provider = "chembl"
        # Create a non-retryable outcome
        outcome = _RequestAttemptOutcome(
            should_retry=False, status_code=404, retries_increment=0, last_error=None
        )

        result = self.mixin._should_continue_retry(outcome, retry_state)

        assert result is False  # Should not continue retry
        self.mixin.circuit_breaker.require_attempt.assert_not_called()

    def test_should_continue_retry_edge_cases(self):
        """Test edge cases in retry continuation logic."""
        retry_state = _RetryRequestState()

        # Test with None result - should raise AttributeError when trying to access status_code
        with pytest.raises(AttributeError):
            self.mixin._should_continue_retry(None, retry_state)

    @pytest.mark.asyncio
    async def test_request_with_retry_integration(self):
        """Integration test for the full retry loop with proper mocking."""
        # This test focuses on the refactored _should_continue_retry method
        # and verifies it works correctly in the context of the full retry loop

        self.mixin._get_client = MagicMock()
        self.mixin._tracer = MagicMock()
        self.mixin._metrics = MagicMock()
        self.mixin.retry_config.max_attempts = 3

        # Mock client
        mock_client = MagicMock()
        self.mixin._get_client.return_value = mock_client

        # Create a successful response
        response = MagicMock(spec=httpx.Response)
        response.extensions = {}
        response.status_code = 200

        # Mock _attempt_request to return successful response on first try
        self.mixin._attempt_request = AsyncMock(return_value=response)

        # Mock the tracer's start_as_current_span method
        mock_span = MagicMock()
        self.mixin._tracer.start_as_current_span.return_value.__aenter__.return_value = mock_span

        result = await self.mixin._request_with_retry("GET", "https://test.com")

        assert result == response
        assert result.status_code == 200
        # Verify that _should_continue_retry was called and worked correctly
        assert self.mixin._attempt_request.call_count == 1  # Only one attempt needed

    @pytest.mark.asyncio
    async def test_request_with_retry_exhausted(self):
        """Test that exhausted retries raise exception."""
        self.mixin._get_client = MagicMock()
        self.mixin._tracer = MagicMock()
        self.mixin._metrics = MagicMock()
        self.mixin.retry_config.max_attempts = 2

        # Mock client
        mock_client = MagicMock()
        self.mixin._get_client.return_value = mock_client

        # Mock _attempt_request to return non-retryable outcome
        outcome = _RequestAttemptOutcome(
            should_retry=False, status_code=429, retries_increment=0, last_error=None
        )
        self.mixin._attempt_request = AsyncMock(return_value=outcome)

        # Mock the tracer's start_as_current_span method
        mock_span = MagicMock()
        self.mixin._tracer.start_as_current_span.return_value.__aenter__.return_value = mock_span

        with pytest.raises(Exception, match="Exhausted"):
            await self.mixin._request_with_retry("GET", "https://test.com")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retry_after", "now", "expected_delay"),
    [
        ("7", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 7.0),
        ("999999", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 60.0),
        ("nan", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 1.0),
        ("inf", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 1.0),
        ("-1", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 1.0),
        ("bad date", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 1.0),
        ("", datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC), 1.0),
        (
            "Wed, 21 Oct 2015 07:27:00 GMT",
            datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC),
            0.0,
        ),
        (
            "Wed, 21 Oct 2099 07:28:00 GMT",
            datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC),
            60.0,
        ),
        (
            "Wed, 21 Oct 2015 07:28:00 GMT",
            datetime(2015, 10, 21, 7, 27, 55, tzinfo=UTC),
            5.0,
        ),
    ],
)
async def test_retry_after_supports_seconds_and_http_date_deterministically(
    monkeypatch: pytest.MonkeyPatch,
    retry_after: str,
    now: datetime,
    expected_delay: float,
) -> None:
    """Retry-After parsing uses a deterministic wall-clock seam."""
    mixin = HTTPClientRetryMixin()
    mixin.retry_config = RetryConfig(
        base_delay=1.0,
        max_delay=60.0,
        jitter_range=(0.0, 0.0),
    )
    sleep = AsyncMock()

    class _FrozenClock:
        def now(self) -> datetime:
            return now

    monkeypatch.setattr(retry_policy_module, "SystemClock", lambda: _FrozenClock())
    monkeypatch.setattr(retry_mixin_module.asyncio, "sleep", sleep)
    request = httpx.Request("GET", "https://api.test.example/paper/search")
    response = httpx.Response(
        429,
        request=request,
        headers={"Retry-After": retry_after},
    )

    delay = await mixin._handle_retry_delay(0, str(request.url), response)

    assert delay == pytest.approx(expected_delay)
    sleep.assert_awaited_once_with(expected_delay)


def _chembl_page_client(
    threshold: int, recovery_timeout: float = 60, *, max_attempts: int = 4
) -> tuple[UnifiedHTTPClient, ChemblAdapter]:
    client = UnifiedHTTPClient(
        provider="chembl",
        rate_limiter=AsyncMock(),
        circuit_breaker=CircuitBreakerGuard(
            provider="chembl",
            failure_threshold=threshold,
            recovery_timeout=recovery_timeout,
        ),
        retry_config=RetryConfig(
            max_attempts=max_attempts, base_delay=0, jitter_range=(0, 0)
        ),
    )
    return client, ChemblAdapter(http_client=client, logger=MagicMock())


@pytest.mark.asyncio
async def test_report_tracks_page_scoped_headers_through_timeout_and_local_rejection():
    client, adapter = _chembl_page_client(threshold=2)
    sent = []

    async def respond(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        sent.append(offset)
        if offset == 0:
            return httpx.Response(
                200, json={"targets": [], "page_meta": {"next": None}}
            )
        if len(sent) == 2:
            return httpx.Response(
                500, headers={"Retry-After": "0"}, content=b"provider detail"
            )
        raise httpx.ReadTimeout("request detail", request=request)

    endpoint = "https://chembl.example.test/target"
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        await adapter._fetch_page(endpoint, {"offset": 0}, "target")
        with pytest.raises(ServiceUnavailableError) as captured:
            await adapter._fetch_page(endpoint, {"offset": 500}, "target")
        failure = captured.value.request_failure
        assert isinstance(failure, ProviderRequestFailure)
        assert (failure.page_offset, failure.last_http_status) == (500, 500)
        assert failure.last_attempt_outcome == "timeout"
        assert (failure.requests_sent, failure.retries_scheduled) == (2, 1)
        assert (failure.terminal_reason, failure.circuit_state) == (
            "circuit_open",
            "OPEN",
        )
        assert failure.provider_retry_after_seconds == 0
        assert 0 < failure.circuit_cooldown_seconds <= 60
        assert isinstance(captured.value.__cause__, CircuitBreakerOpenError)
        assert isinstance(captured.value.__cause__.__cause__, httpx.ReadTimeout)

        with pytest.raises(ServiceUnavailableError) as blocked:
            await adapter._fetch_page(endpoint, {"offset": 500}, "target")
        next_failure = blocked.value.request_failure
        assert next_failure.requests_sent == next_failure.retries_scheduled == 0
        assert client.rate_limiter.acquire.await_count == 3
        assert next_failure.last_http_status is None
        assert next_failure.last_attempt_outcome is None
        assert next_failure.provider_retry_after_seconds is None

        with pytest.raises(CriticalError) as early:
            await anext(adapter.fetch("target", limit=1000))
        assert early.value.request_failure == ProviderRequestFailure(
            terminal_reason="adapter_unhealthy",
            requests_sent=0,
            retries_scheduled=0,
            circuit_state="OPEN",
        )

    assert sent == [0, 500, 500]


@pytest.mark.asyncio
async def test_failure_after_response_headers_reports_status_before_body_timeout():
    client, adapter = _chembl_page_client(threshold=1)

    class FailingBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial"
            raise httpx.ReadTimeout("body timed out")

    async def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"Retry-After": "0"}, stream=FailingBody())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(ServiceUnavailableError) as captured:
            await adapter._fetch_page(
                "https://chembl.example.test/target", {"offset": 0}, "target"
            )

    failure = captured.value.request_failure
    assert (failure.requests_sent, failure.last_http_status) == (1, 503)
    assert failure.last_attempt_outcome == "timeout"
    assert failure.provider_retry_after_seconds == 0
    assert failure.terminal_reason == "circuit_open"


@pytest.mark.asyncio
async def test_local_block_before_retry_keeps_the_previous_physical_send():
    client, adapter = _chembl_page_client(threshold=3)

    async def admit():
        if client.rate_limiter.acquire.await_count == 2:
            client.circuit_breaker.force_open()

    client.rate_limiter.acquire.side_effect = admit
    sent = []

    def respond(request):
        sent.append(request)
        raise httpx.ConnectError("private connection detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(ServiceUnavailableError) as captured:
            await adapter._fetch_page(
                "https://chembl.example.test/target", {"offset": 0}, "target"
            )
    failure = captured.value.request_failure
    assert failure.terminal_reason == "circuit_open"
    assert failure.requests_sent == len(sent) == 1
    assert failure.retries_scheduled == 1
    assert failure.last_http_status is None
    assert failure.last_attempt_outcome == "network_error"


def test_unknown_error_is_redacted_and_later_headers_replace_the_outcome():
    class PrivateTransportError(httpx.TransportError):
        pass

    state = _RetryRequestState()
    error = PrivateTransportError("private details")
    state.record_dispatch()
    state.record_transport_error(error)
    failure = state.failure(error)
    assert failure.last_attempt_outcome == "transport_error"
    assert "private" not in repr(failure).lower()
    state.record_dispatch()
    state.record_headers(httpx.Response(504))
    assert state.last_attempt_outcome == "http_response"


@pytest.mark.asyncio
async def test_competing_recovery_has_no_upstream_status_or_retry_delay():
    client, adapter = _chembl_page_client(threshold=1, recovery_timeout=0)
    guard = client.circuit_breaker
    guard.force_open()
    entered, release = asyncio.Event(), asyncio.Event()

    async def recover():
        entered.set()
        await release.wait()

    owner = asyncio.create_task(guard.call(recover))
    try:
        await entered.wait()
        # This request competes at the guard and must not reach the transport.
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: pytest.fail("unexpected upstream request")
            )
        ) as transport:
            client._client = transport
            with pytest.raises(ServiceUnavailableError) as blocked:
                await adapter._fetch_page(
                    "https://chembl.example.test/target", {"offset": 500}, "target"
                )
        assert blocked.value.request_failure.probe_delay_seconds is None
        assert blocked.value.request_failure == ProviderRequestFailure(
            terminal_reason="recovery_in_progress",
            requests_sent=0,
            retries_scheduled=0,
            page_offset=500,
            circuit_state="HALF_OPEN",
        )
    finally:
        release.set()
        await owner


def test_transport_failure_retains_attempt_counts_without_a_response_status() -> None:
    state = _RetryRequestState(retries=1, requests_sent=2)

    failure = state.failure(httpx.ConnectError("connection refused"))

    assert failure == ProviderRequestFailure(
        terminal_reason="transport_error",
        requests_sent=2,
        retries_scheduled=1,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("attempts", [3, 8])
@pytest.mark.parametrize("retry_after", [None, 12, 3600])
async def test_chembl_open_prevents_filtered_batch_reduction(
    monkeypatch: pytest.MonkeyPatch, attempts: int, retry_after: int | None
) -> None:
    """The third failed send can open the circuit on the final budgeted attempt."""
    from bioetl.infrastructure.adapters.http import circuit_breaker

    monkeypatch.setattr(circuit_breaker, "_now", lambda: 100.0)
    client, adapter = _chembl_page_client(
        threshold=3, recovery_timeout=3000, max_attempts=attempts
    )
    sent: list[httpx.URL] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.url)
        if retry_after is None and len(sent) == 3:
            raise httpx.RemoteProtocolError("connection closed", request=request)
        headers = {"Retry-After": str(retry_after)} if len(sent) == 3 else {}
        return httpx.Response(504, headers=headers)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(ServiceUnavailableError) as error:
            await anext(
                adapter.fetch_filtered("target_component", ["1", "2"], "component_id")
            )

        failure = error.value.request_failure
        assert isinstance(failure, ProviderRequestFailure)
        assert (failure.requests_sent, failure.retries_scheduled) == (3, 2)
        assert (failure.terminal_reason, failure.circuit_state) == (
            "circuit_open",
            "OPEN",
        )
        assert failure.circuit_cooldown_seconds == 3000
        assert failure.probe_delay_seconds == max(3000, retry_after or 0)
        assert failure.provider_retry_after_seconds == retry_after
        assert failure.last_http_status == 504
        assert isinstance(error.value.__cause__, CircuitBreakerOpenError)
        assert not adapter._is_retry_exhausted_error(error.value)
        assert len(sent) == 3 and len(set(sent)) == 1
        assert sent[0].params["component_id__in"] == "1,2"
        assert not any(
            call.args[0] == "batch_reduction_retry"
            for call in adapter.logger.warning.call_args_list
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("probe_status", [200, 504])
async def test_chembl_single_recovery_probe_after_local_cooldown(
    monkeypatch: pytest.MonkeyPatch, probe_status: int
) -> None:
    from bioetl.infrastructure.adapters.http import circuit_breaker

    now = 100.0
    monkeypatch.setattr(circuit_breaker, "_now", lambda: now)
    client, adapter = _chembl_page_client(threshold=3, recovery_timeout=3000)
    guard = client.circuit_breaker
    sent: list[str] = []
    endpoint = "https://chembl.example.test/target"

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(guard.get_state().value)
        status = 504 if len(sent) <= 3 else probe_status
        return httpx.Response(status, json={"targets": [], "page_meta": {"next": None}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(ServiceUnavailableError):
            await adapter._fetch_page(endpoint, {"offset": 0}, "target")
        now += 2999
        with pytest.raises(ServiceUnavailableError) as blocked:
            await adapter._fetch_page(endpoint, {"offset": 0}, "target")
        assert blocked.value.request_failure.requests_sent == 0
        assert blocked.value.request_failure.circuit_cooldown_seconds == 1
        assert sent == ["CLOSED"] * 3
        now += 1
        if probe_status == 200:
            await adapter._fetch_page(endpoint, {"offset": 0}, "target")
            assert guard.get_state().value == "CLOSED"
            assert guard.get_failure_count() == 0
        else:
            with pytest.raises(ServiceUnavailableError) as reopened:
                await adapter._fetch_page(endpoint, {"offset": 0}, "target")
            assert reopened.value.request_failure.requests_sent == 1
            assert reopened.value.request_failure.circuit_cooldown_seconds == 3000
            assert guard.get_state().value == "OPEN"
        assert sent == ["CLOSED"] * 3 + ["HALF_OPEN"]


@pytest.mark.asyncio
async def test_chembl_success_on_third_attempt_resets_failure_count() -> None:
    client, adapter = _chembl_page_client(threshold=3, max_attempts=3)
    statuses = iter([504, 504, 200])

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            next(statuses), json={"targets": [], "page_meta": {"next": None}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        await adapter._fetch_page(
            "https://chembl.example.test/target", {"offset": 0}, "target"
        )
    assert client.rate_limiter.acquire.await_count == 3
    assert client.circuit_breaker.get_state().value == "CLOSED"
    assert client.circuit_breaker.get_failure_count() == 0


@pytest.mark.asyncio
async def test_chembl_retry_exhaustion_with_closed_circuit_still_splits_ids() -> None:
    client, adapter = _chembl_page_client(threshold=3, max_attempts=2)
    batches: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        batch = request.url.params["component_id__in"]
        batches.append(batch)
        if batch == "1,2,3,4":
            return httpx.Response(504)
        records = [{"component_id": int(key)} for key in batch.split(",")]
        return httpx.Response(
            200, json={"target_components": records, "page_meta": {"next": None}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        records = [
            record
            async for record in adapter.fetch_filtered(
                "target_component", ["1", "2", "3", "4"], "component_id"
            )
        ]
    assert batches == ["1,2,3,4", "1,2,3,4", "1,2", "3,4"]
    assert [record["component_id"] for record in records] == [1, 2, 3, 4]
    assert client.circuit_breaker.get_state().value == "CLOSED"
