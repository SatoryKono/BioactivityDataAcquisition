"""Default Run Explorer browse is served from memory with a request-time age."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from bioetl.interfaces.http import _health_server_observability_routing as routing
from bioetl.interfaces.http import _run_explorer_snapshot as snapshot_module
from bioetl.interfaces.http._run_explorer_snapshot import (
    RunExplorerSnapshotCache,
    is_default_recent_browse,
    run_periodic_run_explorer_snapshot,
    stop_run_explorer_snapshot,
)
from bioetl.interfaces.http.health_server import HealthServer
from bioetl.interfaces.http.health_server_routing_mixin import HealthServerRoutingMixin

pytestmark = pytest.mark.unit

_COMPLETED = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
_DEFAULT_URL = (
    "/ops/observability/pipeline-run-reports"
    "?pipeline=.*&limit=20&run_id=-&view=recent"
    "&workflow=.*&run_type=.*&lookup_run_id="
)


def _row(*, age_label: str = "STALE") -> dict[str, object]:
    return {
        "run_id": "kept",
        "status": "success",
        "started_at": (_COMPLETED - timedelta(seconds=10)).isoformat(),
        "completed_at": _COMPLETED.isoformat(),
        "last_event_at": _COMPLETED.isoformat(),
        "event_age_display": age_label,
        "last_event_age_seconds": 1,
    }


def _page() -> dict[str, object]:
    return {
        "order_by": "started_at_desc",
        "index_state": "ok",
        "items": [_row()],
        "count": 1,
    }


def _parsed_default_query() -> dict[str, str]:
    parsed = parse_qs(urlsplit(_DEFAULT_URL).query, keep_blank_values=False)
    return {key: values[-1] for key, values in parsed.items() if values}


def _browse_kwargs(query: dict[str, str], *, limit: int) -> dict[str, object]:
    read = HealthServerRoutingMixin._read_optional_param
    return {
        "view": query.get("view"),
        "limit": limit,
        "pipeline": read(query, "pipeline"),
        "workflow": read(query, "workflow"),
        "run_type": read(query, "run_type"),
        "run_id": read(query, "run_id"),
        "lookup_run_id": read(query, "lookup_run_id"),
    }


def test_parsed_default_url_is_the_hot_key() -> None:
    query = _parsed_default_query()
    assert "lookup_run_id" not in query
    assert is_default_recent_browse(**_browse_kwargs(query, limit=10))
    scoped = dict(query)
    scoped["workflow"] = "daily"
    assert not is_default_recent_browse(**_browse_kwargs(scoped, limit=10))


@pytest.mark.parametrize("limit", [1, 10, 20])
def test_twenty_row_snapshot_serves_bounded_requests_without_rescanning(
    monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    scan = Mock(side_effect=AssertionError("A cached browse must not rescan disk"))
    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", scan)
    cache = RunExplorerSnapshotCache()
    cache._stored = {
        **_page(),
        "items": [{**_row(), "run_id": f"run-{index}"} for index in range(20)],
        "count": 20,
    }
    query = _parsed_default_query()
    result = snapshot_module.take_default_recent_snapshot(
        cache, **_browse_kwargs(query, limit=limit)
    )
    assert result is not None
    assert result["count"] == limit
    assert [row["run_id"] for row in result["items"]] == [
        f"run-{index}" for index in range(limit)
    ]
    assert cache._stored["count"] == len(cache._stored["items"]) == 20
    assert (
        snapshot_module.take_default_recent_snapshot(
            cache, **_browse_kwargs(query, limit=21)
        )
        is None
    )
    assert (
        snapshot_module.take_default_recent_snapshot(
            cache, **_browse_kwargs({**query, "workflow": "other"}, limit=limit)
        )
        is None
    )
    scan.assert_not_called()


@pytest.mark.asyncio
async def test_refresh_strips_cached_age_and_materialize_uses_request_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, object]] = []

    def _scan(**kwargs: object) -> dict[str, object]:
        seen.append(kwargs)
        return _page()

    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", _scan)
    cache = RunExplorerSnapshotCache()
    source = SimpleNamespace(
        _evidence_location_resolver=None,
        _run_manifest_port=object(),
        _run_ledger_port=object(),
        _run_report_store=Mock(),
    )
    await cache.refresh_once(source)
    assert seen[0]["limit"] == 20
    assert seen[0]["resolver"] is None
    assert seen[0]["pipeline"] == ".*"
    assert seen[0]["selected_run_id"] == "-"
    stored = cache._stored
    assert stored is not None
    stored_items = stored["items"]
    assert isinstance(stored_items, list)
    stored_row = stored_items[0]
    assert isinstance(stored_row, dict)
    assert "event_age_display" not in stored_row

    body = cache.materialize(now=_COMPLETED + timedelta(seconds=90))
    assert body is not None
    items = body["items"]
    assert isinstance(items, list)
    first = items[0]
    assert isinstance(first, dict)
    assert first["event_age_display"] == "1 m 30 s"
    assert first["last_event_age_seconds"] == 90
    later = cache.materialize(now=_COMPLETED + timedelta(seconds=120))
    assert later is not None
    later_items = later["items"]
    assert isinstance(later_items, list)
    later_row = later_items[0]
    assert isinstance(later_row, dict)
    assert later_row["event_age_display"] == "2 m"
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_refresh_tolerates_source_without_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []

    def _scan(**kwargs: object) -> dict[str, object]:
        seen.append(kwargs.get("resolver"))
        return _page()

    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", _scan)
    await RunExplorerSnapshotCache().refresh_once(
        SimpleNamespace(
            _run_manifest_port=object(),
            _run_ledger_port=object(),
            _run_report_store=Mock(),
        )
    )
    assert seen == [None]


@pytest.mark.asyncio
async def test_failed_refresh_keeps_the_last_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def _scan(**_kwargs: object) -> dict[str, object]:
        calls["count"] += 1
        if calls["count"] > 1:
            raise RuntimeError("scan failed")
        return _page()

    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", _scan)
    cache = RunExplorerSnapshotCache()
    source = SimpleNamespace(
        _evidence_location_resolver=None,
        _run_manifest_port=object(),
        _run_ledger_port=object(),
        _run_report_store=Mock(),
    )
    await cache.refresh_once(source)
    await cache.refresh_once(source)
    body = cache.materialize(now=_COMPLETED + timedelta(seconds=90))
    assert body is not None
    items = body["items"]
    assert isinstance(items, list)
    row = items[0]
    assert isinstance(row, dict)
    assert row["run_id"] == "kept"
    assert row["event_age_display"] == "1 m 30 s"


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [False, True])
async def test_failed_refresh_is_bounded_and_recovers(monkeypatch, empty):
    page = _page()
    if empty:
        page.update(index_state="valid_empty", items=[], count=0)
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(snapshot_module, "time", SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(snapshot_module, "current_utc_time", lambda: _COMPLETED)
    error = RuntimeError("private detail")
    scan = Mock(side_effect=[error, page, error, error, page])
    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", scan)
    cache = RunExplorerSnapshotCache()
    source = SimpleNamespace(
        _run_manifest_port=object(), _run_ledger_port=None, _run_report_store=Mock()
    )
    await cache.refresh_once(source)
    assert cache.materialize() is None
    await cache.refresh_once(source)
    assert cache.materialize()["index_state"] == page["index_state"]
    await cache.refresh_once(source)
    clock.return_value = 159.0
    stale = cache.materialize()
    assert stale["index_state"] == "stale"
    assert stale["count"] == page["count"]
    assert stale["snapshot_last_success_at"] == _COMPLETED.isoformat()
    assert stale["snapshot_max_age_seconds"] == 60
    assert stale["refresh_error"] == "catalog_refresh_failed"
    assert "private detail" not in str(stale)
    await cache.refresh_once(source)
    clock.return_value = 160.0
    assert cache.materialize() is None
    clock.return_value = 3700.0
    assert cache.materialize() is None
    await cache.refresh_once(source)
    fresh = cache.materialize()
    assert fresh["index_state"] == page["index_state"]
    assert "refresh_error" not in fresh


@pytest.mark.asyncio
async def test_periodic_scan_waits_out_the_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = 0

    def _scan(**_kwargs: object) -> dict[str, object]:
        nonlocal entered
        entered += 1
        return _page()

    monkeypatch.setattr(snapshot_module, "list_recent_pipeline_runs", _scan)
    cache = RunExplorerSnapshotCache()
    source = SimpleNamespace(
        _evidence_location_resolver=None,
        _run_manifest_port=object(),
        _run_ledger_port=object(),
        _run_report_store=Mock(),
    )
    task = asyncio.create_task(
        run_periodic_run_explorer_snapshot(cache, source, interval_seconds=30)
    )
    for _ in range(50):
        if cache.materialize(now=_COMPLETED) is not None:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    assert entered == 1
    await stop_run_explorer_snapshot(task)
    assert task.done()


@pytest.mark.asyncio
async def test_stop_accepts_expected_child_cancellation() -> None:
    started = asyncio.Event()

    async def child() -> None:
        started.set()
        await asyncio.Future()

    task = asyncio.create_task(child())
    await started.wait()
    await stop_run_explorer_snapshot(task)
    assert task.cancelled()


@pytest.mark.asyncio
async def test_stop_propagates_caller_cancellation_during_child_cleanup() -> None:
    started = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    cleanup_finished = asyncio.Event()

    async def child() -> None:
        started.set()
        try:
            await asyncio.Future()
        finally:
            cleaning.set()
            await release.wait()
            cleanup_finished.set()

    task = asyncio.create_task(child())
    await started.wait()
    caller = asyncio.create_task(stop_run_explorer_snapshot(task))
    await cleaning.wait()
    caller.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert caller.cancelled()
    assert task.done()
    assert task.cancelled()
    assert cleanup_finished.is_set()


@pytest.mark.asyncio
async def test_stop_preserves_child_failure() -> None:
    finished = asyncio.Event()

    async def child() -> None:
        try:
            raise RuntimeError("child failed")
        finally:
            finished.set()

    task = asyncio.create_task(child())
    await finished.wait()
    with pytest.raises(RuntimeError, match="child failed"):
        await stop_run_explorer_snapshot(task)


@pytest.mark.asyncio
async def test_server_stop_closes_remaining_resources_when_snapshot_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot_stop = AsyncMock(side_effect=RuntimeError("snapshot failed"))
    control_plane_stop = AsyncMock()
    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.stop_run_explorer_snapshot",
        snapshot_stop,
    )
    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.stop_control_plane_metrics_refresh",
        control_plane_stop,
    )
    listener = Mock()
    listener.wait_closed = AsyncMock()
    server = HealthServer()
    server._run_explorer_refresh_task = Mock()
    server._control_plane_integrity_refresh_task = Mock()
    server._server = listener

    with pytest.raises(RuntimeError, match="snapshot failed"):
        await server.stop()

    snapshot_stop.assert_awaited_once()
    control_plane_stop.assert_awaited_once()
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()
    assert server._run_explorer_refresh_task is None
    assert server._control_plane_integrity_refresh_task is None
    assert server._server is None


@pytest.mark.asyncio
async def test_server_stop_closes_listener_when_metrics_stop_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot_stop = AsyncMock()
    metrics_stop = AsyncMock(side_effect=RuntimeError("metrics failed"))
    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.stop_run_explorer_snapshot",
        snapshot_stop,
    )
    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.stop_control_plane_metrics_refresh",
        metrics_stop,
    )
    listener = Mock()
    listener.wait_closed = AsyncMock()
    server = HealthServer()
    server._run_explorer_refresh_task = Mock()
    server._control_plane_integrity_refresh_task = Mock()
    server._server = listener

    with pytest.raises(RuntimeError, match="metrics failed"):
        await server.stop()

    snapshot_stop.assert_awaited_once()
    metrics_stop.assert_awaited_once()
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()
    assert server._run_explorer_refresh_task is None
    assert server._control_plane_integrity_refresh_task is None
    assert server._server is None


@pytest.mark.asyncio
async def test_stop_allows_cleanup_from_already_cancelled_caller() -> None:
    started = asyncio.Event()
    waiting = asyncio.Event()
    server_closed = asyncio.Event()

    async def child() -> None:
        started.set()
        await asyncio.Future()

    task = asyncio.create_task(child())
    await started.wait()

    async def caller() -> None:
        try:
            waiting.set()
            await asyncio.Future()
        finally:
            await stop_run_explorer_snapshot(task)
            server_closed.set()

    owner = asyncio.create_task(caller())
    await waiting.wait()
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    assert server_closed.is_set()
    assert task.cancelled()


@pytest.mark.asyncio
async def test_default_request_uses_snapshot_without_another_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(side_effect=AssertionError("live catalog scan"))
    monkeypatch.setattr(routing, "list_recent_pipeline_runs", catalog)
    monkeypatch.setattr(
        snapshot_module,
        "current_utc_time",
        lambda: _COMPLETED + timedelta(seconds=90),
    )
    cache = RunExplorerSnapshotCache()
    cache._stored = snapshot_module._without_timing(_page())
    host = SimpleNamespace(
        _read_optional_param=HealthServerRoutingMixin._read_optional_param,
        _run_manifest_port=Mock(),
        _run_report_store=Mock(),
        _run_ledger_port=Mock(),
        _run_explorer_snapshot=cache,
        _send_payload_response=AsyncMock(),
    )
    await routing.handle_pipeline_run_reports_list(host, None, _parsed_default_query())
    catalog.assert_not_called()
    payload = host._send_payload_response.await_args.args[2]
    assert payload["items"][0]["event_age_display"] == "1 m 30 s"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["ok", "valid_empty"])
async def test_warm_browse_does_not_wait_for_an_unfinished_refresh(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    cache = RunExplorerSnapshotCache()
    rows = [_row(), _row()] if state == "ok" else []
    cache._stored = {
        **_page(),
        "index_state": state,
        "items": rows,
        "count": len(rows),
        "report_root": "verified",
    }
    cache._deadline = snapshot_module.time.monotonic() + 60
    check = Mock(return_value=True)
    monkeypatch.setattr(snapshot_module, "_matches_source", check)
    pending = cache._refreshing = asyncio.Event()
    kwargs = _browse_kwargs(_parsed_default_query(), limit=1)
    kwargs.pop("view")

    result = await asyncio.wait_for(cache.read_scoped(**kwargs), 2)

    assert result is not None and result["index_state"] == state
    assert result["count"] == len(result["items"]) == min(1, len(rows))
    check.assert_called_once()
    assert not pending.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["expired", "foreign", "stale"])
async def test_unusable_page_joins_the_current_scan(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    cache = RunExplorerSnapshotCache()
    cache._stored = {**_page(), "report_root": "old"}
    cache._deadline = (
        0.0 if reason == "expired" else snapshot_module.time.monotonic() + 60
    )
    if reason == "stale":
        cache._refresh_failed()
    monkeypatch.setattr(
        snapshot_module, "_matches_source", lambda _: reason != "foreign"
    )

    async def complete() -> None:
        cache._stored = {
            **_page(),
            "items": [],
            "count": 0,
            "index_state": "valid_empty",
        }
        cache._deadline = snapshot_module.time.monotonic() + 60

    pending = cache._refreshing = asyncio.Event()
    wait = AsyncMock(side_effect=complete)
    monkeypatch.setattr(pending, "wait", wait)
    kwargs = _browse_kwargs(_parsed_default_query(), limit=1)
    kwargs.pop("view")

    page = await cache.read_scoped(**kwargs)

    wait.assert_awaited_once()
    assert page is not None and page["index_state"] == "valid_empty"


@pytest.mark.asyncio
async def test_source_check_cannot_extend_the_page_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = RunExplorerSnapshotCache()
    cache._stored = {**_page(), "report_root": "verified"}
    cache._deadline = snapshot_module.time.monotonic() + 60

    def expire_during_read(_meta: object) -> bool:
        cache._deadline = 0.0
        return True

    monkeypatch.setattr(snapshot_module, "_matches_source", expire_during_read)
    assert cache.materialize() is None


@pytest.mark.asyncio
async def test_cold_browse_joins_the_publisher_without_sharing_an_exact_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = RunExplorerSnapshotCache()
    started = asyncio.Event()
    release = asyncio.Event()

    async def publish(_host: object) -> None:
        started.set()
        await release.wait()
        cache._stored = {**_page(), "items": [_row(), _row()], "count": 2}

    monkeypatch.setattr(cache, "_publish", publish)
    host = SimpleNamespace(
        _read_optional_param=HealthServerRoutingMixin._read_optional_param,
        _run_explorer_snapshot=cache,
        _send_payload_response=AsyncMock(),
    )
    query = _parsed_default_query() | {"limit": "1"}
    refresh = asyncio.create_task(cache.refresh_once(host))
    await asyncio.wait_for(started.wait(), 2)
    try:
        for key in ("run_id", "lookup_run_id"):
            args = _browse_kwargs(query | {key: "exact"}, limit=1)
            args.pop("view")
            assert await asyncio.wait_for(cache.read_scoped(**args), 1) is None
        browse = asyncio.create_task(
            routing.handle_pipeline_run_reports_list(host, None, query)
        )
        await asyncio.sleep(0)
        assert not browse.done()
    finally:
        release.set()
        await refresh
    await asyncio.wait_for(browse, 2)
    result = host._send_payload_response.await_args.args[2]
    assert result["count"] == len(result["items"]) == 1
    assert result["items"][0]["run_id"] == "kept"


@pytest.mark.asyncio
async def test_aborted_scan_wakes_waiters_and_rechecks_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = RunExplorerSnapshotCache()
    started = asyncio.Event()

    async def publish(_host: object) -> None:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(cache, "_publish", publish)
    cache._stored = {**_page(), "report_root": "different-root"}
    kwargs = _browse_kwargs(_parsed_default_query(), limit=20)
    kwargs.pop("view")
    source = Mock()
    owner = asyncio.create_task(cache.refresh_once(source))
    await asyncio.wait_for(started.wait(), 2)
    follower = asyncio.create_task(cache.refresh_once(source))
    reader = asyncio.create_task(cache.read_scoped(**kwargs))
    await asyncio.sleep(0)
    assert not follower.done() and not reader.done()
    await stop_run_explorer_snapshot(owner)
    await asyncio.wait_for(follower, 2)
    assert await asyncio.wait_for(reader, 2) is None
    assert cache._refreshing is None


@pytest.mark.asyncio
async def test_slow_publisher_yields_before_the_next_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = RunExplorerSnapshotCache()
    intervals = []
    ticks = iter((0.0, 3.0))

    async def delay(duration: float) -> None:
        intervals.append(duration)
        raise asyncio.CancelledError

    monkeypatch.setattr(
        snapshot_module, "time", SimpleNamespace(monotonic=ticks.__next__)
    )
    monkeypatch.setattr(snapshot_module, "asyncio", SimpleNamespace(sleep=delay))
    monkeypatch.setattr(cache, "refresh_once", AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await run_periodic_run_explorer_snapshot(cache, Mock(), interval_seconds=1.0)
    assert intervals == [1.0]


@pytest.mark.asyncio
async def test_scoped_request_still_scans_when_snapshot_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = Mock(return_value={"items": [], "order_by": "started_at_desc"})
    monkeypatch.setattr(routing, "list_recent_pipeline_runs", catalog)
    cache = RunExplorerSnapshotCache()
    cache._stored = _page()
    host = SimpleNamespace(
        _read_optional_param=HealthServerRoutingMixin._read_optional_param,
        _run_manifest_port=Mock(),
        _run_report_store=Mock(),
        _run_ledger_port=Mock(),
        _run_explorer_snapshot=cache,
        _send_payload_response=AsyncMock(),
    )
    query = _parsed_default_query()
    query["workflow"] = "daily"
    await routing.handle_pipeline_run_reports_list(host, None, query)
    catalog.assert_called_once()
    assert catalog.call_args.kwargs["workflow"] == "daily"


@pytest.mark.asyncio
async def test_server_start_publishes_snapshot_until_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()

    async def _hold(
        _cache: RunExplorerSnapshotCache,
        _source: object,
        *,
        interval_seconds: float = 1.0,
    ) -> None:
        del interval_seconds
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(
        "bioetl.interfaces.http.health_server.run_periodic_run_explorer_snapshot",
        _hold,
    )
    server = HealthServer(
        host="127.0.0.1",
        port=0,
        run_manifest_port=Mock(),
    )
    task: asyncio.Task[None] | None = None
    await server.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        task = server._run_explorer_refresh_task
        assert task is not None
    finally:
        await server.stop()
    assert server._run_explorer_refresh_task is None
    assert task is not None
    assert task.done()
