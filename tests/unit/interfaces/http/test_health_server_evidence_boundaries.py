"""Socket-free contracts at the HealthServer request and evidence boundaries."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from bioetl.domain.control_plane import RunManifest
from bioetl.domain.types import RunID, RunType
from bioetl.interfaces.http import _health_server_records_table as records
from bioetl.interfaces.http import _selected_run_report_assessment, run_report_ops
from bioetl.interfaces.http._forensic_request_budget import ForensicEndpointUnavailable
from bioetl.interfaces.http._health_server_checkpoint_lookup import (
    load_checkpoint_freshness_evidence,
)
from bioetl.interfaces.http._health_server_control_plane_scope import _IdentityScope
from bioetl.interfaces.http.health_server import (
    HealthServer,
    HealthServerControlPlaneDeps,
)
from bioetl.interfaces.http.health_server_http_mixin import _HeaderCapture

pytestmark = pytest.mark.unit

_RUN = RunID(UUID(int=42))
_PIPELINE = "chembl_activity"


@pytest.mark.parametrize(
    "lengths",
    [(b"invalid",), (b"12", b"12"), (b"invalid", b"12"), (b"12", b"invalid")],
)
def test_invalid_length_stays_invalid_across_headers(
    lengths: tuple[bytes, ...],
) -> None:
    headers = _HeaderCapture()
    headers.observe(b"malformed header")
    for length in lengths:
        headers.observe(b"Content-Length: " + length)
    headers.observe(b"Authorization: sample")
    assert headers.result() == (b"sample", None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "status", "message"),
    [
        ("POST", "/health", 405, "Method Not Allowed"),
        ("POST", "/ops/live-counters", 403, "Forbidden"),
    ],
)
async def test_ingest_rejects_wrong_route_or_nonlocal_peer(
    monkeypatch: pytest.MonkeyPatch, method: str, path: str, status: int, message: str
) -> None:
    server = HealthServer()
    writer = Mock(spec=asyncio.StreamWriter)
    writer.get_extra_info.return_value = ("192.0.2.15", 41000)
    send = AsyncMock()
    monkeypatch.setattr(server, "_send_response", send)
    await server._route_request(writer, path, method=method, body=b"{}")
    send.assert_awaited_once_with(writer, status, message)


@pytest.mark.asyncio
async def test_missing_manifest_port_keeps_requested_scope_unverified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = HealthServer()
    writer = Mock(spec=asyncio.StreamWriter)
    send = AsyncMock()
    monkeypatch.setattr(server, "_send_payload_response", send)
    await server._route_request(
        writer,
        f"/ops/control-plane/selector-context?dashboard_snapshot=1&pipeline={_PIPELINE}&run_id={_RUN}",
    )
    send.assert_awaited_once_with(
        writer,
        200,
        {
            "state": "unavailable",
            "reason": "manifest_port_unavailable",
            "requested": {"pipeline": _PIPELINE, "run_id": str(_RUN)},
            "selected": {},
        },
    )


@pytest.mark.asyncio
async def test_selected_run_without_either_checkpoint_port_is_unavailable() -> None:
    selected = Mock(return_value=None)
    server = HealthServer(
        control_plane=HealthServerControlPlaneDeps(
            checkpoint_port_for_selected_run=selected,
            runtime_source_id="test-source",
        )
    )
    manifest = RunManifest(
        manifest_id="manifest-test",
        execution_fingerprint="fingerprint-test",
        created_at=datetime(2026, 8, 10, tzinfo=UTC),
        run_id=_RUN,
        run_type=RunType.INCREMENTAL,
        pipeline_name=_PIPELINE,
        provider="chembl",
        entity="activity",
    )
    scope = _IdentityScope(
        requested_pipeline=_PIPELINE,
        selected_pipelines=(_PIPELINE,),
        selected_run_types=("incremental",),
        selected_run_id=str(_RUN),
        resolved_manifest=manifest,
        resolved_via="selected_run_id",
    )
    result = await load_checkpoint_freshness_evidence(
        server, scope=scope, target_pipeline=_PIPELINE
    )
    assert result == (None, "checkpoint_port_unavailable", None, False)
    selected.assert_called_once_with(_PIPELINE, str(_RUN), "test-source")


@pytest.mark.asyncio
async def test_balance_without_ledger_reports_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = HealthServer()
    writer = Mock(spec=asyncio.StreamWriter)
    send = AsyncMock()
    monkeypatch.setattr(server, "_send_payload_response", send)
    await records.handle_processed_records_table(
        server, writer, {"pipeline": _PIPELINE, "run_id": str(_RUN), "view": "balance"}
    )
    send.assert_awaited_once()
    assert send.await_args is not None
    recipient, code, payload = send.await_args.args
    assert (recipient, code) == (writer, 200)
    assert payload["reason"] == "ledger_unavailable"
    assert payload["status"] == "unavailable"


@pytest.mark.parametrize(
    ("owners", "status", "reason"),
    [
        ((), 404, "run_not_found"),
        ((_PIPELINE, "chembl_assay"), 409, "run_id_ambiguous"),
    ],
)
def test_balance_needs_a_unique_report_owner(
    monkeypatch: pytest.MonkeyPatch, owners: tuple[str, ...], status: int, reason: str
) -> None:
    matches = [Mock(owner=owner, run_id=str(_RUN)) for owner in owners]
    monkeypatch.setattr(
        _selected_run_report_assessment,
        "list_pipeline_reports",
        Mock(return_value=matches),
    )
    with pytest.raises(ForensicEndpointUnavailable) as error:
        records._balance_pipeline(HealthServer(), ".*", _RUN)
    assert error.value.status_code == status
    assert error.value.reason == reason


def test_funnel_requires_a_matching_saved_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_report_ops, "_effective_root", lambda root: tmp_path)
    path = tmp_path / "pipeline" / _PIPELINE / str(_RUN) / "pipeline-run-report.json"
    path.parent.mkdir(parents=True)
    funnel = {"fetched": 14, "processed": 10}
    identity = {"pipeline_name": _PIPELINE, "run_id": str(_RUN)}
    report = {
        "schema_version": "pipeline_run_report_v1",
        "identity": identity,
        "funnel": funnel,
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    assert records._verified_funnel(_PIPELINE, _RUN) == funnel
    identity["pipeline_name"] = "chembl_assay"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert records._verified_funnel(_PIPELINE, _RUN) is None
