"""Regression tests for Grafana Audit 22.12.2026 Stream 1 (#15134, #15136, #15137)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
import yaml

from bioetl.application.services.run_reports.query import (
    has_pipeline_reports,
    scan_pipeline_reports,
)
from bioetl.domain.control_plane import RunCodeProvenance, RunManifest
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.storage.run_report_store_adapter import (
    FileRunReportStoreAdapter,
)
from bioetl.interfaces.http._run_explorer_snapshot import (
    RunExplorerSnapshotCache,
    _ScopedPages,
)
from bioetl.interfaces.http.control_plane_selector_context import (
    build_selector_filter_options_payload,
)
from bioetl.interfaces.http.recent_pipeline_runs import list_recent_pipeline_runs
from bioetl.interfaces.http.run_report_ops import list_pipeline_run_report_payloads

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
NATIVE = ROOT / "grafana/dashboards/bioetl-run-explorer-v1.json"
ADAPTIVE = ROOT / "grafana/dashboards-adaptive/bioetl-run-explorer-v1.json"
CATALOG = ROOT / "docs/03-guides/dashboards/contracts/run-explorer-http-catalog.yaml"
PIPELINE = "chembl_assay"
RUN_A = str(UUID(int=101))
RUN_B = str(UUID(int=102))
RUN_DAILY = str(UUID(int=103))
NOW = datetime(2026, 12, 22, 8, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _healthy_report_root(monkeypatch: pytest.MonkeyPatch) -> None:
    def _healthy(**_kwargs: object) -> dict[str, object]:
        return {
            "layout_status": "healthy",
            "source_identity_state": "aligned",
            "source_identity_status": "healthy",
            "source_identity_actual": "checkout-a",
        }

    for module in ("run_report_ops", "_run_explorer_snapshot"):
        monkeypatch.setattr(
            f"bioetl.interfaces.http.{module}.report_root_readiness_check",
            _healthy,
        )


def _manifest(
    run_id_str: str,
    *,
    pipeline: str = PIPELINE,
    workflow_name: str | None = None,
    run_type: RunType = RunType.BACKFILL,
) -> RunManifest:
    launch_context: dict[str, object] = {}
    if workflow_name is not None:
        launch_context["workflow_name"] = workflow_name
    return RunManifest(
        manifest_id=f"manifest-{run_id_str}",
        execution_fingerprint=f"fp-{run_id_str}",
        schema_version="1.0",
        created_at=NOW,
        run_id=RunID(UUID(run_id_str)),
        run_type=run_type,
        pipeline_name=pipeline,
        provider="chembl",
        entity="assay",
        launch_context=launch_context,
        runtime_config={},
        resolved_config={},
        code_provenance=RunCodeProvenance(),
    )


def _catalog(*manifests: RunManifest) -> Mock:
    port = Mock()
    port.list_all.return_value = tuple(manifests)
    by_id = {m.run_id: m for m in manifests}
    port.get_by_run_id.side_effect = lambda run_id: by_id.get(run_id)
    return port


def _write_report(
    root: Path,
    run_id: str,
    *,
    pipeline: str = PIPELINE,
    status: str = "success",
    workflow_id: str | None = None,
) -> Path:
    path = root / "pipeline" / pipeline / run_id / "pipeline-run-report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    identity: dict[str, object] = {
        "run_id": run_id,
        "pipeline_name": pipeline,
        "status": status,
        "started_at": "2026-12-22T08:00:00Z",
        "completed_at": "2026-12-22T08:05:00Z",
        "run_type": "backfill",
    }
    if workflow_id is not None:
        identity["workflow_id"] = workflow_id
    path.write_text(
        json.dumps({"schema_version": "pipeline_run_report_v1", "identity": identity}),
        encoding="utf-8",
    )
    return path


def _panel_3010(dashboard: Path) -> dict[str, object]:
    payload = json.loads(dashboard.read_text(encoding="utf-8"))
    return next(item for item in payload["panels"] if item.get("id") == 3010)


def _jsonata(expression: str, payload: dict[str, object]) -> object:
    module = os.environ.get("JSONATA_MODULE")
    if not module:
        pytest.skip("Set JSONATA_MODULE to execute Panel 3010 JSONata projection")
    script = (
        "const fs=require('fs'); const jsonata=require(process.env.JSONATA_MODULE);"
        "const data=JSON.parse(fs.readFileSync(0,'utf8'));"
        "jsonata(data.expression).evaluate(data.payload).then("
        "result=>process.stdout.write(JSON.stringify(result)));"
    )
    completed = subprocess.run(
        ["node", "-e", script],
        input=json.dumps({"expression": expression, "payload": payload}),
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "JSONATA_MODULE": module},
    )
    return json.loads(completed.stdout)


# ---------------------------------------------------------------------------
# Issue #15134 (N02): parentless run preserved when selecting fallback workflow
# ---------------------------------------------------------------------------


def test_parentless_run_preserved_for_fallback_workflow_direct_lookup_and_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "pipeline").mkdir()
    monkeypatch.setattr(
        "bioetl.interfaces.http.run_report_ops._effective_root",
        lambda _root=None: tmp_path,
    )
    parentless = _manifest(RUN_A, workflow_name=None)
    declared = _manifest(RUN_DAILY, workflow_name="daily")
    port = _catalog(parentless, declared)

    options_payload = build_selector_filter_options_payload(
        manifests=(parentless, declared),
        ledger_port=None,
        dimension="workflow",
        response_shape="options",
        requested_pipeline=PIPELINE,
    )
    offered_workflows = [item["value"] for item in options_payload["items"]]
    assert PIPELINE in offered_workflows
    assert "daily" in offered_workflows

    all_rows: list[dict[str, object]] = []
    all_payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type="backfill",
        selected_run_id=None,
        limit=20,
        manifest_port=port,
        ledger_port=None,
        root=tmp_path,
        now=NOW,
        ranked_rows=all_rows,
    )
    assert {row["run_id"] for row in all_payload["items"]} == {RUN_A, RUN_DAILY}

    for wf_filter in (PIPELINE, f"workflow_{PIPELINE}"):
        direct = list_recent_pipeline_runs(
            pipeline=PIPELINE,
            workflow=wf_filter,
            run_type="backfill",
            selected_run_id=None,
            limit=20,
            manifest_port=port,
            ledger_port=None,
            root=tmp_path,
            now=NOW,
        )
        assert [row["run_id"] for row in direct["items"]] == [RUN_A]
        assert direct["items"][0]["workflow_id"] == "—"
        assert direct["items"][0]["workflow_scope"] == "$__all"

        exact = list_recent_pipeline_runs(
            pipeline=PIPELINE,
            workflow=wf_filter,
            run_type="backfill",
            selected_run_id=RUN_A,
            lookup_run_id=RUN_A,
            limit=20,
            manifest_port=port,
            ledger_port=None,
            root=tmp_path,
            now=NOW,
        )
        assert [row["run_id"] for row in exact["items"]] == [RUN_A]
        assert exact["items"][0]["workflow_id"] == "—"
        assert exact["items"][0]["workflow_scope"] == "$__all"

        scoped = _ScopedPages(all_rows, all_payload, port, None)
        snap = scoped.read((PIPELINE,), (wf_filter,), ("backfill",), 20)
        assert snap is not None
        assert [row["run_id"] for row in snap["items"]] == [RUN_A]
        assert snap["items"][0]["workflow_id"] == "—"
        assert snap["items"][0]["workflow_scope"] == "$__all"

    daily_only = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow="daily",
        run_type="backfill",
        selected_run_id=None,
        limit=20,
        manifest_port=port,
        ledger_port=None,
        root=tmp_path,
        now=NOW,
    )
    assert [row["run_id"] for row in daily_only["items"]] == [RUN_DAILY]


# ---------------------------------------------------------------------------
# Issue #15136 (N03): distinguish mtime/stat read errors from VALID EMPTY
# ---------------------------------------------------------------------------


class _FaultyMtimeStore(FileRunReportStoreAdapter):
    def __init__(self, fail_for: dict[str, Exception]) -> None:
        self._fail_for = fail_for
        self.mtime_calls: list[str] = []

    def mtime(self, location: str) -> float:
        self.mtime_calls.append(location)
        for token, exc in self._fail_for.items():
            if token in location:
                raise exc
        return super().mtime(location)


def test_exact_lookup_and_has_reports_skip_mtime_even_when_mtime_raises(
    tmp_path: Path,
) -> None:
    _write_report(tmp_path, RUN_A)
    store = _FaultyMtimeStore({RUN_A: PermissionError("stat denied")})

    assert has_pipeline_reports(pipeline_name=PIPELINE, root=tmp_path, store=store)
    assert store.mtime_calls == []

    payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        lookup_run_id=RUN_A,
        limit=20,
        manifest_port=_catalog(),
        ledger_port=None,
        root=tmp_path,
        now=NOW,
        store=store,
    )
    assert payload["index_state"] == "ok"
    assert [row["run_id"] for row in payload["items"]] == [RUN_A]
    assert store.mtime_calls == []


def test_browse_mtime_permission_error_vs_partial_vs_vanished_vs_empty(
    tmp_path: Path,
) -> None:
    (tmp_path / "pipeline").mkdir()
    empty_payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        limit=20,
        manifest_port=_catalog(),
        ledger_port=None,
        root=tmp_path,
        now=NOW,
    )
    assert empty_payload["index_state"] == "valid_empty"
    assert empty_payload["index_read_errors"] == 0
    assert empty_payload["items"] == []

    _write_report(tmp_path, RUN_A)
    total_err_store = _FaultyMtimeStore({RUN_A: PermissionError("stat denied")})
    total_payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        limit=20,
        manifest_port=_catalog(),
        ledger_port=None,
        root=tmp_path,
        now=NOW,
        store=total_err_store,
    )
    assert total_payload["index_state"] == "read_error"
    assert total_payload["index_read_errors"] == 1
    assert total_payload["count"] == 0
    assert len(total_payload["items"]) == 1
    diag = total_payload["items"][0]
    assert diag["row_kind"] == "diagnostic"
    assert diag["status"] == "INDEX_READ_ERROR"
    assert str(tmp_path) not in str(total_payload["index_state_message"])
    assert tmp_path.as_posix() not in str(total_payload["index_state_message"])
    assert ".json" not in str(total_payload["index_state_message"])
    assert str(tmp_path) not in json.dumps(diag)

    vanished_store = _FaultyMtimeStore({RUN_A: FileNotFoundError("vanished")})
    vanished_scan = scan_pipeline_reports(
        pipeline_name=PIPELINE, root=tmp_path, store=vanished_store
    )
    assert vanished_scan.entries == []
    assert vanished_scan.read_error_count == 0
    vanished_payload = list_pipeline_run_report_payloads(
        pipeline_name=PIPELINE, root=tmp_path, store=vanished_store
    )
    assert vanished_payload["index_state"] == "valid_empty"
    assert vanished_payload["index_read_errors"] == 0

    _write_report(tmp_path, RUN_B)
    partial_store = _FaultyMtimeStore({RUN_A: PermissionError("stat denied")})
    partial_payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        limit=20,
        manifest_port=_catalog(),
        ledger_port=None,
        root=tmp_path,
        now=NOW,
        store=partial_store,
    )
    assert partial_payload["index_state"] == "partial_read_error"
    assert partial_payload["index_read_errors"] == 1
    assert [row["run_id"] for row in partial_payload["items"]] == [RUN_B]
    assert str(tmp_path) not in str(partial_payload["index_state_message"])
    assert tmp_path.as_posix() not in str(partial_payload["index_state_message"])


# ---------------------------------------------------------------------------
# Issue #15137 (N04): surface source_identity_status=unhealthy on found + miss
# and invalidate snapshot immediately on drift and recovery
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("identity_status", ["healthy", "unhealthy"])
@pytest.mark.parametrize(
    ("lookup_run_id", "expected_state", "expected_ids"),
    [
        (RUN_A, "ok", [RUN_A]),
        (RUN_B, "valid_empty", []),
    ],
)
def test_source_identity_status_matrix_found_and_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    identity_status: str,
    lookup_run_id: str,
    expected_state: str,
    expected_ids: list[str],
) -> None:
    _write_report(tmp_path, RUN_A)
    monkeypatch.setattr(
        "bioetl.interfaces.http.run_report_ops.report_root_readiness_check",
        lambda **_: {
            "layout_status": "healthy",
            "source_identity_status": identity_status,
            "source_identity_actual": f"rev-{identity_status}",
            "source_identity_message": "Source mismatch"
            if identity_status == "unhealthy"
            else "Source verified",
        },
    )
    payload = list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        lookup_run_id=lookup_run_id,
        limit=20,
        manifest_port=_catalog(),
        ledger_port=None,
        root=tmp_path,
        now=NOW,
    )
    assert payload["marker_status"] == "healthy"
    assert payload["source_identity_status"] == identity_status
    assert payload["index_state"] == expected_state
    assert [row["run_id"] for row in payload["items"]] == expected_ids
    if expected_ids:
        assert payload["items"][0]["report_state"] == "AVAILABLE"
        assert payload["items"][0]["report_label"] == "Open report"
        assert "pipeline-run-report-artifact" in str(payload["items"][0]["report_url"])


def test_snapshot_cache_invalidates_immediately_on_identity_drift_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_report(tmp_path, RUN_A)
    state = {
        "layout_status": "healthy",
        "source_identity_status": "healthy",
        "source_identity_actual": "checkout-a",
    }
    monkeypatch.setattr(
        "bioetl.interfaces.http.run_report_ops._effective_root",
        lambda _root=None: tmp_path,
    )
    for module in ("run_report_ops", "_run_explorer_snapshot"):
        monkeypatch.setattr(
            f"bioetl.interfaces.http.{module}.report_root_readiness_check",
            lambda **_: dict(state),
        )
    source = SimpleNamespace(
        _run_manifest_port=_catalog(),
        _run_ledger_port=None,
        _run_report_store=FileRunReportStoreAdapter(),
        _evidence_location_resolver=None,
        _runtime_source_id=None,
    )
    cache = RunExplorerSnapshotCache()
    asyncio.run(cache.refresh_once(source))
    first = cache.materialize(now=NOW)
    assert first is not None
    assert first["source_identity_status"] == "healthy"

    # Drift healthy -> unhealthy invalidates cached snapshot immediately.
    state["source_identity_status"] = "unhealthy"
    state["source_identity_actual"] = "checkout-b"
    assert cache.materialize(now=NOW) is None

    # Refresh stores unhealthy warning; recovery unhealthy -> healthy clears it immediately.
    asyncio.run(cache.refresh_once(source))
    degraded = cache.materialize(now=NOW)
    assert degraded is not None
    assert degraded["source_identity_status"] == "unhealthy"
    state["source_identity_status"] = "healthy"
    state["source_identity_actual"] = "checkout-a"
    assert cache.materialize(now=NOW) is None


# ---------------------------------------------------------------------------
# Panel 3010 Native + Adaptive contract & optional JSONata projection check
# ---------------------------------------------------------------------------


def test_panel_3010_native_and_adaptive_ship_stream1_contracts() -> None:
    catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    panel_spec = next(p for p in catalog["panels"] if p.get("id") == 3010)
    expected_selector = panel_spec["root_selector"]
    for dashboard in (NATIVE, ADAPTIVE):
        panel = _panel_3010(dashboard)
        selector = str(panel["targets"][0]["root_selector"])
        assert selector == expected_selector
        for token in (
            'index_state = "read_error"',
            "INDEX_READ_ERROR",
            'index_state = "partial_read_error"',
            'source_identity_status = "unhealthy"',
            "UNVERIFIED SOURCE · VALID EMPTY",
            "IDENTITY_UNHEALTHY",
            "UNVERIFIED SOURCE · ",
            "SOURCE IDENTITY MISMATCH · ",
        ):
            assert token in selector, f"{token!r} missing in {dashboard.name}"

        overrides = panel["fieldConfig"]["overrides"]
        overview_override = next(
            ov for ov in overrides if ov.get("matcher", {}).get("options") == "Overview"
        )
        mappings_prop = next(
            p for p in overview_override["properties"] if p.get("id") == "mappings"
        )
        value_map = mappings_prop["value"][0]["options"]
        assert value_map["INDEX_READ_ERROR"]["color"] == "red"


def test_panel_3010_jsonata_projection_for_stream1_states() -> None:
    selector = str(_panel_3010(NATIVE)["targets"][0]["root_selector"])
    assert selector == str(_panel_3010(ADAPTIVE)["targets"][0]["root_selector"])

    read_err = _jsonata(
        selector,
        {
            "index_state": "read_error",
            "source_identity_status": "healthy",
            "items": [{"row_kind": "diagnostic", "run_id": "-"}],
        },
    )
    assert read_err == [
        {"catalog_label": "INDEX READ ERROR", "index_label": "INDEX_READ_ERROR"}
    ]

    unhealthy_empty = _jsonata(
        selector,
        {
            "index_state": "valid_empty",
            "source_identity_status": "unhealthy",
            "items": [],
        },
    )
    assert unhealthy_empty == [
        {
            "catalog_label": "UNVERIFIED SOURCE · VALID EMPTY",
            "index_label": "IDENTITY_UNHEALTHY",
        }
    ]

    unhealthy_found = _jsonata(
        selector,
        {
            "index_state": "ok",
            "source_identity_status": "unhealthy",
            "items": [
                {
                    "run_id": RUN_A,
                    "pipeline": PIPELINE,
                    "started_at": "2026-12-22T08:00:00Z",
                    "workflow_id": "—",
                    "report_label": "Open report",
                    "report_url": "/ops/observability/pipeline-run-report-artifact?run_id="
                    + RUN_A,
                    "pipeline_passport_url": "",
                    "workflow_passport_url": "",
                }
            ],
        },
    )
    assert isinstance(unhealthy_found, dict)
    assert unhealthy_found["pipeline"] == PIPELINE
    assert unhealthy_found["catalog_label"] == f"UNVERIFIED SOURCE · {PIPELINE}"
    assert unhealthy_found["report_label"] == "SOURCE IDENTITY MISMATCH · Open report"
    assert unhealthy_found["report_url"].endswith(RUN_A)
