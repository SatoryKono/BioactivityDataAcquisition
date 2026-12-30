"""Recent launch ordering and evidence semantics across pipeline scopes."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID
from urllib.parse import parse_qs, urlsplit

import pytest

from bioetl.composition.observability_runtime import create_run_report_store
from bioetl.domain.control_plane import RunLedgerEntry, RunManifest
from bioetl.domain.types import RunID, RunType
from bioetl.interfaces.http.recent_pipeline_runs import list_recent_pipeline_runs

pytestmark = pytest.mark.unit
NOW = datetime(2026, 9, 13, tzinfo=UTC)


@pytest.fixture(autouse=True)
def healthy_report_root(monkeypatch):
    def healthy(**kwargs):
        return {
            "layout_status": "healthy",
            "source_identity_state": "aligned",
            "source_identity_status": "healthy",
        }

    for module in ("run_report_ops", "_run_explorer_snapshot"):
        monkeypatch.setattr(
            f"bioetl.interfaces.http.{module}.report_root_readiness_check", healthy
        )


def _report(root: Path, pipeline: str, index: int, *, started: str | None, mtime: int):
    run_id = str(UUID(int=index))
    path = root / "pipeline" / pipeline / run_id / "pipeline-run-report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": "pipeline_run_report_v1",
                "identity": {
                    "run_id": run_id,
                    "pipeline_name": pipeline,
                    "started_at": started,
                    "run_type": "backfill",
                    "workflow_id": "daily",
                    "status": "success",
                },
            }
        ),
        encoding="utf-8",
    )
    os.utime(path, (mtime, mtime))
    return run_id


def _manifest(index: int, pipeline="chembl_assay"):
    return RunManifest(
        manifest_id=f"manifest-{index}",
        execution_fingerprint=f"fingerprint-{index}",
        schema_version="1.0",
        created_at=NOW + timedelta(minutes=index),
        run_id=RunID(UUID(int=index)),
        run_type=RunType.BACKFILL,
        pipeline_name=pipeline,
        provider="chembl",
        entity=pipeline.split("_", 1)[1],
        launch_context={"workflow_name": "daily"},
        runtime_config={},
        resolved_config={},
    )


def _list(root, **kwargs):
    empty_catalog = Mock()
    empty_catalog.list_all.return_value = ()
    catalog = kwargs.get("manifest_port", empty_catalog)
    lookup = getattr(catalog, "get_by_run_id", None)
    if isinstance(lookup, Mock) and lookup.side_effect is None:
        lookup.side_effect = lambda run_id: next(
            (item for item in catalog.list_all() if item.run_id == run_id), None
        )
    return list_recent_pipeline_runs(
        **{
            "root": root,
            "pipeline": ".*",
            "workflow": ".*",
            "run_type": ".*",
            "selected_run_id": None,
            "limit": 10,
            "manifest_port": empty_catalog,
            "ledger_port": None,
            **kwargs,
        }
    )


@pytest.mark.parametrize("all_value", [".*", "All", "$__all", "*", None])
def test_all_ranks_start_time_before_global_limit_not_mtime(tmp_path, all_value):
    old = _report(
        tmp_path, "chembl_assay", 1, started="2026-09-10T23:00:00Z", mtime=900
    )
    new = _report(
        tmp_path, "chembl_target", 2, started="2026-09-13T00:00:00Z", mtime=100
    )
    _report(tmp_path, "chembl_assay", 3, started=None, mtime=1000)
    payload = _list(tmp_path, pipeline=all_value, limit=1)
    assert [r["run_id"] for r in payload["items"]] == [new]
    assert old != new
    assert payload["order_by"] == "started_at_desc"


def test_scope_and_selection_bind_to_row(tmp_path):
    first = _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    _report(tmp_path, "chembl_target", 2, started=NOW.isoformat(), mtime=2)
    rows = _list(tmp_path, pipeline="chembl_assay", selected_run_id=first)["items"]
    assert len(rows) == 1
    assert rows[0]["selected"] == 1
    assert rows[0]["workflow_scope"] == "daily"
    assert _list(tmp_path, workflow="different")["items"] == []
    assert _list(tmp_path, run_type="incremental")["items"] == []


def test_started_run_without_report_and_no_false_completion(tmp_path):
    _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=900)
    manifest = _manifest(2)
    manifests, ledger = Mock(), Mock()
    manifests.list_all.return_value = (manifest,)
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="started",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_started",
            occurred_at=NOW + timedelta(hours=1),
        )
    ]
    row = _list(tmp_path, manifest_port=manifests, ledger_port=ledger)["items"][0]
    assert row["run_id"] == str(manifest.run_id)
    assert row["status"] == "unfinished"
    assert row["processing_status"] == "unfinished"
    assert row["trust_status"] == "UNKNOWN"
    assert row["completed_at"] is None
    assert row["report_state"] == "REPORT MISSING"
    assert row["started_at_source"] == "run_ledger_started_event"


def test_manifest_fallback_does_not_claim_running_or_duplicate_report(tmp_path):
    manifest = _manifest(2)
    _report(tmp_path, manifest.pipeline_name, 2, started=None, mtime=1)
    manifests = Mock()
    manifests.list_all.return_value = (manifest, _manifest(3))
    rows = _list(tmp_path, manifest_port=manifests)["items"]
    assert len(rows) == 2
    assert rows[0]["status"] == "unknown"
    assert rows[0]["trust_status"] == "UNKNOWN"
    assert rows[0]["completed_at"] is None
    assert rows[1]["status"] == "success"
    assert rows[1]["processing_status"] == "success"
    assert rows[1]["trust_status"] == "Not assessed in catalog"
    assert rows[0]["overview_handoff"] == "Open"
    assert rows[1]["diagnostics_handoff"] == "Open"
    assert rows[1]["provider_handoff"] == "Open"
    assert rows[1]["quality_handoff"] == "Open"
    assert rows[1]["report_state"] == "AVAILABLE"
    assert rows[1]["started_at_source"] == "manifest_created_at_fallback"


def test_catalog_failure_is_not_valid_empty(tmp_path):
    _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    manifests = Mock()
    manifests.list_all.side_effect = RuntimeError("catalog unavailable")
    with pytest.raises(RuntimeError, match="catalog unavailable"):
        _list(tmp_path, manifest_port=manifests)


def test_broken_report_bind_preserves_diagnostic_state(tmp_path):
    payload = _list(tmp_path)
    assert payload["index_state"] == "tree_missing"
    assert payload["items"][0]["status"] == "TREE_MISSING"


def test_terminal_catalog_event_keeps_failure_without_report(tmp_path):
    _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=1)
    manifest = _manifest(2)
    manifests, ledger = Mock(), Mock()
    manifests.list_all.return_value = (manifest,)
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="failed",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_failed",
            occurred_at=NOW + timedelta(hours=1),
            status="failed",
        )
    ]
    row = _list(tmp_path, manifest_port=manifests, ledger_port=ledger)["items"][0]
    assert row["status"] == "failed"
    assert row["processing_status"] == "failed"
    assert row["trust_status"] == "UNKNOWN"
    assert row["completed_at"] == (NOW + timedelta(hours=1)).isoformat()
    assert row["report_state"] == "REPORT MISSING"


def test_absent_or_unreadable_catalog_is_an_error(tmp_path):
    _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    with pytest.raises(RuntimeError, match="not configured"):
        _list(tmp_path, manifest_port=None)
    manifests = Mock()
    manifests.list_all.side_effect = OSError("unreadable")
    with pytest.raises(RuntimeError, match="could not be read"):
        _list(tmp_path, manifest_port=manifests)


def test_start_sort_normalizes_timezones_and_is_deterministic(tmp_path):
    older = _report(
        tmp_path, "chembl_assay", 1, started="2026-09-13T02:00:00+03:00", mtime=9
    )
    newer = _report(
        tmp_path, "chembl_target", 2, started="2026-09-13T00:00:00", mtime=1
    )
    rows = _list(tmp_path)["items"]
    assert [row["run_id"] for row in rows] == [newer, older]


def test_manifest_parent_workflow_fills_unfinished_row_without_nested_alias(
    tmp_path,
):
    from dataclasses import replace

    _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=1)
    manifest = replace(
        _manifest(2),
        launch_context={},
        workflow_name="chembl_activity",
        workflow_run_id="211a104c-0054-5722-bca7-dc9ad04a1a02",
    )
    manifests, ledger = Mock(), Mock()
    manifests.list_all.return_value = (manifest,)
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="started",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_started",
            occurred_at=NOW + timedelta(hours=1),
        )
    ]
    row = _list(tmp_path, manifest_port=manifests, ledger_port=ledger)["items"][0]
    assert row["workflow_id"] == "chembl_activity"
    assert row["workflow_run_id"] == "211a104c-0054-5722-bca7-dc9ad04a1a02"
    assert row["workflow_scope"] == "chembl_activity"
    assert row["status"] == "unfinished"
    scoped = _list(
        tmp_path,
        manifest_port=manifests,
        ledger_port=ledger,
        workflow="chembl_activity",
    )["items"]
    assert [item["run_id"] for item in scoped] == [str(manifest.run_id)]


def test_report_start_wins_over_manifest_fallback_and_missing_workflow_is_explicit(
    tmp_path,
):
    from dataclasses import replace

    manifest = replace(_manifest(2), launch_context={})
    run_id = _report(tmp_path, "chembl_assay", 2, started=NOW.isoformat(), mtime=1)
    manifests = Mock()
    manifests.list_all.return_value = (
        manifest,
        replace(_manifest(3), launch_context={}),
    )
    rows = _list(tmp_path, manifest_port=manifests)["items"]
    assert rows[0]["workflow_id"] == "—"
    assert rows[0]["workflow_scope"] == "$__all"
    report = next(row for row in rows if row["run_id"] == run_id)
    assert report["started_at"] == NOW.isoformat()
    assert report["started_at_source"] == "report_identity"


@pytest.mark.parametrize(
    "updates, conflicts",
    [
        ({}, []),
        ({"workflow_id": None}, []),
        ({"run_type": None}, []),
        ({"workflow_id": "—", "run_type": None}, []),
        ({"workflow_id": "weekly"}, ["workflow_id"]),
        ({"run_type": "incremental"}, ["run_type"]),
    ],
)
def test_recent_scope_merges_before_filtering(tmp_path, updates, conflicts):
    manifest = _manifest(2)
    run_id = _report(tmp_path, "chembl_assay", 2, started=NOW.isoformat(), mtime=1)
    path = tmp_path / "pipeline" / "chembl_assay" / run_id / "pipeline-run-report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    for field, value in updates.items():
        if value is None:
            del payload["identity"][field]
        else:
            payload["identity"][field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")
    manifests = Mock()
    manifests.list_all.return_value = (manifest,)
    exact = {"workflow": "daily", "run_type": "backfill", "lookup_run_id": run_id}
    for filters in (exact, {}):
        result = _list(tmp_path, manifest_port=manifests, **filters)
        assert result["count"] == 1
        (row,) = result["items"]
        assert row["run_id"] == run_id
        assert row["workflow_id"] == row["workflow_scope"] == "daily"
        assert row["run_type"] == "backfill"
        assert row.get("scope_conflicts", []) == conflicts
        assert ("SCOPE CONFLICT" in row["report_label"]) == bool(conflicts)
        assert row["processing_status"] == "success"
    for mismatch in ({"lookup_run_id": "invalid"}, {"run_type": "incremental"}):
        miss = _list(tmp_path, manifest_port=manifests, **(exact | mismatch))
        assert miss["index_state"] == "valid_empty"
        assert miss["count"] == 0


def test_completed_report_does_not_rescan_its_ledger(tmp_path):
    manifest = _manifest(2)
    _report(tmp_path, "chembl_assay", 2, started=NOW.isoformat(), mtime=1)
    manifests, ledger = Mock(), Mock()
    manifests.list_all.return_value = (manifest,)
    row = _list(tmp_path, manifest_port=manifests, ledger_port=ledger)["items"][0]
    ledger.list_entries_by_run_id.assert_not_called()
    assert row["status"] == "success"
    assert row["started_at"] == NOW.isoformat()


@pytest.mark.asyncio
async def test_http_recent_view_passes_scope_and_bounded_limit(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bioetl.interfaces.http import _health_server_observability_routing as routing

    catalog = Mock(return_value={"items": []})
    monkeypatch.setattr(routing, "list_recent_pipeline_runs", catalog)
    host = SimpleNamespace(
        _read_optional_param=lambda query, key: query.get(key),
        _run_manifest_port=Mock(),
        _run_report_store=Mock(),
        _run_ledger_port=Mock(),
        _send_payload_response=AsyncMock(),
    )
    await routing.handle_pipeline_run_reports_list(
        host,
        None,
        {
            "view": "recent",
            "pipeline": ".*",
            "workflow": "daily",
            "run_type": "backfill",
            "run_id": "-",
            "limit": "1000",
        },
    )
    assert catalog.call_args.kwargs["limit"] == 100
    assert catalog.call_args.kwargs["workflow"] == "daily"
    assert catalog.call_args.kwargs["pipeline"] == ".*"
    assert catalog.call_args.kwargs["manifest_port"] is host._run_manifest_port
    assert catalog.call_args.kwargs["store"] is host._run_report_store
    host._send_payload_response.assert_awaited_once_with(None, 200, {"items": []})


def test_malformed_report_index_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "bioetl.interfaces.http.recent_pipeline_runs.list_pipeline_run_report_payloads",
        lambda **kw: {"index_state": "ok", "items": None},
    )
    with pytest.raises(RuntimeError, match="invalid items"):
        _list(tmp_path)


@pytest.mark.parametrize("markdown", [True, False])
def test_report_link_opens_exact_row_and_prefers_existing_markdown(tmp_path, markdown):
    from bioetl.interfaces.http.run_report_ops import load_pipeline_run_report_artifact

    run_id = _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=1)
    md_path = (
        tmp_path / "pipeline" / "chembl_target" / run_id / "pipeline-run-report.md"
    )
    if markdown:
        md_path.write_text(f"# Run {run_id}", encoding="utf-8")
    row = _list(tmp_path, selected_run_id=str(UUID(int=99)))["items"][0]
    parsed = urlsplit(row["report_url"])
    assert parsed.netloc == ""
    assert (
        parsed.path
        == "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/pipeline-run-report-artifact"
    )
    params = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    assert params["pipeline"] == "chembl_target"
    assert params["run_id"] == run_id
    assert params["format"] == (
        "pipeline_run_report_md" if markdown else "pipeline_run_report_json"
    )
    assert row["report_format"] == params["format"]
    assert row["report_label"] == "Open report"
    assert run_id in load_pipeline_run_report_artifact(
        pipeline=params["pipeline"],
        run_id=params["run_id"],
        artifact_format=params["format"],
        root=tmp_path,
    )
    (md_path if markdown else md_path.with_suffix(".json")).unlink()
    assert (
        load_pipeline_run_report_artifact(
            pipeline=params["pipeline"],
            run_id=params["run_id"],
            artifact_format=params["format"],
            root=tmp_path,
        )
        is None
    )


def test_report_link_rechecks_disappeared_file_and_rejects_unsafe_identity(tmp_path):
    from bioetl.interfaces.http.recent_pipeline_runs import _report_link

    run_id = _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=1)
    row = _list(tmp_path)["items"][0]
    Path(row["json_path"]).unlink()
    assert _report_link(row, tmp_path)["report_state"] == "REPORT MISSING"
    assert _report_link({**row, "pipeline": "../outside"}, tmp_path)["report_url"] == ""
    missing = _report_link({**row, "json_path": None}, tmp_path)
    assert run_id in missing["report_url"]
    assert missing["report_format"] is None
    assert missing["report_label"] == "REPORT MISSING"


def test_report_read_error_does_not_offer_an_unusable_link(tmp_path, monkeypatch):
    from bioetl.interfaces.http import recent_pipeline_runs as recent

    reader = Mock(side_effect=PermissionError("report unreadable"))
    monkeypatch.setattr(recent, "load_pipeline_run_report_artifact", reader)
    row = {"pipeline": "chembl_target", "run_id": str(UUID(int=1))}
    link = recent._report_link(row, tmp_path)

    reader.assert_called_once()
    assert link == {
        "report_url": "",
        "report_format": None,
        "report_label": "REPORT READ ERROR",
        "report_state": "REPORT READ ERROR",
    }


def test_exact_lookup_precedes_recent_limit_and_respects_scope(tmp_path):
    for index in range(1, 13):
        _report(
            tmp_path,
            "chembl_target",
            index,
            started=(NOW + timedelta(minutes=index)).isoformat(),
            mtime=index,
        )
    oldest = str(UUID(int=1))
    assert oldest not in [row["run_id"] for row in _list(tmp_path)["items"]]
    found = _list(tmp_path, lookup_run_id=f" {oldest} ")["items"]
    assert [row["run_id"] for row in found] == [oldest]
    assert _list(tmp_path, lookup_run_id=oldest, workflow="other")["items"] == []
    assert len(_list(tmp_path, lookup_run_id=" ")["items"]) == 10


@pytest.mark.parametrize("has_report", [True, False])
def test_exact_lookup_reads_only_matching_manifest_and_report(tmp_path, has_report):
    manifest = _manifest(2)
    _report(tmp_path, manifest.pipeline_name, 1, started=NOW.isoformat(), mtime=3)
    if has_report:
        _report(tmp_path, manifest.pipeline_name, 2, started=NOW.isoformat(), mtime=2)
    manifests, ledger = Mock(), Mock()
    manifests.list_all.side_effect = AssertionError("manifest catalog scan")
    manifests.get_by_run_id.side_effect = lambda run_id: (
        manifest if run_id == manifest.run_id else None
    )
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="started",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_started",
            occurred_at=NOW,
        )
    ]
    store = Mock(wraps=create_run_report_store())
    store.iterdir.side_effect = AssertionError("report directory scan")
    request = {
        "pipeline": manifest.pipeline_name,
        "manifest_port": manifests,
        "ledger_port": ledger,
        "store": store,
    }

    row = _list(tmp_path, lookup_run_id=str(manifest.run_id), **request)["items"][0]
    assert row["run_id"] == str(manifest.run_id)
    assert row["report_state"] == ("AVAILABLE" if has_report else "REPORT MISSING")
    assert row["processing_status"] == ("success" if has_report else "unfinished")
    if has_report:
        ledger.list_entries_by_run_id.assert_not_called()
    else:
        ledger.list_entries_by_run_id.assert_called_once_with(manifest.run_id)
    assert _list(tmp_path, lookup_run_id=str(UUID(int=9)), **request)["items"] == []
    assert (
        _list(
            tmp_path,
            lookup_run_id=str(manifest.run_id),
            run_type="incremental",
            **request,
        )["items"]
        == []
    )
    manifests.list_all.assert_not_called()
    store.iterdir.assert_not_called()
    assert all(
        Path(call.args[0]).parent.name == str(manifest.run_id)
        for call in store.read_identity_text.call_args_list
    )


def test_unscoped_exact_lookup_probes_only_target_in_each_pipeline(tmp_path):
    run_id = _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    _report(tmp_path, "chembl_target", 1, started=NOW.isoformat(), mtime=2)
    _report(tmp_path, "chembl_activity", 3, started=NOW.isoformat(), mtime=3)
    manifests = Mock()
    manifests.list_all.side_effect = AssertionError("manifest catalog scan")
    manifests.get_by_run_id.side_effect = lambda _: None
    store = Mock(wraps=create_run_report_store())

    rows = _list(tmp_path, lookup_run_id=run_id, manifest_port=manifests, store=store)[
        "items"
    ]

    assert [row["pipeline"] for row in rows] == ["chembl_target", "chembl_assay"]
    assert all(row["report_state"] == "AVAILABLE" for row in rows)
    store.iterdir.assert_called_once_with(str(tmp_path / "pipeline"))
    assert len(store.read_identity_text.call_args_list) == 2
    manifests.list_all.assert_not_called()


def test_exact_lookup_preserves_non_uuid_report_directory_names(tmp_path):
    legacy_id = "legacy_export-4"
    pipeline = "chembl_assay"
    path = tmp_path / "pipeline" / pipeline / legacy_id / "pipeline-run-report.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"schema_version": "pipeline_run_report_v1"}', encoding="utf-8")
    _report(tmp_path, pipeline, 1, started=NOW.isoformat(), mtime=1)

    rows = _list(tmp_path, lookup_run_id=legacy_id, pipeline=pipeline)["items"]

    assert [row["run_id"] for row in rows] == [legacy_id]


def test_exact_lookup_accepts_a_list_only_legacy_manifest_catalog(tmp_path):
    (tmp_path / "pipeline").mkdir()
    manifest = _manifest(2)
    legacy = Mock(spec=["list_all"])
    legacy.list_all.return_value = (_manifest(1), manifest)

    rows = _list(tmp_path, lookup_run_id=str(manifest.run_id), manifest_port=legacy)[
        "items"
    ]

    assert [row["run_id"] for row in rows] == [str(manifest.run_id)]
    assert rows[0]["report_state"] == "REPORT MISSING"
    legacy.list_all.assert_called_once_with()


def test_exact_miss_preserves_report_root_diagnostics(tmp_path, monkeypatch):
    (tmp_path / "pipeline").mkdir()
    monkeypatch.setattr(
        "bioetl.interfaces.http.run_report_ops.report_root_readiness_check",
        lambda **_: {"layout_status": "unhealthy"},
    )
    lookup = {"lookup_run_id": str(UUID(int=9)), "pipeline": "chembl_assay"}

    unhealthy = _list(tmp_path, **lookup)
    assert unhealthy["index_state"] == "layout_unhealthy"
    assert unhealthy["items"][0]["status"] == "LAYOUT_UNHEALTHY"

    _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    empty = _list(tmp_path, **lookup)
    assert empty["index_state"] == "valid_empty"
    assert empty["items"] == []


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0 s"),
        (10, "10 s"),
        (59.4, "59 s"),
        (59.6, "1 m"),
        (60, "1 m"),
        (90, "1 m 30 s"),
        (2700, "45 m"),
        (3600, "1 h"),
        (7200, "2 h"),
        (60750, "16 h 53 m"),
    ],
)
def test_format_compact_duration(seconds: float, expected: str) -> None:
    from bioetl.interfaces.http._recent_run_presentation import format_compact_duration

    assert format_compact_duration(seconds) == expected


def test_elapsed_fields_use_event_evidence_only():
    from bioetl.interfaces.http.recent_pipeline_runs import _timing_fields

    row = {
        "status": "running",
        "started_at": (NOW - timedelta(seconds=60)).isoformat(),
        "last_event_at": (NOW - timedelta(seconds=10)).isoformat(),
    }
    assert _timing_fields(row, NOW) == {
        "duration_seconds": None,
        "duration_display": None,
        "last_event_age_seconds": 10,
        "event_age_display": "10 s",
    }
    row.update(status="success", completed_at=NOW.isoformat())
    assert _timing_fields(row, NOW) == {
        "duration_seconds": 60,
        "duration_display": "1 m",
        "last_event_age_seconds": 0,
        "event_age_display": "0 s",
    }
    row.update(
        status="running",
        completed_at="invalid",
        last_event_at=(NOW + timedelta(seconds=1)).isoformat(),
    )
    assert _timing_fields(row, NOW) == {
        "duration_seconds": None,
        "duration_display": None,
        "last_event_age_seconds": None,
        "event_age_display": "UNKNOWN",
    }


@pytest.mark.parametrize("status", ["success", "failed", "shutdown"])
def test_terminal_age_uses_completion_event_not_last_seen_or_mtime(status):
    from bioetl.interfaces.http.recent_pipeline_runs import _timing_fields

    row = {
        "status": status,
        "completed_at": (NOW - timedelta(hours=2)).isoformat(),
        "last_event_at": NOW.isoformat(),
        "mtime": NOW.timestamp(),
    }
    result = _timing_fields(row, NOW)
    assert result["last_event_age_seconds"] == 7200
    assert result["event_age_display"] == "2 h"
    for invalid in ("invalid", (NOW + timedelta(seconds=1)).isoformat()):
        row["completed_at"] = invalid
        result = _timing_fields(row, NOW)
        assert result["last_event_age_seconds"] is None
        assert result["event_age_display"] == "UNKNOWN"


def test_short_run_label_preserves_full_identity_and_report_target(tmp_path):
    run_id = _report(tmp_path, "chembl_assay", 42, started=NOW.isoformat(), mtime=1)
    row = _list(tmp_path, selected_run_id=run_id)["items"][0]
    assert row["run_label"] == run_id[:4] + "…" + run_id[-4:]
    assert row["run_id"] == run_id
    assert row["selected"] == 1
    assert parse_qs(urlsplit(row["report_url"]).query)["run_id"] == [run_id]


@pytest.mark.asyncio
async def test_scoped_http_reuses_full_ordering_before_limit(tmp_path, monkeypatch):
    """Records outside the global page remain reachable, with fresh request clocks."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bioetl.interfaces.http import _health_server_observability_routing as routing
    from bioetl.interfaces.http import _run_explorer_snapshot as snapshots
    from bioetl.interfaces.http import run_report_ops

    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    for i in range(1, 26):
        _report(
            tmp_path,
            "chembl_activity" if i > 4 else "chembl_assay",
            i,
            started=(NOW + timedelta(minutes=i)).isoformat(),
            mtime=100 - i,
        )
    cache = snapshots.RunExplorerSnapshotCache()
    manifests = Mock()
    manifests.list_all.return_value = ()
    manifests.get_by_run_id.return_value = None
    host = SimpleNamespace(
        _read_optional_param=lambda query, key: query.get(key),
        _run_manifest_port=manifests,
        _run_ledger_port=None,
        _run_report_store=create_run_report_store(),
        _run_explorer_snapshot=cache,
        _send_payload_response=AsyncMock(),
    )
    await cache.refresh_once(host)
    assert {row["pipeline"] for row in cache.materialize()["items"]} == {
        "chembl_activity"
    }
    scan = Mock(side_effect=AssertionError("unexpected live scan"))
    monkeypatch.setattr(routing, "list_recent_pipeline_runs", scan)
    present = Mock(wraps=snapshots._present_page)
    monkeypatch.setattr(snapshots, "_present_page", present)
    query = {
        "view": "recent",
        "pipeline": "chembl_assay",
        "limit": "2",
        "workflow": "daily",
        "run_type": "backfill",
        "run_id": "-",
    }

    async def request():
        await routing.handle_pipeline_run_reports_list(host, None, query)

    await asyncio.gather(request(), request())
    payload = host._send_payload_response.await_args.args[2]
    assert payload["count"] == 2
    assert [row["run_id"] for row in payload["items"]] == [
        str(UUID(int=i)) for i in (4, 3)
    ]
    assert present.call_count == 2
    manifests.list_all.assert_called_once()
    payload["items"][0]["status"] = "corrupted"
    await request()
    assert (
        host._send_payload_response.await_args.args[2]["items"][0]["status"]
        == "success"
    )
    assert present.call_count == 2
    path = (
        tmp_path
        / "pipeline"
        / "chembl_assay"
        / str(UUID(int=4))
        / "pipeline-run-report.json"
    )
    path.write_bytes(path.read_bytes() + b" ")
    await request()
    assert present.call_count == 3

    # A different generation must never reuse the previous projection.
    await cache.refresh_once(host)
    await request()
    assert present.call_count == 5
    # A previously cached link must disappear if path validation later fails.
    from bioetl.interfaces.http import recent_pipeline_runs

    rejected = Mock(side_effect=ValueError("outside the configured report root"))
    for module in (run_report_ops, recent_pipeline_runs):
        monkeypatch.setattr(module, "_validated_artifact_paths", rejected)
    await request()
    row = host._send_payload_response.await_args.args[2]["items"][0]
    assert row["report_state"] == "REPORT MISSING"
    assert row["report_url"] == ""
    scan.assert_not_called()


