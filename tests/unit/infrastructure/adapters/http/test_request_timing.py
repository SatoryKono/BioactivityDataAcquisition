"""Real HTTP orchestration distinguishes local waits from provider failures."""

import asyncio
from contextlib import nullcontext
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from bioetl.domain.exceptions import RetryExhaustedError, CircuitBreakerOpenError
from bioetl.domain.exceptions import ServiceUnavailableError
from bioetl.domain.models.filter import ExtractionParams
from bioetl.domain.resilience import RetryConfig
from bioetl.domain.types import HealthStatus
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.chembl._health_probe import probe_chembl_status
from bioetl.infrastructure.adapters.http.client import UnifiedHTTPClient
from bioetl.infrastructure.adapters.http.circuit_breaker import CircuitBreakerGuard
from bioetl.infrastructure.adapters.http.rate_limiter import TokenBucketRateLimiter
from bioetl.infrastructure.adapters.http import request_timing, rate_limiter


def make_client(limiter=None, **kwargs):
    return UnifiedHTTPClient(
        rate_limiter=limiter or TokenBucketRateLimiter(100, 1),
        circuit_breaker=CircuitBreakerGuard(
            provider="chembl", failure_threshold=2, recovery_timeout=10
        ),
        provider="chembl",
        logger=MagicMock(),
        retry_config=RetryConfig(max_attempts=2, base_delay=0.001, max_delay=300),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_health_transport_deadline_excludes_admission_wait(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(
        request_timing, "time", SimpleNamespace(monotonic=lambda: now[0])
    )

    class WaitingLimiter:
        async def acquire(self):
            await asyncio.sleep(0.03)
            now[0] += 0.03

    client = make_client(WaitingLimiter())
    requests = []

    def respond(request):
        requests.append(request)
        now[0] += 0.001
        return httpx.Response(200, json={"status": "UP"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        result = await probe_chembl_status(
            http_client=client,
            adapter_metrics=SimpleNamespace(measure_request=lambda _: nullcontext()),
            logger=client.logger,
            provider_name="chembl",
            timeout_seconds=0.01,
            health_errors=(TimeoutError, httpx.HTTPError),
            transient_errors=(TimeoutError,),
            handle_response=lambda response: (
                HealthStatus.HEALTHY
                if response.json()["status"] == "UP"
                else HealthStatus.DEGRADED
            ),
        )
    assert result == HealthStatus.HEALTHY
    assert len(requests) == 1
    facts = client.logger.info.call_args.kwargs
    assert facts["admission_seconds"] == pytest.approx(0.03)
    assert facts["transport_seconds"] == pytest.approx(0.001)


@pytest.mark.asyncio
@pytest.mark.parametrize("initial_failures", [0, 1])
async def test_chembl_probe_deadlines_preserve_capacity_for_first_page_retry(
    monkeypatch, initial_failures
):
    monkeypatch.setattr(
        "bioetl.infrastructure.adapters.chembl.health.CHEMBL_HEALTH_PROBE_TIMEOUT_SECONDS",
        0.01,
    )
    guard = CircuitBreakerGuard(provider="chembl", failure_threshold=3)
    client = UnifiedHTTPClient(
        rate_limiter=TokenBucketRateLimiter(1000, 1),
        circuit_breaker=guard,
        provider="chembl",
        logger=MagicMock(),
        retry_config=RetryConfig(max_attempts=2, base_delay=0.001),
    )
    adapter = ChemblAdapter(http_client=client, logger=client.logger)
    probes = []
    data_requests = []

    async def respond(request):
        if request.url.path.endswith("/prime"):
            raise httpx.ReadTimeout("initial upstream failure")
        if request.url.path.endswith("/status"):
            probes.append(guard.get_failure_count())
            await asyncio.Event().wait()
        data_requests.append(request.url)
        if len(data_requests) == 1:
            return httpx.Response(500)
        return httpx.Response(
            200,
            json={
                "targets": [{"target_chembl_id": "CHEMBL1"}],
                "page_meta": {"next": None},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        if initial_failures:
            with pytest.raises(httpx.ReadTimeout):
                await client.get_once("https://example.test/prime")
        last_failure = guard.get_last_failure_time()
        assert (await adapter.check_health()).status == HealthStatus.DEGRADED
        assert probes == [initial_failures, initial_failures]
        assert guard.get_failure_count() == initial_failures
        assert guard.get_last_failure_time() == last_failure
        records = [rec async for rec in adapter.fetch("target", limit=1000)]

    assert records == [{"target_chembl_id": "CHEMBL1"}]
    assert len(data_requests) == 2
    assert data_requests[0] == data_requests[1]
    assert data_requests[0].params["offset"] == "0"
    assert data_requests[0].params["limit"] == "500"
    assert guard.get_failure_count() == 0
    assert adapter._get_effective_health_status() == HealthStatus.HEALTHY


@pytest.mark.asyncio
@pytest.mark.parametrize("recovers", [False, True])
async def test_degraded_target_second_page_retries_only_its_own_offset(
    monkeypatch, recovers
):
    monkeypatch.setattr(
        "bioetl.infrastructure.adapters.chembl.health.CHEMBL_HEALTH_PROBE_TIMEOUT_SECONDS",
        0.01,
    )
    guard = CircuitBreakerGuard(provider="chembl", failure_threshold=3)
    client = UnifiedHTTPClient(
        provider="chembl",
        logger=MagicMock(),
        circuit_breaker=guard,
        rate_limiter=TokenBucketRateLimiter(1000, 1),
        retry_config=RetryConfig(max_attempts=8, base_delay=0.001),
    )
    filters = {
        "target_type": "SINGLE PROTEIN",
        "organism__isnull": False,
        "tax_id__isnull": False,
    }
    adapter = ChemblAdapter(
        http_client=client,
        logger=client.logger,
        extraction_params=ExtractionParams(filters),
    )
    offsets = []
    received = []

    async def respond(request):
        if request.url.path.endswith("/status"):
            await asyncio.Event().wait()
        assert request.url.path.endswith("/target")
        params = request.url.params
        assert params["limit"] == "500"
        assert params["target_type"] == "SINGLE PROTEIN"
        assert params["organism__isnull"] == params["tax_id__isnull"] == "false"
        offset = int(params["offset"])
        offsets.append(offset)
        if offset and (not recovers or len(offsets) == 2):
            return httpx.Response(500)
        targets = [
            {"target_chembl_id": f"CHEMBL{i}"} for i in range(offset, offset + 500)
        ]
        return httpx.Response(
            200,
            json={
                "targets": targets,
                "page_meta": {"next": "second" if not offset else None},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        assert (await adapter.check_health()).status == HealthStatus.DEGRADED
        with nullcontext() if recovers else pytest.raises(ServiceUnavailableError):
            async for record in adapter.fetch("target", limit=1000):
                received.append(record["target_chembl_id"])
    assert offsets == ([0, 500, 500] if recovers else [0, 500, 500, 500])
    expected_count = 1000 if recovers else 500
    assert len(received) == len(set(received)) == expected_count
    assert received == [f"CHEMBL{i}" for i in range(expected_count)]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 429, 500, 502, 503, 504])
async def test_probe_deadline_preserves_received_headers_and_closes_body(
    monkeypatch, status
):
    clock = virtual_clock(monkeypatch)
    client = make_client()
    sent_at = []
    closed = asyncio.Event()

    class StalledBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"status":'
            await asyncio.Event().wait()

        async def aclose(self):
            closed.set()

    def respond(request):
        sent_at.append(clock[0])
        if len(sent_at) == 1:
            return httpx.Response(
                status, stream=StalledBody(), headers={"Retry-After": "60"}
            )
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(TimeoutError):
            await client.get_once(
                "https://example.test/status",
                request_timeout=0.01,
                diagnostic_probe=True,
            )
        assert closed.is_set()
        assert client.circuit_breaker.get_failure_count() == int(status != 200)
        attempt = client.logger.info.call_args.kwargs
        assert attempt["status_code"] == status
        assert attempt["error_type"] == "TimeoutError"
        await client.get_once("https://example.test/data")
    assert sent_at[1] >= 60 if status in (429, 503) else sent_at[1] < 60


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout, httpx.ReadTimeout, TimeoutError]
)
async def test_probe_transport_error_before_own_deadline_counts(error):
    client = make_client()

    def respond(request):
        raise error("transport failed")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(error):
            await client.get_once(
                "https://example.test/status", request_timeout=5, diagnostic_probe=True
            )
    assert client.circuit_breaker.get_failure_count() == 1


@pytest.mark.asyncio
async def test_transport_timeout_remains_a_real_failure():
    client = make_client()

    async def respond(request):
        await asyncio.sleep(1)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(TimeoutError):
            await client.get_once(
                "https://example.test/health?api_key=secret", request_timeout=0.01
            )
    facts = client.logger.info.call_args.kwargs
    assert facts["phase"] == "transport"
    assert facts["error_type"] == "TimeoutError"
    assert client.circuit_breaker.get_failure_count() == 1
    assert "secret" not in str(client.logger.mock_calls)


@pytest.mark.asyncio
async def test_cancellation_during_admission_never_calls_transport():
    entered = asyncio.Event()

    class WaitingLimiter:
        async def acquire(self):
            entered.set()
            await asyncio.Event().wait()

    client = make_client(WaitingLimiter())
    requests = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: requests.append(request))
    ) as transport:
        client._client = transport
        task = asyncio.create_task(client.get_once("https://example.test/health"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert requests == []
    assert client.circuit_breaker.get_state().value == "CLOSED"
    assert client.logger.info.call_args.kwargs["phase"] == "admission"


def virtual_clock(monkeypatch):
    now = [0.0]

    async def sleep(delay):
        now[0] += delay

    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(request_timing, "time", clock)
    monkeypatch.setattr(rate_limiter, "time", clock)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return now


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_after", ["0", "250", "invalid"])
async def test_anonymous_semanticscholar_batch_retries_keep_100_second_floor(
    monkeypatch, retry_after
):
    now = virtual_clock(monkeypatch)
    sent = []

    def respond(request):
        sent.append(now[0])
        return (
            httpx.Response(429, headers={"Retry-After": retry_after})
            if len(sent) < 5
            else httpx.Response(200, json=[])
        )

    client = UnifiedHTTPClient(
        rate_limiter=TokenBucketRateLimiter(0.01, 1),
        circuit_breaker=CircuitBreakerGuard(
            provider="semanticscholar", failure_threshold=10, recovery_timeout=600
        ),
        provider="semanticscholar",
        logger=MagicMock(),
        retry_config=RetryConfig(max_attempts=5, base_delay=30, max_delay=300),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        response = await client.post(
            "https://example.test/paper/batch", json={"ids": ["DOI:10.1234/test"]}
        )
    assert response.status_code == 200
    assert len(sent) == 5
    floor = 250 if retry_after == "250" else 100
    assert all(right - left >= floor for left, right in pairwise(sent))


@pytest.mark.asyncio
async def test_health_retry_after_delays_following_data_request(monkeypatch):
    now = virtual_clock(monkeypatch)
    sent = []

    def respond(request):
        sent.append(now[0])
        return (
            httpx.Response(429, headers={"Retry-After": "120"})
            if len(sent) == 1
            else httpx.Response(200)
        )

    client = make_client(TokenBucketRateLimiter(0.02, 1))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_once("https://example.test/health")
        assert (await client.get("https://example.test/data")).status_code == 200
    assert sent == [0.0, 120.0]


@pytest.mark.asyncio
async def test_excessive_retry_after_stops_without_early_retry(monkeypatch):
    now = virtual_clock(monkeypatch)
    sent = []

    def respond(request):
        sent.append(now[0])
        return httpx.Response(429, headers={"Retry-After": "3600"})

    client = make_client()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(RetryExhaustedError) as caught:
            await client.get("https://example.test/data")
    assert sent == [0.0]
    assert "wait budget" in str(caught.value.last_error)


@pytest.mark.asyncio
async def test_forbidden_is_not_retried(monkeypatch):
    now = virtual_clock(monkeypatch)
    sent = []

    def respond(request):
        sent.append(now[0])
        return httpx.Response(403)

    client = make_client()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(httpx.HTTPStatusError):
            await client.get("https://example.test/data")
    assert sent == [0.0]


@pytest.mark.asyncio
async def test_concurrent_health_and_data_share_one_bucket(monkeypatch):
    real_sleep = asyncio.sleep
    now = virtual_clock(monkeypatch)
    advance_clock = asyncio.sleep
    sleepers = 0
    peak_sleepers = 0

    async def cooperative_sleep(delay):
        nonlocal sleepers, peak_sleepers
        sleepers += 1
        peak_sleepers = max(peak_sleepers, sleepers)
        try:
            await real_sleep(0)
            # Tiny floating-point deficits must still advance the virtual clock.
            await advance_clock(max(delay, 1e-9))
        finally:
            sleepers -= 1

    monkeypatch.setattr(asyncio, "sleep", cooperative_sleep)
    sent = []

    def respond(request):
        sent.append(now[0])
        return httpx.Response(200)

    limiter = TokenBucketRateLimiter(50, 1)
    # All three requests must contend, including health, not just the data pair.
    await limiter.acquire()
    client = make_client(limiter)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        await asyncio.gather(
            client.get_once("https://example.test/health"),
            client.get("https://example.test/a"),
            client.get("https://example.test/b"),
        )
    assert peak_sleepers == 3, "health/data must all wait concurrently"
    assert len(sent) == 3
    sent.sort()
    assert all(b - a >= 0.018 for a, b in pairwise(sent))


@pytest.mark.asyncio
async def test_circuit_opens_then_recovers_without_reset(monkeypatch):
    from bioetl.infrastructure.adapters.http import circuit_breaker

    now = virtual_clock(monkeypatch)
    monkeypatch.setattr(circuit_breaker, "_now", lambda: now[0])
    sent = []

    def respond(request):
        sent.append(now[0])
        return httpx.Response(503 if len(sent) <= 2 else 200)

    client = make_client()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        for _ in range(2):
            with pytest.raises(httpx.HTTPStatusError):
                await client.get_once("https://example.test/health")
        with pytest.raises(CircuitBreakerOpenError):
            await client.get_once("https://example.test/health")
        assert len(sent) == 2
        now[0] += 11
        assert (await client.get_once("https://example.test/health")).status_code == 200
    assert client.circuit_breaker.get_state().value == "CLOSED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("probe_status", "expected_state", "failure_count"),
    [
        (200, "CLOSED", 0),
        (404, "CLOSED", 0),
        (429, "OPEN", 2),
        (503, "OPEN", 2),
        (507, "OPEN", 2),
    ],
)
async def test_diagnostic_probe_uses_breaker_status_policy(
    monkeypatch, probe_status, expected_state, failure_count
):
    from bioetl.infrastructure.adapters.http import circuit_breaker

    now = virtual_clock(monkeypatch)
    monkeypatch.setattr(circuit_breaker, "_now", lambda: now[0])
    guard = CircuitBreakerGuard(
        provider="crossref", failure_threshold=1, recovery_timeout=10
    )
    client = UnifiedHTTPClient(
        provider="crossref",
        circuit_breaker=guard,
        rate_limiter=TokenBucketRateLimiter(100, 2),
    )
    statuses = iter((500, probe_status))
    sent = []

    def respond(request):
        sent.append(request)
        return httpx.Response(next(statuses))

    url = "https://example.test/health"
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_once(url, diagnostic_probe=True)
        assert guard.get_state().value == "OPEN"

        now[0] += 11
        if probe_status == 200:
            assert (
                await client.get_once(url, diagnostic_probe=True)
            ).status_code == 200
        else:
            with pytest.raises(httpx.HTTPStatusError) as probe_error:
                await client.get_once(url, diagnostic_probe=True)
            assert probe_error.value.response.status_code == probe_status

    assert len(sent) == 2
    assert guard.get_state().value == expected_state
    assert guard.get_failure_count() == failure_count


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "expected"), [(404, "CLOSED"), (507, "OPEN")])
async def test_breaker_classifies_raised_http_status_like_a_response(
    monkeypatch, status, expected
):
    from bioetl.infrastructure.adapters.http import circuit_breaker

    now = virtual_clock(monkeypatch)
    monkeypatch.setattr(circuit_breaker, "_now", lambda: now[0])
    guard = CircuitBreakerGuard(
        provider="crossref", failure_threshold=1, recovery_timeout=10
    )
    guard.force_open()
    now[0] += 11

    async def raise_status():
        response = httpx.Response(
            status, request=httpx.Request("GET", "https://example.test")
        )
        response.raise_for_status()

    with pytest.raises(httpx.HTTPStatusError):
        await guard.call(raise_status)
    assert guard.get_state().value == expected
    assert guard.get_failure_count() == (1 if expected == "OPEN" else 0)


@pytest.mark.asyncio
async def test_507_counts_toward_breaker_without_adding_a_retry():
    client = make_client()
    sent = []

    def respond(request):
        sent.append(request)
        return httpx.Response(507)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(httpx.HTTPStatusError) as error:
            await client.get("https://example.test/data")

    assert len(sent) == 1
    assert error.value.request_failure.retries_scheduled == 0
    assert client.circuit_breaker.get_failure_count() == 1


@pytest.mark.asyncio
async def test_cancellation_during_transport_is_not_a_retry():
    entered = asyncio.Event()

    async def respond(request):
        entered.set()
        await asyncio.Event().wait()

    client = make_client()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        task = asyncio.create_task(client.get("https://example.test/data"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert client.logger.info.call_count == 1
    assert client.logger.info.call_args.kwargs["error_type"] == "CancelledError"
