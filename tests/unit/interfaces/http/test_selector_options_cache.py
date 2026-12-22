"""Availability guarantees for explicitly opted-in selector clients."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from bioetl.interfaces.http import _selector_options_cache as module
from bioetl.interfaces.http._forensic_request_budget import ForensicEndpointUnavailable

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
QUERY = {"dimension": "workflow", "response_shape": "options"}
PAYLOAD = {"items": [{"text": "assay", "value": "chembl_assay"}]}


async def test_snapshot_identity_tracks_scope_and_content():
    first, second = module.SelectorOptionsCache(), module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    original = (await read(first, loader))["catalog"]["snapshot_id"]
    assert (await read(second, loader))["catalog"]["snapshot_id"] == original
    scoped = await read(second, loader, {**QUERY, "pipeline": "chembl_assay"})
    assert scoped["catalog"]["snapshot_id"] != original
    changed = module.SelectorOptionsCache()
    result = await read(changed, AsyncMock(return_value={"items": []}))
    assert result["catalog"]["snapshot_id"] != original


async def read(
    cache, loader, query=None, limiter=None, timeout=1, freshness_deadline=None
):
    return await cache.read(
        QUERY if query is None else query,
        loader,
        limiter=limiter if limiter is not None else asyncio.Semaphore(4),
        timeout_seconds=timeout,
        queue_timeout_seconds=0.02,
        freshness_deadline=freshness_deadline,
    )


async def test_twenty_cold_clients_share_one_refresh_and_cancellation():
    cache = module.SelectorOptionsCache()
    started, release = asyncio.Event(), asyncio.Event()

    async def load():
        started.set()
        await release.wait()
        return PAYLOAD

    loader = AsyncMock(side_effect=load)
    tasks = [asyncio.create_task(read(cache, loader)) for _ in range(20)]
    await started.wait()
    tasks[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    release.set()
    results = await asyncio.gather(*tasks[1:])
    assert loader.await_count == 1
    assert all(row["items"] == PAYLOAD["items"] for row in results)
    assert len({row["catalog"]["snapshot_id"] for row in results}) == 1
    results[0]["items"].clear()
    assert (await read(cache, loader))["items"] == PAYLOAD["items"]


async def test_stale_is_immediate_under_saturation_and_expires(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    now[0] = module.FRESH_SECONDS + 1
    result = await read(cache, loader, limiter=asyncio.Semaphore(0))
    assert result["catalog"]["state"] == "stale"
    assert result["catalog"]["refresh_in_progress"]
    assert result["items"][0] == {
        "text": "assay [STALE catalog]",
        "value": "chembl_assay",
    }
    await asyncio.gather(*cache._tasks.values())
    assert cache.status(QUERY)["last_refresh_error"] == "capacity_exhausted"
    now[0] = module.MAX_AGE_SECONDS + 1
    with pytest.raises(ForensicEndpointUnavailable):
        await read(cache, loader, limiter=asyncio.Semaphore(0))
    assert cache.status(QUERY)["state"] == "unavailable"
    assert loader.await_count == 1


async def test_dashboard_stale_call_joins_refresh_but_other_opted_in_clients_stay_immediate(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = module.FRESH_SECONDS + 1
    started, release = asyncio.Event(), asyncio.Event()

    async def refresh():
        started.set()
        await release.wait()
        return {"items": [{"text": "updated", "value": "chembl_assay"}]}

    loader.side_effect = refresh
    dashboard = asyncio.create_task(
        read(cache, loader, freshness_deadline=clock[0] + 1)
    )
    await started.wait()
    legacy = await read(cache, loader)
    assert legacy["catalog"]["state"] == "stale"
    assert legacy["items"][0]["text"].endswith("[STALE catalog]")
    assert not dashboard.done()
    release.set()
    result = await dashboard
    assert loader.await_count == 2
    assert result["catalog"]["state"] == "fresh"
    assert result["items"][0]["text"] == "updated"


async def test_dashboard_stale_wait_uses_remaining_deadline_and_preserves_inflight_refresh(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = module.FRESH_SECONDS + 1
    release = asyncio.Event()

    async def refresh():
        await release.wait()
        return PAYLOAD

    loader.side_effect = refresh
    try:
        result = await asyncio.wait_for(
            read(cache, loader, timeout=1, freshness_deadline=clock[0] + 0.02),
            timeout=0.5,
        )
        assert result["catalog"]["state"] == "stale"
        assert result["catalog"]["refresh_in_progress"] is True
        assert result["items"][0]["text"].endswith("[STALE catalog]")
        assert loader.await_count == 2
    finally:
        release.set()
        await asyncio.gather(*cache._tasks.values())
    assert cache.status(QUERY)["state"] == "fresh"


async def test_dashboard_refresh_failure_returns_only_eligible_stale_snapshot(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = module.FRESH_SECONDS + 1
    loader.side_effect = OSError("source unreadable")
    result = await read(cache, loader, freshness_deadline=clock[0] + 1)
    assert result["catalog"]["state"] == "stale"
    assert result["catalog"]["last_refresh_error"] == "catalog_refresh_failed"
    assert result["items"][0]["text"].endswith("[STALE catalog]")
    clock[0] = module.MAX_AGE_SECONDS
    with pytest.raises(ForensicEndpointUnavailable) as error:
        await read(cache, loader, freshness_deadline=clock[0] + 1)
    assert error.value.reason == "catalog_refresh_failed"
    assert cache.status(QUERY)["state"] == "unavailable"


async def test_dashboard_wait_does_not_serve_snapshot_that_expires_during_refresh(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = module.MAX_AGE_SECONDS - 1
    started, release = asyncio.Event(), asyncio.Event()

    async def fail():
        started.set()
        await release.wait()
        raise OSError("source unreadable")

    loader.side_effect = fail
    pending = asyncio.create_task(read(cache, loader, freshness_deadline=clock[0] + 5))
    await started.wait()
    clock[0] = module.MAX_AGE_SECONDS
    release.set()
    with pytest.raises(ForensicEndpointUnavailable) as error:
        await pending
    assert error.value.reason == "catalog_refresh_failed"
    assert cache.status(QUERY)["state"] == "unavailable"


async def test_dashboard_saturation_preserves_eligible_stale_and_capacity_reason(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = module.FRESH_SECONDS + 1
    result = await read(
        cache, loader, limiter=asyncio.Semaphore(0), freshness_deadline=clock[0] + 1
    )
    assert result["catalog"]["state"] == "stale"
    assert result["catalog"]["last_refresh_error"] == "capacity_exhausted"
    assert result["items"][0]["text"].endswith("[STALE catalog]")
    assert loader.await_count == 1


async def test_dashboard_cold_wait_does_not_add_queue_timeout(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    release = asyncio.Event()

    async def refresh():
        await release.wait()
        return PAYLOAD

    loader = AsyncMock(side_effect=refresh)
    try:
        with pytest.raises(ForensicEndpointUnavailable) as error:
            await asyncio.wait_for(
                read(cache, loader, timeout=1, freshness_deadline=0.02),
                timeout=0.5,
            )
        assert error.value.status_code == 504
        assert cache.status(QUERY)["refresh_in_progress"]
        assert loader.await_count == 1
    finally:
        release.set()
        await asyncio.gather(*cache._tasks.values())
    assert cache.status(QUERY)["state"] == "fresh"


async def test_scope_timezone_policy_isolation_and_no_io_for_ready_options():
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    queries = [
        {**QUERY, "pipeline": "A"},
        {**QUERY, "pipeline": "B"},
        {**QUERY, "pipeline": "A", "timezone": "Europe/Kiev"},
        {**QUERY, "pipeline": "A", "exact_run_only": "1"},
    ]
    for query in queries:
        await read(cache, loader, query)
    result = await read(
        cache, loader, {**queries[0], "allow_stale": "1"}, asyncio.Semaphore(0)
    )
    assert result["catalog"]["state"] == "fresh"
    assert loader.await_count == 4
    assert cache.status({**queries[0], "status_only": "1"})["state"] == "fresh"


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (29, "fresh"),
        (30, "stale"),
        (119, "stale"),
        (120, "unavailable"),
        (299, "unavailable"),
        (300, "unavailable"),
        (599, "unavailable"),
        (600, "unavailable"),
    ],
)
async def test_serving_bounds_match_the_selector_contract(monkeypatch, age, expected):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    await read(cache, loader)
    clock[0] = age
    assert cache.status(QUERY)["state"] == expected
    loader.side_effect = OSError("source unavailable")
    if expected == "unavailable":
        with pytest.raises(ForensicEndpointUnavailable) as failure:
            await read(cache, loader)
        assert failure.value.reason == "catalog_refresh_failed"
    else:
        result = await read(cache, loader)
        assert result["items"][0]["value"] == "chembl_assay"
        assert result["catalog"]["refresh_in_progress"] == (expected == "stale")
    await cache.close()
    assert loader.await_count == (1 if expected == "fresh" else 2)


async def test_successful_refresh_resets_age_and_keeps_unchanged_snapshot_id(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    initial = (await read(cache, loader))["catalog"]
    clock[0] = 30.0
    refresh = await read(cache, loader)
    assert refresh["catalog"]["state"] == "stale"
    await asyncio.gather(*cache._tasks.values())
    status = cache.status({**QUERY, "status_only": "1"})
    assert status["snapshot_id"] == initial["snapshot_id"]
    assert status["age_seconds"] == 0
    assert status["state"] == "fresh"
    assert status["last_refresh_error"] is None
    assert not status["refresh_in_progress"]
    assert loader.await_count == 2


async def test_timeout_holds_slot_and_single_flight_until_work_drains():
    cache = module.SelectorOptionsCache()
    release = asyncio.Event()
    limiter = asyncio.Semaphore(1)

    async def load():
        await release.wait()
        return PAYLOAD

    loader = AsyncMock(side_effect=load)
    try:
        with pytest.raises(ForensicEndpointUnavailable) as error:
            await read(cache, loader, limiter=limiter, timeout=0.01)
        assert error.value.status_code == 504
        assert limiter.locked()
        assert cache.status(QUERY)["refresh_in_progress"]
        with pytest.raises(ForensicEndpointUnavailable):
            await read(cache, loader, limiter=limiter, timeout=0.01)
        assert loader.await_count == 1
    finally:
        release.set()
        await asyncio.gather(*cache._tasks.values())
        await asyncio.sleep(0)
    assert not limiter.locked()
    assert cache.status(QUERY)["state"] == "unavailable"


async def test_failed_refresh_preserves_good_snapshot_and_throttles_retry(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    initial = await read(cache, loader)
    now[0] = module.FRESH_SECONDS + 1
    loader.side_effect = OSError("unreadable source")
    await read(cache, loader)
    await asyncio.gather(*cache._tasks.values())
    for _ in range(20):
        result = await read(cache, loader)
        assert result["catalog"]["snapshot_id"] == initial["catalog"]["snapshot_id"]
        assert result["catalog"]["last_refresh_error"] == "catalog_refresh_failed"
    assert loader.await_count == 2
    await cache.close()
    with pytest.raises(ForensicEndpointUnavailable, match="shutting_down"):
        await read(cache, loader)


async def test_lru_cache_size_is_bounded(monkeypatch):
    monkeypatch.setattr(module, "MAX_ENTRIES", 2)
    cache = module.SelectorOptionsCache()
    loader = AsyncMock(return_value=PAYLOAD)
    for scope in ("A", "B", "A", "C"):
        await read(cache, loader, {**QUERY, "pipeline": scope})
    assert len(cache._entries) == 2
    assert loader.await_count == 3
    assert cache.status({**QUERY, "pipeline": "A"})["state"] == "fresh"
    assert cache.status({**QUERY, "pipeline": "B"})["state"] == "unavailable"


async def test_different_scopes_cannot_exceed_refresh_cap(monkeypatch):
    monkeypatch.setattr(module, "MAX_REFRESHES", 2)
    cache = module.SelectorOptionsCache()
    release = asyncio.Event()

    async def load():
        await release.wait()
        return PAYLOAD

    loader = AsyncMock(side_effect=load)
    tasks = [
        asyncio.create_task(read(cache, loader, {**QUERY, "pipeline": str(i)}))
        for i in range(20)
    ]
    try:
        await asyncio.sleep(0)
        assert len(cache._tasks) == 2
    finally:
        release.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert loader.await_count == 2
    failures = [
        item for item in results if isinstance(item, ForensicEndpointUnavailable)
    ]
    assert len(failures) == 18
    assert all(item.reason == "capacity_exhausted" for item in failures)