@pytest.mark.asyncio
async def test_scoped_pages_fail_closed_and_keep_exact_lookup_live(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from bioetl.interfaces.http import _run_explorer_snapshot as snapshots
    from bioetl.interfaces.http import run_report_ops

    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    (tmp_path / "pipeline").mkdir()
    manifests = Mock()
    manifests.list_all.return_value = (_manifest(1),)
    manifests.get_by_run_id.return_value = None
    host = SimpleNamespace(
        _run_manifest_port=manifests,
        _run_ledger_port=None,
        _run_report_store=create_run_report_store(),
    )
    # Simulate a long Docker scan without changing the event loop clock.
    clock = SimpleNamespace(monotonic=Mock(return_value=100.0))
    monkeypatch.setattr(snapshots, "time", clock)
    cache = snapshots.RunExplorerSnapshotCache()
    await cache.refresh_once(host)
    scope = {
        "pipeline": "chembl_assay",
        "workflow": "daily",
        "run_type": "backfill",
        "run_id": "-",
        "lookup_run_id": None,
        "limit": 20,
    }
    page = await cache.read_scoped(**scope)
    assert page["items"][0]["report_state"] == "REPORT MISSING"
    for overrides in (
        {"lookup_run_id": str(UUID(int=1))},
        {"run_id": str(UUID(int=1))},
        {"limit": 21},
        {"workflow": "other"},
        {"run_type": "incremental"},
        {"pipeline": "chembl_activity"},
    ):
        assert await cache.read_scoped(**(scope | overrides)) is None
    with monkeypatch.context() as patch:
        patch.setattr(
            snapshots,
            "report_root_readiness_check",
            lambda **kwargs: {
                "layout_status": "healthy",
                "source_identity_status": "unhealthy",
            },
        )
        assert await cache.read_scoped(**scope) is None
    clock.monotonic.return_value = 138.0
    assert await cache.read_scoped(**scope) is not None
    clock.monotonic.return_value = 159.99
    assert await cache.read_scoped(**scope) is not None
    clock.monotonic.return_value = 160.0
    assert await cache.read_scoped(**scope) is None
    await cache.refresh_once(host)
    manifests.list_all.side_effect = OSError("catalog unavailable")
    await cache.refresh_once(host)
    assert await cache.read_scoped(**scope) is None


def test_recent_page_breaks_equal_start_ties_before_limit(tmp_path):
    # Six launches share a timestamp, including the cut between pages.
    expected = []
    for i in range(1, 25):
        pipeline = "chembl_assay" if i % 2 else "chembl_target"
        started = NOW + timedelta(minutes=(i - 1) // 6)
        run_id = _report(
            tmp_path, pipeline, i, started=started.isoformat(), mtime=100 - i
        )
        expected.append((started, pipeline, run_id))
    ordered = [row[2] for row in sorted(expected, reverse=True)]
    for _ in range(2):
        page = _list(tmp_path, limit=20)["items"]
        assert [row["run_id"] for row in page] == ordered[:20]
    outside = _list(tmp_path, limit=20, lookup_run_id=ordered[-1])["items"]
    assert [row["run_id"] for row in outside] == [ordered[-1]]


@pytest.mark.parametrize(
    ("field", "value", "label"),
    [
        ("run_id", str(UUID(int=99)), "REPORT IDENTITY MISMATCH"),
        ("pipeline_name", "chembl_target", "REPORT IDENTITY MISMATCH"),
        ("schema_version", "unsupported", "UNSUPPORTED REPORT SCHEMA"),
    ],
)
def test_recent_report_refuses_unverified_artifact_outcomes(
    tmp_path, field, value, label
):
    pipeline = "chembl_assay"
    run_id = _report(tmp_path, pipeline, 1, started=NOW.isoformat(), mtime=1)
    path = tmp_path / "pipeline" / pipeline / run_id / "pipeline-run-report.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    assert _list(tmp_path, lookup_run_id=run_id)["items"][0]["status"] == "success"
    target = original if field == "schema_version" else original["identity"]
    target[field] = value
    path.write_text(json.dumps(original), encoding="utf-8")

    row = _list(tmp_path, lookup_run_id=run_id, pipeline=pipeline)["items"][0]
    assert row["status"] == label
    assert row["processing_status"] == label
    assert row["identity_check"] in {"identity_mismatch", "unsupported_schema"}
    assert row["status_source"] == row["identity_check"]
    assert row["report_state"] == label
    assert row["started_at"] is None


def test_exact_run_without_workflow_parent_matches_selector_alias(tmp_path):
    from dataclasses import replace

    (tmp_path / "pipeline").mkdir()
    manifest = replace(_manifest(2), launch_context={}, workflow_name=None)
    catalog = Mock()
    catalog.list_all.return_value = (manifest,)
    for lookup in (None, str(manifest.run_id)):
        rows = _list(
            tmp_path,
            manifest_port=catalog,
            workflow=manifest.pipeline_name,
            pipeline=manifest.pipeline_name,
            run_type="backfill",
            lookup_run_id=lookup,
        )["items"]
        assert len(rows) == 1
        assert rows[0]["run_id"] == str(manifest.run_id)
        assert rows[0]["workflow_id"] == "—"


def test_stat_refusal_is_a_catalog_failure_not_an_empty_result(tmp_path):
    run_id = _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    store = Mock(wraps=create_run_report_store())
    store.mtime.side_effect = PermissionError("stat denied")
    with pytest.raises(
        RuntimeError, match="Run report index metadata could not be read"
    ):
        _list(tmp_path, lookup_run_id=run_id, store=store)
    store.mtime.side_effect = FileNotFoundError("run removed")
    assert (
        _list(tmp_path, lookup_run_id=run_id, store=store)["index_state"]
        == "valid_empty"
    )


def test_corrupt_report_preserves_the_independent_terminal_ledger_outcome(tmp_path):
    manifest = _manifest(1)
    pipeline = manifest.pipeline_name
    run_id = _report(tmp_path, pipeline, 1, started=NOW.isoformat(), mtime=1)
    path = tmp_path / "pipeline" / pipeline / run_id / "pipeline-run-report.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["identity"]["run_id"] = str(UUID(int=99))
    path.write_text(json.dumps(payload), encoding="utf-8")
    catalog, ledger = Mock(), Mock()
    catalog.list_all.return_value = (manifest,)
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="failed",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_failed",
            occurred_at=NOW + timedelta(hours=1),
            status="failed",
        )
    ]
    row = _list(tmp_path, manifest_port=catalog, ledger_port=ledger)["items"][0]
    assert row["status"] == "failed"
    assert row["processing_status"] == "failed"
    assert row["status_source"] == "run_ledger_terminal_event"
    assert row["report_state"] == "REPORT IDENTITY MISMATCH"
    assert row["completed_at"] == (NOW + timedelta(hours=1)).isoformat()


