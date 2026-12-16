"""Selector availability, scan sharing, and freshness regressions."""

from __future__ import annotations

import asyncio
from threading import Event
from unittest.mock import AsyncMock, MagicMock

import pytest

from bioetl.interfaces.http import _health_server_routing_support as routing
from bioetl.interfaces.http import _selector_catalog as catalog_module
from bioetl.interfaces.http._selector_catalog import SelectorCatalog
from bioetl.interfaces.http.health_server import HealthServer

pytestmark = pytest.mark.unit


@pytest.fixture
def real_to_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep worker offload for tests that block a loader on a threading event."""
    original = getattr(
        asyncio.to_thread, "_bioetl_original_to_thread", asyncio.to_thread
    )
    monkeypatch.setattr(asyncio, "to_thread", original)


@pytest.mark.asyncio
async def test_opt_in_reuses_projection_and_status_does_not_refresh(monkeypatch):
    host = HealthServer()
    host._send_payload_response = AsyncMock()
    loader = AsyncMock(return_value={"items": [{"text": "assay", "value": "assay"}]})
    monkeypatch.setattr(routing, "_filter_options_payload", loader)
    query = {"dimension": "workflow", "response_shape": "options", "allow_stale": "1"}
    await asyncio.gather(
        *(
            routing.handle_control_plane_filter_options(host, None, query)
            for _ in range(20)
        )
    )
    assert loader.await_count == 1
    assert all(
        call.args[1] == 200 for call in host._send_payload_response.call_args_list
    )
    await routing.handle_control_plane_filter_options(
        host, None, {**query, "status_only": "1"}
    )
    assert host._send_payload_response.call_args.args[2]["catalog"]["state"] == "fresh"
    assert loader.await_count == 1
    await routing.handle_control_plane_filter_options(
        host, None, {**query, "allow_stale": "0"}
    )
    assert loader.await_count == 2


@pytest.mark.asyncio
async def test_report_index_scan_is_shared_scoped_and_expires_without_caching_errors(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(catalog_module, "monotonic", lambda: clock[0])
    catalog = SelectorCatalog()
    loader = MagicMock(return_value=[])
    scopes = {"pipeline": ("chembl_activity",), "workflow": ("workflow_a",)}
    await asyncio.gather(*(catalog.read_reports(scopes, loader) for _ in range(8)))
    loader.assert_called_once_with({"pipeline": ("chembl_activity",)})
    await catalog.read_reports({**scopes, "workflow": ("workflow_b",)}, loader)
    assert loader.call_count == 1
    await catalog.read_reports({"pipeline": ("chembl_assay",)}, loader)
    assert loader.call_count == 2
    await catalog.read_reports(scopes, loader)
    assert loader.call_count == 2
    clock[0] = 5.0
    loader.side_effect = OSError("unreadable report index")
    with pytest.raises(OSError, match="unreadable report index"):
        await catalog.read_reports({"pipeline": ("chembl_assay",)}, loader)
    loader.side_effect = None
    assert await catalog.read_reports({"pipeline": ("chembl_assay",)}, loader) == []
    assert loader.call_count == 4


@pytest.mark.usefixtures("real_to_thread")
@pytest.mark.asyncio
async def test_report_index_scan_survives_cancelled_waiter():
    catalog = SelectorCatalog()
    started, release = Event(), Event()

    def load(scopes):
        started.set()
        assert release.wait(5)
        return []

    loader = MagicMock(side_effect=load)
    first = asyncio.create_task(catalog.read_reports({}, loader))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(catalog.read_reports({}, loader))
        await asyncio.sleep(0)
        release.set()
        assert await second == []
        loader.assert_called_once()
    finally:
        release.set()


@pytest.mark.usefixtures("real_to_thread")
@pytest.mark.asyncio
async def test_concurrent_readers_share_scan_and_cancelled_waiter_does_not_cancel_it():
    catalog = SelectorCatalog()
    started, release = Event(), Event()
    manifests = MagicMock()

    def read():
        started.set()
        assert release.wait(5)
        return ()

    manifests.list_all.side_effect = read
    first = asyncio.create_task(catalog.read(manifests, None))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        others = [asyncio.create_task(catalog.read(manifests, None)) for _ in range(8)]
        await asyncio.sleep(0)
        release.set()
        assert await asyncio.gather(*others) == [((), ())] * 8
        manifests.list_all.assert_called_once()
    finally:
        release.set()


@pytest.mark.asyncio
async def test_snapshot_expires_and_refresh_errors_do_not_serve_stale_catalog(
    monkeypatch,
):
    clock = [0.0]
    monkeypatch.setattr(catalog_module, "monotonic", lambda: clock[0])
    manifests = MagicMock()
    manifests.list_all.side_effect = [(), OSError("unreadable catalog"), ()]
    catalog = SelectorCatalog()
    assert await catalog.read(manifests, None) == ((), ())
    clock[0] = 4.0
    assert await catalog.read(manifests, None) == ((), ())
    manifests.list_all.assert_called_once()
    clock[0] = 5.0
    with pytest.raises(OSError, match="unreadable catalog"):
        await catalog.read(manifests, None)
    assert await catalog.read(manifests, None) == ((), ())
    assert manifests.list_all.call_count == 3


@pytest.mark.usefixtures("real_to_thread")
@pytest.mark.asyncio
async def test_failed_scan_drains_sibling_before_retry():
    catalog = SelectorCatalog()
    started, release = Event(), Event()
    manifests, workflows = MagicMock(), MagicMock()
    manifests.list_all.side_effect = ValueError("corrupt manifest")

    def read_workflows():
        started.set()
        assert release.wait(5)
        return ()

    workflows.list_all.side_effect = read_workflows
    first = asyncio.create_task(catalog.read(manifests, workflows))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        second = asyncio.create_task(catalog.read(manifests, workflows))
        await asyncio.sleep(0)
        assert not first.done()
        release.set()
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(result, ValueError) for result in results)
        manifests.list_all.assert_called_once()
        workflows.list_all.assert_called_once()
    finally:
        release.set()


@pytest.mark.asyncio
async def test_filter_options_remain_available_with_all_forensic_slots_occupied(
    monkeypatch,
):
    host = HealthServer()
    host._send_payload_response = AsyncMock()
    monkeypatch.setattr(
        routing, "_filter_options_payload", AsyncMock(return_value={"items": []})
    )
    for _ in range(4):
        await host._forensic_endpoint_limiter.acquire()
    await asyncio.wait_for(
        routing.handle_control_plane_filter_options(host, None, {}), 1
    )
    host._send_payload_response.assert_awaited_once_with(None, 200, {"items": []})
    assert host._forensic_endpoint_limiter.locked()
    assert not host._selector_endpoint_limiter.locked()


@pytest.mark.asyncio
async def test_selector_waits_for_short_navigation_burst_instead_of_rejecting(
    monkeypatch,
):
    host = HealthServer()
    host._selector_endpoint_limiter = asyncio.Semaphore(1)
    host._send_payload_response = AsyncMock()
    monkeypatch.setattr(
        routing, "_filter_options_payload", AsyncMock(return_value={"items": []})
    )
    await host._selector_endpoint_limiter.acquire()
    pending = asyncio.create_task(
        routing.handle_control_plane_filter_options(host, None, {})
    )
    try:
        # Longer than the forensic 250 ms admission limit, within selector budget.
        await asyncio.sleep(0.35)
        assert not pending.done()
    finally:
        host._selector_endpoint_limiter.release()
        await asyncio.wait_for(pending, 1)
    host._send_payload_response.assert_awaited_once_with(None, 200, {"items": []})


@pytest.mark.asyncio
async def test_selector_timeout_retains_slot_until_operation_finishes(monkeypatch):
    host = HealthServer()
    host._selector_endpoint_limiter = asyncio.Semaphore(1)
    host._send_payload_response = AsyncMock()
    release = asyncio.Event()

    async def blocked(*args, **_kwargs):
        await release.wait()
        return {"items": []}

    monkeypatch.setattr(routing, "_filter_options_payload", blocked)

    monkeypatch.setattr(routing, "_FILTER_OPTIONS_TIMEOUT_SECONDS", 0.01)
    try:
        await routing.handle_control_plane_filter_options(host, None, {})
        assert host._send_payload_response.call_args.args[1] == 504
        assert host._selector_endpoint_limiter.locked()
    finally:
        release.set()
    await asyncio.wait_for(host._selector_endpoint_limiter.acquire(), 1)
    host._selector_endpoint_limiter.release()


@pytest.mark.asyncio
<<<<<<< HEAD
@pytest.mark.parametrize(
    ("pipeline", "run_id", "expected_pipeline"),
    [
        (
            "chembl_publication",
            "d9d95353-b3e0-5ff7-b55f-08eca2633ead",
            "chembl_publication",
        ),
        (".*", "-", "All"),
    ],
)
async def test_selector_context_admission_failure_returns_opt_in_snapshot(
    monkeypatch, pipeline, run_id, expected_pipeline
):
    host = HealthServer()
    host._selector_endpoint_limiter = asyncio.Semaphore(0)
    host._send_payload_response = AsyncMock()
    monkeypatch.setattr(routing, "SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS", 0.01)
    query = {"pipeline": pipeline, "run_id": run_id}

    await routing.handle_control_plane_selector_context(host, None, query)
    _, status, body = host._send_payload_response.await_args.args
    assert status == 503
    assert body["reason"] == "capacity_exhausted"

    await routing.handle_control_plane_selector_context(
        host, None, {**query, "dashboard_snapshot": "1"}
    )
    _, status, body = host._send_payload_response.await_args.args
    assert status == 200
    assert body == {
        "state": "unavailable",
        "reason": "capacity_exhausted",
        "selected": {},
        "requested": {"pipeline": expected_pipeline, "run_id": run_id},
    }


@pytest.mark.asyncio
async def test_matching_contexts_share_admission_before_the_queue_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = HealthServer()
    host._selector_endpoint_limiter = asyncio.Semaphore(1)
    host._send_payload_response = AsyncMock()
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []
    run_id = "d9d95353-b3e0-5ff7-b55f-08eca2633ead"
    params = {"pipeline": "chembl_publication", "run_id": run_id}
    expected = {"selected": params}
    monkeypatch.setattr(routing, "SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS", 0.02)

    async def load(_host, query):
        calls.append(query["run_id"])
        entered.set()
        await release.wait()
        return expected

    monkeypatch.setattr(routing, "_selector_context_bounded_payload", load)

    async def request(query):
        writer = object()
        await routing.handle_control_plane_selector_context(host, writer, query)
        return next(
            call.args[1:]
            for call in host._send_payload_response.await_args_list
            if call.args[0] is writer
        )

    first = asyncio.create_task(request(params))
    followers = []
    try:
        await asyncio.wait_for(entered.wait(), 1)
        followers = [
            asyncio.create_task(request({**params, "dashboard_snapshot": "1"}))
            for _ in range(3)
        ]
        status, error = await request({**params, "run_id": "-"})
        assert status == 503
        assert error["reason"] == "capacity_exhausted"
        assert not any(task.done() for task in followers)
        assert calls == [run_id]
    finally:
        release.set()
        results = await asyncio.gather(first, *followers)
    assert results == [(200, expected)] * 4
    assert await request(params) == (200, expected)
    assert calls == [run_id, run_id]


@pytest.mark.asyncio
async def test_context_cancelled_waiter_leaves_its_shared_operation_running() -> None:
    catalog = SelectorCatalog()
    entered = asyncio.Event()
    release = asyncio.Event()
    loader = AsyncMock()

    async def load():
        entered.set()
        await release.wait()
        return {"requested": {"run_id": "-"}}

    loader.side_effect = load
    params = {"run_id": "-"}
    first = asyncio.create_task(catalog.read_context(params, loader))
    await asyncio.wait_for(entered.wait(), 1)
    second = asyncio.create_task(catalog.read_context(params, loader))
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await second == {"requested": {"run_id": "-"}}
    loader.assert_awaited_once()


@pytest.mark.asyncio
async def test_context_close_cancels_pending_operation_and_rejects_new_requests() -> (
    None
):
    catalog = SelectorCatalog()
    entered = asyncio.Event()

    async def load():
        entered.set()
        await asyncio.Event().wait()
        return {}

    pending = asyncio.create_task(catalog.read_context({}, load))
    await asyncio.wait_for(entered.wait(), 1)
    await catalog.close()
    with pytest.raises(asyncio.CancelledError):
        await pending
    with pytest.raises(routing.ForensicEndpointUnavailable) as error:
        await catalog.read_context({}, load)
    assert error.value.reason == "shutting_down"


@pytest.mark.asyncio
||||||| 154b9d19d80
@pytest.mark.parametrize(
    ("pipeline", "run_id", "expected_pipeline"),
    [
        (
            "chembl_publication",
            "d9d95353-b3e0-5ff7-b55f-08eca2633ead",
            "chembl_publication",
        ),
        (".*", "-", "All"),
    ],
)
async def test_selector_context_admission_failure_returns_opt_in_snapshot(
    monkeypatch, pipeline, run_id, expected_pipeline
):
    host = HealthServer()
    host._selector_endpoint_limiter = asyncio.Semaphore(0)
    host._send_payload_response = AsyncMock()
    monkeypatch.setattr(routing, "SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS", 0.01)
    query = {"pipeline": pipeline, "run_id": run_id}

    await routing.handle_control_plane_selector_context(host, None, query)
    _, status, body = host._send_payload_response.await_args.args
    assert status == 503
    assert body["reason"] == "capacity_exhausted"

    await routing.handle_control_plane_selector_context(
        host, None, {**query, "dashboard_snapshot": "1"}
    )
    _, status, body = host._send_payload_response.await_args.args
    assert status == 200
    assert body == {
        "state": "unavailable",
        "reason": "capacity_exhausted",
        "selected": {},
        "requested": {"pipeline": expected_pipeline, "run_id": run_id},
    }


@pytest.mark.asyncio
=======
>>>>>>> origin/main
async def test_catalog_reads_emit_request_bound_stages():
    """Manifest, workflow, and report catalog reads report request-bound stages."""
    from bioetl.application.observability.control_plane_evidence.timing import (
        observe_evidence_stages,
    )

    stages: list[str] = []
    manifests = MagicMock()
    manifests.list_all.return_value = ()
    workflows = MagicMock()
    workflows.list_all.return_value = ()
    catalog = SelectorCatalog()
    with observe_evidence_stages(lambda name, _elapsed: stages.append(name)):
        await catalog.read(manifests, workflows)
        await catalog.read_reports({"pipeline": ()}, lambda scopes: [])
    assert "selector_manifest_catalog" in stages
    assert "selector_workflow_catalog" in stages
    assert "selector_report_catalog" in stages


@pytest.mark.asyncio
async def test_catalog_stage_observed_on_read_failure():
    """A failing catalog read still closes its request-bound stage."""
    from bioetl.application.observability.control_plane_evidence.timing import (
        observe_evidence_stages,
    )

    stages: list[str] = []
    manifests = MagicMock()
    manifests.list_all.side_effect = OSError("disk gone")
    catalog = SelectorCatalog()
    with observe_evidence_stages(lambda name, _elapsed: stages.append(name)):
        with pytest.raises(OSError, match="disk gone"):
            await catalog.read(manifests, None)
    assert "selector_manifest_catalog" in stages
    assert "selector_workflow_catalog" not in stages
    assert "selector_report_catalog" not in stages
