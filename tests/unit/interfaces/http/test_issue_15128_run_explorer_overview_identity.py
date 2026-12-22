"""Run Explorer 3010 must not treat an unverified report as success."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from bioetl.application.services.run_reports.paths import pipeline_report_identity_check
from bioetl.domain.control_plane import RunLedgerEntry, RunManifest
from bioetl.domain.types import RunID, RunType
from bioetl.interfaces.http import _health_server_observability_routing as routing
from bioetl.interfaces.http import run_report_ops
from bioetl.interfaces.http.recent_pipeline_runs import list_recent_pipeline_runs
from bioetl.interfaces.http.run_report_ops import (
    ReportArtifactError,
    list_pipeline_run_report_payloads,
    load_pipeline_run_report_artifact,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
NATIVE = ROOT / "grafana/dashboards/bioetl-run-explorer-v1.json"
ADAPTIVE = ROOT / "grafana/dashboards-adaptive/bioetl-run-explorer-v1.json"
PIPELINE = "chembl_assay"
RUN_A = str(UUID(int=1))
RUN_B = str(UUID(int=2))
NOW = datetime(2026, 12, 22, tzinfo=UTC)


def _write_report(
    root: Path,
    *,
    identity_run_id: str,
    pipeline_name: str = PIPELINE,
    schema_version: object = "pipeline_run_report_v1",
    status: str = "success",
) -> Path:
    path = root / "pipeline" / PIPELINE / RUN_A / "pipeline-run-report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": schema_version,
                "identity": {
                    "run_id": identity_run_id,
                    "pipeline_name": pipeline_name,
                    "status": status,
                    "started_at": "2026-12-22T00:00:00Z",
                    "completed_at": "2026-12-22T00:01:00Z",
                    "workflow_id": "daily",
                    "run_type": "backfill",
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _empty_catalog() -> Mock:
    catalog = Mock()
    catalog.list_all.return_value = ()
    catalog.get_by_run_id.return_value = None
    return catalog


def _recent(root: Path, **kwargs: object) -> dict[str, object]:
    return list_recent_pipeline_runs(
        pipeline=PIPELINE,
        workflow=".*",
        run_type=".*",
        selected_run_id=None,
        lookup_run_id=RUN_A,
        limit=20,
        manifest_port=kwargs.get("manifest_port", _empty_catalog()),
        ledger_port=kwargs.get("ledger_port"),
        root=root,
    )


def _open(root: Path) -> tuple[int, str]:
    try:
        body = load_pipeline_run_report_artifact(
            pipeline=PIPELINE,
            run_id=RUN_A,
            artifact_format="pipeline_run_report_json",
            root=root,
        )
    except ReportArtifactError as exc:
        return exc.status_code, exc.label
    assert body is not None
    return 200, "Open report"


def _selector(dashboard: Path) -> str:
    payload = json.loads(dashboard.read_text(encoding="utf-8"))
    panel = next(item for item in payload["panels"] if item.get("id") == 3010)
    return str(panel["targets"][0]["root_selector"])


def _jsonata(expression: str, payload: dict[str, object]) -> object:
    module = os.environ.get("JSONATA_MODULE")
    if not module:
        pytest.skip(
            "Set JSONATA_MODULE to exercise the shipped JSONata 3010 projection"
        )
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


def test_identity_check_requires_schema_pipeline_and_run_id() -> None:
    identity = {"run_id": RUN_A, "pipeline_name": PIPELINE, "status": "success"}
    assert (
        pipeline_report_identity_check(
            owner=PIPELINE,
            run_id=RUN_A,
            identity=identity,
            schema_version="pipeline_run_report_v1",
        )
        == "ok"
    )
    assert (
        pipeline_report_identity_check(
            owner=PIPELINE,
            run_id=RUN_A,
            identity={**identity, "run_id": RUN_B},
            schema_version="pipeline_run_report_v1",
        )
        == "identity_mismatch"
    )
    assert (
        pipeline_report_identity_check(
            owner=PIPELINE,
            run_id=RUN_A,
            identity={**identity, "pipeline_name": "chembl_target"},
            schema_version="pipeline_run_report_v2",
        )
        == "identity_mismatch"
    )
    assert (
        pipeline_report_identity_check(
            owner=PIPELINE,
            run_id=RUN_A,
            identity=identity,
            schema_version="pipeline_run_report_v999",
        )
        == "unsupported_schema"
    )


@pytest.mark.parametrize(
    ("case", "identity_run_id", "pipeline_name", "schema_version", "expected"),
    [
        ("own", RUN_A, PIPELINE, "pipeline_run_report_v1", "success"),
        (
            "foreign_run",
            RUN_B,
            PIPELINE,
            "pipeline_run_report_v1",
            "REPORT IDENTITY MISMATCH",
        ),
        (
            "foreign_pipeline",
            RUN_A,
            "chembl_target",
            "pipeline_run_report_v1",
            "REPORT IDENTITY MISMATCH",
        ),
        (
            "schema",
            RUN_A,
            PIPELINE,
            "pipeline_run_report_v999",
            "UNSUPPORTED REPORT SCHEMA",
        ),
    ],
)
def test_index_and_recent_overview_follow_identity_check(
    tmp_path: Path,
    case: str,
    identity_run_id: str,
    pipeline_name: str,
    schema_version: str,
    expected: str,
) -> None:
    _write_report(
        tmp_path,
        identity_run_id=identity_run_id,
        pipeline_name=pipeline_name,
        schema_version=schema_version,
    )
    indexed = list_pipeline_run_report_payloads(
        pipeline_name=PIPELINE,
        lookup_run_id=RUN_A,
        limit=5,
        root=tmp_path,
    )
    row = indexed["items"][0]
    recent = _recent(tmp_path)["items"][0]
    code, label = _open(tmp_path)
    assert row["run_id"] == RUN_A
    assert row["status"] == expected
    assert recent["status"] == expected
    assert recent["processing_status"] == expected
    if case == "own":
        assert row["identity_check"] == "ok"
        assert recent["status_source"] == "report_identity"
        assert recent["report_label"] == "Open report"
        assert code == 200
    else:
        assert row["status"] != "success"
        assert recent["status"] != "success"
        assert recent["report_label"] == label
        assert code == 400
        assert recent["status_source"] == row["identity_check"]
        assert recent["started_at"] in {None, ""}


def test_ledger_status_is_kept_with_explicit_source(tmp_path: Path) -> None:
    _write_report(tmp_path, identity_run_id=RUN_B)
    manifest = RunManifest(
        manifest_id="manifest-1",
        execution_fingerprint="fingerprint-1",
        schema_version="1.0",
        created_at=NOW,
        run_id=RunID(UUID(RUN_A)),
        run_type=RunType.BACKFILL,
        pipeline_name=PIPELINE,
        provider="chembl",
        entity="assay",
        launch_context={"workflow_name": "daily"},
        runtime_config={},
        resolved_config={},
    )
    manifests = Mock()
    manifests.list_all.return_value = (manifest,)
    manifests.get_by_run_id.return_value = manifest
    ledger = Mock()
    ledger.list_entries_by_run_id.return_value = [
        RunLedgerEntry(
            entry_id="finished",
            manifest_id=manifest.manifest_id,
            run_id=manifest.run_id,
            event_type="run_finished",
            occurred_at=NOW + timedelta(minutes=1),
            status="success",
        )
    ]
    row = _recent(tmp_path, manifest_port=manifests, ledger_port=ledger)["items"][0]
    code, label = _open(tmp_path)
    assert row["status"] == "success"
    assert row["status_source"] == "run_ledger_terminal_event"
    assert row["identity_check"] == "identity_mismatch"
    assert row["report_label"] == "REPORT IDENTITY MISMATCH"
    assert code == 400
    assert label == "REPORT IDENTITY MISMATCH"


@pytest.mark.asyncio
async def test_handler_and_3010_projection_exclude_unverified_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_report(tmp_path, identity_run_id=RUN_B)
    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    host = SimpleNamespace(
        _read_optional_param=lambda query, name: query.get(name),
        _read_required_param=lambda query, name: query[name],
        _run_manifest_port=_empty_catalog(),
        _run_ledger_port=None,
        _run_report_store=None,
        _run_explorer_snapshot=None,
        _send_payload_response=AsyncMock(),
        _send_text_response=AsyncMock(),
        _send_response=AsyncMock(),
        _forensic_endpoint_limiter=asyncio.Semaphore(1),
    )
    await routing.handle_pipeline_run_reports_list(
        host,
        None,
        {
            "pipeline": PIPELINE,
            "limit": "20",
            "run_id": "-",
            "view": "recent",
            "workflow": ".*",
            "run_type": ".*",
            "lookup_run_id": RUN_A,
        },
    )
    payload = host._send_payload_response.await_args.args[2]
    assert host._send_payload_response.await_args.args[1] == 200
    row = payload["items"][0]
    assert row["status"] == "REPORT IDENTITY MISMATCH"
    assert row["report_label"] == "REPORT IDENTITY MISMATCH"

    await routing.dispatch_observability_request(
        host,
        writer=None,
        path="/ops/observability/pipeline-run-report-artifact",
        query={
            "pipeline": PIPELINE,
            "run_id": RUN_A,
            "format": "pipeline_run_report_json",
        },
    )
    _, code, message = host._send_text_response.await_args.args
    assert code == 400
    assert "REPORT IDENTITY MISMATCH" in message.upper()

    for dashboard in (NATIVE, ADAPTIVE):
        projected = _jsonata(_selector(dashboard), payload)
        projected_row = projected[0] if isinstance(projected, list) else projected
        assert projected_row["status"] == "REPORT IDENTITY MISMATCH"
        assert projected_row["report_label"] == (
            "SOURCE IDENTITY MISMATCH · REPORT IDENTITY MISMATCH"
        )
        assert projected_row["identity_check"] == "identity_mismatch"
        assert projected_row["status_source"] == "identity_mismatch"
        mappings = json.loads(dashboard.read_text(encoding="utf-8"))
        panel = next(item for item in mappings["panels"] if item.get("id") == 3010)
        retained = next(
            item["options"]["include"]["names"]
            for item in panel["transformations"]
            if item["id"] == "filterFieldsByName"
        )
        assert "identity_check" in retained
        assert "status_source" in retained
        hidden = {
            item["matcher"]["options"]: {
                prop["id"]: prop["value"] for prop in item["properties"]
            }
            for item in panel["fieldConfig"]["overrides"]
        }
        assert hidden["identity_check"]["custom.hidden"] is True
        assert hidden["status_source"]["custom.hidden"] is True
        overview = next(
            item
            for item in panel["fieldConfig"]["overrides"]
            if item["matcher"]["options"] == "Overview"
        )
        mapped = overview["properties"]
        keys = {
            key
            for prop in mapped
            if prop["id"] == "mappings"
            for key in prop["value"][0]["options"]
        }
        assert "REPORT IDENTITY MISMATCH" in keys
        assert "UNSUPPORTED REPORT SCHEMA" in keys
        menu = next(
            item
            for item in panel["fieldConfig"]["overrides"]
            if item["matcher"]["options"] == "Run ID"
        )
        links = next(
            prop["value"] for prop in menu["properties"] if prop["id"] == "links"
        )
        titles = [link["title"] for link in links]
        assert any("report_label" in title for title in titles)