@pytest.mark.asyncio
@pytest.mark.usefixtures("real_to_thread")
@pytest.mark.parametrize("has_report", [True, False])
async def test_default_browse_rechecks_source_between_refreshes(
    tmp_path, monkeypatch, has_report
):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bioetl.interfaces.http import _health_server_observability_routing as routing
    from bioetl.interfaces.http import _run_explorer_snapshot as snapshots
    from bioetl.interfaces.http import run_report_ops

    (tmp_path / "pipeline").mkdir()
    if has_report:
        _report(tmp_path, "chembl_assay", 1, started=NOW.isoformat(), mtime=1)
    state = {
        "layout_status": "healthy",
        "source_identity_status": "healthy",
        "source_identity_actual": "original",
    }

    def readiness(*, root):
        assert root == tmp_path
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        return state.copy()

    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    for module in (snapshots, run_report_ops):
        monkeypatch.setattr(module, "report_root_readiness_check", readiness)
    cache = snapshots.RunExplorerSnapshotCache()
    host = SimpleNamespace(
        _read_optional_param=lambda query, key: query.get(key),
        _run_manifest_port=Mock(),
        _run_ledger_port=None,
        _run_report_store=create_run_report_store(),
        _run_explorer_snapshot=cache,
        _send_payload_response=AsyncMock(),
    )
    host._run_manifest_port.list_all.return_value = ()
    host._run_manifest_port.get_by_run_id.return_value = None
    live = Mock(wraps=routing.list_recent_pipeline_runs)
    monkeypatch.setattr(routing, "list_recent_pipeline_runs", live)

    async def browse():
        await routing.handle_pipeline_run_reports_list(host, None, {"view": "recent"})
        _, status, page = host._send_payload_response.await_args.args
        assert status == 200
        assert page["source_identity_status"] == state["source_identity_status"]
        assert page["source_identity_actual"] == state["source_identity_actual"]
        assert page["count"] == int(has_report)

    await cache.refresh_once(host)
    await browse()
    live.assert_not_called()
    state["source_identity_status"] = "unhealthy"
    await browse()
    live.assert_called_once()
    await cache.refresh_once(host)
    await browse()
    live.assert_called_once()
    state["source_identity_status"] = "healthy"
    await browse()
    assert live.call_count == 2
    await cache.refresh_once(host)
    state["source_identity_actual"] = "replacement"
    await browse()
    assert live.call_count == 3
