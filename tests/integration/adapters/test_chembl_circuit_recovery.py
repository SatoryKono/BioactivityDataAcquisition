"""Exercise ChEMBL data-page recovery through the public adapter and HTTP guard."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from bioetl.domain.exceptions import CriticalError, ServiceUnavailableError
from bioetl.domain.resilience import AdapterConfig, RetryConfig
from bioetl.domain.types import BronzeRecord, CircuitBreakerState
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.http.circuit_breaker import CircuitBreakerGuard
from bioetl.infrastructure.adapters.http.client import UnifiedHTTPClient
from bioetl.infrastructure.adapters.http.rate_limiter import TokenBucketRateLimiter


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_probe", [False, True], ids=["success", "cancel"])
async def test_assay_fetch_recovers_on_the_same_adapter(
    monkeypatch: pytest.MonkeyPatch, cancel_probe: bool
) -> None:
    now = 100.0
    monkeypatch.setattr(
        "bioetl.infrastructure.adapters.http.circuit_breaker._now", lambda: now
    )
    guard = CircuitBreakerGuard("chembl", failure_threshold=3, recovery_timeout=3000)
    client = UnifiedHTTPClient(
        rate_limiter=TokenBucketRateLimiter(10000, 10),
        circuit_breaker=guard,
        provider="chembl",
        retry_config=RetryConfig(max_attempts=5, base_delay=0.001, max_delay=0.002),
    )
    adapter = ChemblAdapter(client, MagicMock(), AdapterConfig(page_size=1000))
    requests: list[httpx.Request] = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) <= 3:
            return httpx.Response(500)
        if len(requests) == 4:
            entered.set()
            await release.wait()
        return httpx.Response(
            200,
            json={
                "assays": [{"assay_chembl_id": "CHEMBL1"}],
                "page_meta": {"next": None},
            },
        )

    async def fetch() -> list[BronzeRecord]:
        return [record async for record in adapter.fetch("assay")]

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        with pytest.raises(ServiceUnavailableError):
            await fetch()
        assert len(requests) == 3
        assert guard.get_state() is CircuitBreakerState.OPEN

        now += 2999
        with pytest.raises(CriticalError, match="UNHEALTHY"):
            await fetch()
        assert len(requests) == 3

        now += 2
        owner = asyncio.create_task(fetch())
        started = asyncio.create_task(entered.wait())
        try:
            done, _ = await asyncio.wait(
                {owner, started}, timeout=2, return_when=asyncio.FIRST_COMPLETED
            )
            if owner in done:
                # Propagate premature rejection from the public fetch call.
                await owner
            assert started in done, "recovery request did not reach the transport"
            assert guard.get_state() is CircuitBreakerState.HALF_OPEN
            with pytest.raises((CriticalError, ServiceUnavailableError)):
                await asyncio.wait_for(fetch(), timeout=2)
            assert len(requests) == 4
            assert requests[-1].url.params["limit"] == "500"
            if cancel_probe:
                owner.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await owner
            else:
                release.set()
                assert await asyncio.wait_for(owner, timeout=2) == [
                    {"assay_chembl_id": "CHEMBL1"}
                ]
        finally:
            release.set()
            started.cancel()
            if not owner.done():
                owner.cancel()
            await asyncio.gather(owner, started, return_exceptions=True)

        if cancel_probe:
            assert guard.get_state() is CircuitBreakerState.HALF_OPEN
            assert await fetch() == [{"assay_chembl_id": "CHEMBL1"}]
            assert requests[-1].url.params["limit"] == "500"
        assert guard.get_state() is CircuitBreakerState.CLOSED
        assert await fetch() == [{"assay_chembl_id": "CHEMBL1"}]
        assert requests[-1].url.params["limit"] == "1000"
        assert len(requests) == (6 if cancel_probe else 5)
