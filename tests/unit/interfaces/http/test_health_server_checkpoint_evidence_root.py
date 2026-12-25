"""Selected-run checkpoint lookup follows the run evidence data root."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from bioetl.application.observability.control_plane_evidence import (
    ControlPlaneEvidenceService,
)
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.application.services.run_reports.evidence_location_paths import (
    default_evidence_root_alias_registry,
)
from bioetl.composition.bootstrap.assembly.health_server import (
    _checkpoint_port_for_selected_run,
)
from bioetl.composition.control_plane_paths import FileEvidenceReadContextFactory
from bioetl.domain.control_plane import RunCodeProvenance, RunManifest
from bioetl.domain.control_plane.run_evidence_location import (
    DEFAULT_EVIDENCE_ROOT_ALIAS,
    build_run_evidence_location,
)
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.checkpoint.local_checkpoint import LocalCheckpointAdapter
from bioetl.infrastructure.control_plane.file_evidence_location_store import (
    FileEvidenceLocationStore,
)
from bioetl.interfaces.http.health_server import (
    HealthServer,
    HealthServerControlPlaneDeps,
)
from tests.helpers.control_plane import InMemoryRunManifestStore

pytestmark = pytest.mark.unit

_SOURCE = "a" * 64
_RUN = "7c414bc9-bce5-5d5a-bd70-11250f5b7532"


def _manifest() -> RunManifest:
    return RunManifest(
        manifest_id="ce33d27a-12ff-5440-9118-e950b0a88e11",
        execution_fingerprint="fingerprint-selected-run",
        schema_version="1.0",
        created_at=datetime(2026, 12, 23, tzinfo=UTC),
        run_id=RunID(UUID(_RUN)),
        run_type=RunType.INCREMENTAL,
        pipeline_name="chembl_target",
        provider="chembl",
        entity="target",
        code_provenance=RunCodeProvenance(
            effective_config_hash="config-hash-selected-run",
            effective_config_artifact_id="effective-config-selected-run",
        ),
    )


async def _get_json(server: HealthServer, path: str) -> tuple[int, dict[str, object]]:
    assert server._server is not None
    sockets = server._server.sockets
    assert sockets is not None
    port = int(sockets[0].getsockname()[1])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
        await writer.drain()
        response_line = (await reader.readline()).decode().strip()
        status_code = int(response_line.split(" ", 2)[1])
        headers: dict[str, str] = {}
        while True:
            line = await reader.readline()
            if line in {b"\r\n", b"\n", b""}:
                break
            key, value = line.decode().split(":", 1)
            headers[key.strip().lower()] = value.strip()
        body = await reader.read(int(headers.get("content-length", "0")))
        payload = json.loads(body)
        assert isinstance(payload, dict)
        return status_code, payload
    finally:
        writer.close()
        await writer.wait_closed()


def _resolver(data_root: Path, report_root: Path) -> EvidenceLocationResolver:
    return EvidenceLocationResolver(
        locations=FileEvidenceLocationStore(report_root=report_root),
        aliases=default_evidence_root_alias_registry(dashboard_data_root=data_root),
        opener=FileEvidenceReadContextFactory(),
    )


async def _save_checkpoint(root: Path, manifest: RunManifest) -> None:
    adapter = LocalCheckpointAdapter(root / "output" / "checkpoints")
    await adapter.save(
        manifest.pipeline_name,
        manifest.run_id,
        {
            "manifest_id": manifest.manifest_id,
            "pipeline_name": manifest.pipeline_name,
            "run_type": manifest.run_type.value,
            "execution_fingerprint": manifest.execution_fingerprint,
            "effective_config_hash": manifest.code_provenance.effective_config_hash,
            "effective_config_artifact_id": (
                manifest.code_provenance.effective_config_artifact_id
            ),
        },
    )
    await adapter.aclose()


def _server(
    *,
    manifest: RunManifest,
    default_root: Path,
    report_root: Path,
) -> HealthServer:
    manifests = InMemoryRunManifestStore()
    manifests.save(manifest)
    resolver = _resolver(default_root, report_root)
    return HealthServer(
        host="127.0.0.1",
        port=0,
        control_plane=HealthServerControlPlaneDeps(
            checkpoint_port=LocalCheckpointAdapter(
                default_root / "output" / "checkpoints"
            ),
            run_manifest_port=manifests,
            control_plane_evidence_service=ControlPlaneEvidenceService(),
            runtime_source_id=_SOURCE,
            evidence_location_resolver=resolver,
            checkpoint_port_for_selected_run=_checkpoint_port_for_selected_run(
                resolver
            ),
        ),
    )


@pytest.mark.asyncio
async def test_selected_run_reads_checkpoint_from_evidence_root(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    data_root = (tmp_path / "data").resolve()
    evidence_root = data_root / "campaigns" / "gd35-seed-01"
    report_root = tmp_path / "run-reports"
    data_root.mkdir()
    report_root.mkdir()
    await _save_checkpoint(evidence_root, manifest)
    FileEvidenceLocationStore(report_root=report_root).register(
        build_run_evidence_location(
            kind="pipeline",
            owner=manifest.pipeline_name,
            run_id=str(manifest.run_id),
            runtime_source_id=_SOURCE,
            root_alias=DEFAULT_EVIDENCE_ROOT_ALIAS,
            relative_data_root="campaigns/gd35-seed-01",
        )
    )
    server = _server(
        manifest=manifest,
        default_root=data_root,
        report_root=report_root,
    )
    await server.start()
    try:
        status, validation = await _get_json(
            server,
            "/ops/control-plane/checkpoint-validation?pipeline=chembl_target"
            f"&run_type=incremental&run_id={manifest.run_id}",
        )
        _, compare = await _get_json(
            server,
            "/ops/control-plane/identity-evidence?pipeline=chembl_target"
            f"&run_type=incremental&run_id={manifest.run_id}&view=checkpoint_compare",
        )
    finally:
        await server.stop()

    assert status == 200
    rows = validation["rows"]
    assert isinstance(rows, list)
    assert all(row.get("reason") != "checkpoint_not_found" for row in rows)
    checkpoint_compare = compare["checkpoint_compare"]
    assert isinstance(checkpoint_compare, dict)
    assert checkpoint_compare["status"] != "MISSING"
    compare_rows = checkpoint_compare["rows"]
    assert isinstance(compare_rows, list)
    manifest_row = next(
        row for row in compare_rows if row.get("anchor") == "manifest_id"
    )
    assert manifest_row["checkpoint_value_full"] == manifest.manifest_id
    assert manifest_row["status"] == "OK"


@pytest.mark.asyncio
async def test_missing_evidence_checkpoint_stays_unknown_despite_default_root(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    data_root = (tmp_path / "data").resolve()
    evidence_root = data_root / "campaigns" / "gd35-seed-01"
    report_root = tmp_path / "run-reports"
    evidence_root.mkdir(parents=True)
    report_root.mkdir()
    await _save_checkpoint(data_root, manifest)
    FileEvidenceLocationStore(report_root=report_root).register(
        build_run_evidence_location(
            kind="pipeline",
            owner=manifest.pipeline_name,
            run_id=str(manifest.run_id),
            runtime_source_id=_SOURCE,
            root_alias=DEFAULT_EVIDENCE_ROOT_ALIAS,
            relative_data_root="campaigns/gd35-seed-01",
        )
    )
    server = _server(
        manifest=manifest,
        default_root=data_root,
        report_root=report_root,
    )
    await server.start()
    try:
        _, validation = await _get_json(
            server,
            "/ops/control-plane/checkpoint-validation?pipeline=chembl_target"
            f"&run_type=incremental&run_id={manifest.run_id}",
        )
        _, compare = await _get_json(
            server,
            "/ops/control-plane/identity-evidence?pipeline=chembl_target"
            f"&run_type=incremental&run_id={manifest.run_id}&view=checkpoint_compare",
        )
    finally:
        await server.stop()

    assert validation["status"] == "UNKNOWN"
    rows = validation["rows"]
    assert isinstance(rows, list)
    assert rows[0]["reason"] == "checkpoint_not_found"
    checkpoint_compare = compare["checkpoint_compare"]
    assert isinstance(checkpoint_compare, dict)
    assert checkpoint_compare["status"] == "MISSING"
