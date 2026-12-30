"""Exercise catalog publication without sharing evidence between launches."""

from contextvars import ContextVar
from datetime import UTC, datetime
from threading import Barrier, current_thread
from unittest.mock import Mock

import pytest

from bioetl.interfaces.http import _recent_run_presentation as presentation
from bioetl.interfaces.http import recent_pipeline_runs as recent

pytestmark = pytest.mark.unit


def _read(monkeypatch, present, *, ranked=None, lookup=None):
    rows = [
        {"pipeline": "provider_data", "run_id": str(i), "run_type": "incremental"}
        for i in range(20)
    ]
    rows.extend(
        [
            {
                "pipeline": "composite_data",
                "run_id": "22",
                "run_type": "backfill",
                "started_at": "2026-12-23T23:00:00Z",
            },
            {"pipeline": "provider_data", "run_id": "21", "run_type": "composite"},
            {"pipeline": "provider_data", "run_id": "20", "run_type": None},
        ]
    )
    monkeypatch.setattr(
        recent,
        "list_pipeline_run_report_payloads",
        Mock(return_value={"index_state": "ok", "items": rows}),
    )
    monkeypatch.setattr(recent, "_report_link", Mock(return_value={}))
    monkeypatch.setattr(recent, "apply_recent_presentation", present)
    manifests = Mock()
    manifests.list_all.return_value = ()
    manifests.get_by_run_id.return_value = None
    return recent.list_recent_pipeline_runs(
        pipeline=".*",
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        limit=20,
        manifest_port=manifests,
        ledger_port=None,
        lookup_run_id=lookup,
        ranked_rows=ranked,
        now=datetime(2026, 12, 24, tzinfo=UTC),
    )


def test_background_scan_joins_workers_and_keeps_ranking(monkeypatch):
    origin = current_thread()
    context = ContextVar("publication", default="other")
    context.set("snapshot")
    rendezvous = Barrier(3, timeout=3)
    first = {"9", "8", "7"}
    seen = {}

    def fill(row, *_):
        identity = row["run_id"]
        assert context.get() == "snapshot"
        if current_thread() is not origin:
            context.set("inside")
        if identity in first:
            rendezvous.wait()
        seen[identity] = current_thread()
        row["result"] = identity

    ranked = []
    actual = _read(monkeypatch, fill, ranked=ranked)
    assert actual["count"] == 20
    assert len(ranked) == 23
    assert all("result" not in raw for raw in ranked)
    assert [row["result"] for row in actual["items"]] == [
        raw["run_id"] for raw in ranked[:20]
    ]
    assert {key for key, thread in seen.items() if thread is origin} == {
        "22",
        "21",
        "20",
    }
    workers = set(seen.values()) - {origin}
    assert len(workers) == 3
    assert all(not thread.is_alive() for thread in workers)


def test_row_failure_joins_other_readers_and_propagates(monkeypatch):
    workers = set()
    barrier = Barrier(3, timeout=3)

    def fail(row, *_):
        workers.add(current_thread())
        if row["run_id"] in {"9", "8", "7"}:
            barrier.wait()
        if row["run_id"] == "9":
            raise OSError("unreadable")

    with pytest.raises(OSError, match="unreadable"):
        _read(monkeypatch, fail, ranked=[])
    assert all(not worker.is_alive() for worker in workers)


@pytest.mark.parametrize("lookup", [None, "8"])
def test_direct_requests_keep_callers_thread(monkeypatch, lookup):
    caller = current_thread()

    def check(row, *_):
        assert current_thread() is caller
        row["result"] = row["run_id"]

    page = _read(monkeypatch, check, lookup=lookup)
    assert len(page["items"]) == (20 if lookup is None else 1)
    assert all(row["result"] == row["run_id"] for row in page["items"])


@pytest.mark.parametrize("lookup", ["8", "no-match"])
def test_fewer_than_two_rows_need_no_pool(monkeypatch, lookup):
    def unexpected_pool(**_):
        pytest.fail("A short page has no parallel work")

    monkeypatch.setattr(presentation, "ThreadPoolExecutor", unexpected_pool)
    page = _read(monkeypatch, Mock(), lookup=lookup, ranked=[])
    assert page["count"] == int(lookup == "8")
