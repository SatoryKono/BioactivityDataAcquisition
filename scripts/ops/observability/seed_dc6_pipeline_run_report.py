#!/usr/bin/env python3
"""Materialize the DC-6 chembl_assay seed report + forensic control-plane evidence.

Machine-local helper for cloud/DESKTOP live acceptance (L7 report_state,
Overview 9460 PRR, DQ 9403 processed-records). Does not commit artifacts,
touch ``.env``, or start Docker.

Default identity matches DC-6 C-seed:
  pipeline=chembl_assay
  run_id=00000000-0000-4000-8000-000000000942
  workflow_id=chembl_baseline

Writes:
  1. ``pipeline-run-report.json`` under the report root
  2. ``RunManifest`` + ``run_finished`` ledger snapshot under the data root
     (``data/output/control/...``) so
     ``GET /ops/observability/processed-records`` returns 200 with numeric
     rows instead of fail-closed ``manifest_missing`` (GD-30).

Usage::

    python -m scripts.ops.observability.seed_dc6_pipeline_run_report
    python -m scripts.ops.observability.seed_dc6_pipeline_run_report \\
        --root reports/run-reports --data-root data
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from bioetl.domain.control_plane import RunCodeProvenance, RunLedgerEntry, RunManifest
from bioetl.domain.types import RunID, RunType
from bioetl.infrastructure.control_plane import FileRunLedgerStore, FileRunManifestStore
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    ReplayObjectVerifier,
)

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "tests/fixtures/reports/chembl_assay_backfill_run_report_golden.json"

DEFAULT_PIPELINE = "chembl_assay"
DEFAULT_RUN_ID = "00000000-0000-4000-8000-000000000942"
DEFAULT_WORKFLOW_ID = "chembl_baseline"
DEFAULT_WORKFLOW_RUN_ID = "00000000-0000-4000-8000-000000000941"
DEFAULT_MANIFEST_ID = "seed-phase0-dc6-chembl-assay-942"
DEFAULT_STARTED_AT = datetime(2026, 8, 27, 8, 46, tzinfo=UTC)
DEFAULT_COMPLETED_AT = datetime(2026, 8, 27, 8, 47, tzinfo=UTC)

# Match golden ``layers`` so DQ 9403 resolves to numeric accounting rows.
DEFAULT_METRICS_SNAPSHOT: dict[str, int] = {
    "records_bronze": 1000,
    "records_silver": 1000,
    "records_gold": 983,
    "records_quarantined": 0,
    "records_filtered_out": 0,
    "records_gold_excluded_by_contract": 17,
}


def _default_data_root() -> Path:
    configured = os.environ.get("BIOETL_DASHBOARD_DATA_ROOT", "").strip()
    return Path(configured) if configured else ROOT / "data"


def resolve_manifest_id(
    *,
    run_id: str,
    manifest_id: str | None,
) -> str:
    """Resolve the manifest identity for one seed invocation.

    When ``manifest_id`` is omitted, keep the DC-6 default for the canonical
    UUID and otherwise derive a unique id from ``run_id``. An explicit
    ``manifest_id`` is used as-is and later fail-closed against ownership
    conflicts (Codex P2 / GD-30).
    """
    if manifest_id is not None:
        return manifest_id
    if run_id == DEFAULT_RUN_ID:
        return DEFAULT_MANIFEST_ID
    suffix = run_id.rsplit("-", maxsplit=1)[-1]
    return f"seed-phase0-dc6-chembl-assay-{suffix}"


def _ledger_identity(manifest_id: str) -> tuple[str, str]:
    """Stable entry_id + idempotency key scoped to one manifest identity."""
    return (
        f"seed-dc6-run-finished-{manifest_id}",
        f"{manifest_id}-run-finished",
    )


def _assert_manifest_identity_safe(
    store: FileRunManifestStore,
    *,
    run_id: str,
    manifest_id: str,
    pipeline: str,
) -> None:
    """Fail closed when identity already belongs to another run_id or pipeline."""
    typed_run_id = RunID(UUID(run_id))
    existing = store.get(manifest_id)
    if existing is not None and existing.run_id != typed_run_id:
        raise SystemExit(
            "manifest_id already belongs to a different run_id: "
            f"{manifest_id} -> {existing.run_id} (requested {run_id})"
        )
    if existing is not None and existing.pipeline_name != pipeline:
        raise SystemExit(
            "manifest_id already belongs to a different pipeline: "
            f"{manifest_id} -> {existing.pipeline_name} (requested {pipeline})"
        )
    indexed = store.get_by_run_id(typed_run_id)
    if indexed is not None and indexed.manifest_id != manifest_id:
        raise SystemExit(
            "run_id already mapped to a different manifest_id: "
            f"{run_id} -> {indexed.manifest_id} (requested {manifest_id})"
        )
    if indexed is not None and indexed.pipeline_name != pipeline:
        raise SystemExit(
            "run_id already mapped to a different pipeline: "
            f"{run_id} -> {indexed.pipeline_name} (requested {pipeline})"
        )


def _build_payload(
    *,
    pipeline: str,
    run_id: str,
    workflow_id: str,
    workflow_run_id: str,
    manifest_id: str,
) -> dict[str, object]:
    payload = json.loads(GOLDEN.read_text(encoding="utf-8"))
    if payload.get("schema_version") != "pipeline_run_report_v1":
        raise SystemExit(
            f"unexpected golden schema_version: {payload.get('schema_version')}"
        )
    identity = dict(payload.get("identity") or {})
    identity.update(
        {
            "run_id": run_id,
            "pipeline_name": pipeline,
            "provider": "chembl",
            "entity": "assay",
            "run_type": "backfill",
            "status": "success",
            "workflow_id": workflow_id,
            "workflow_run_id": workflow_run_id,
            "started_at": "2026-08-27T08:46:00+00:00",
            "completed_at": "2026-08-27T08:47:00+00:00",
            "duration_seconds": 60.0,
            "manifest_id": manifest_id,
        }
    )
    payload["identity"] = identity
    payload["artifacts"] = []
    return payload


def _write_report(
    *,
    root: Path,
    pipeline: str,
    run_id: str,
    payload: dict[str, object],
) -> tuple[Path, Path]:
    out_dir = root / "pipeline" / pipeline / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "pipeline-run-report.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    latest = root / "pipeline" / pipeline / "_latest.json"
    latest.write_text(
        json.dumps(
            {
                "kind": "pipeline_run_report",
                "pipeline_name": pipeline,
                "run_id": run_id,
                "status": "success",
                "completed_at": payload["identity"]["completed_at"],  # type: ignore[index]
                "json_path": str(json_path.as_posix()),
                "markdown_path": None,
                "json_sha256": None,
                "markdown_sha256": None,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return json_path, latest


def _build_manifest(
    *,
    pipeline: str,
    run_id: str,
    workflow_id: str,
    workflow_run_id: str,
    manifest_id: str,
) -> RunManifest:
    return RunManifest(
        manifest_id=manifest_id,
        execution_fingerprint=f"{manifest_id}-fp",
        schema_version="1.0",
        created_at=DEFAULT_STARTED_AT,
        run_id=RunID(UUID(run_id)),
        run_type=RunType.BACKFILL,
        pipeline_name=pipeline,
        provider="chembl",
        entity="assay",
        workflow_run_id=workflow_run_id,
        workflow_name=workflow_id,
        code_provenance=RunCodeProvenance(
            contract_ref="chembl.assay",
            contract_version="1.0.0",
        ),
        launch_context={
            "seed": "dc6",
            "required_persistence_profile": "degraded_observable",
        },
    )


def _build_ledger_entry(*, run_id: str, manifest_id: str) -> RunLedgerEntry:
    entry_id, idempotency_key = _ledger_identity(manifest_id)
    return RunLedgerEntry(
        entry_id=entry_id,
        manifest_id=manifest_id,
        run_id=RunID(UUID(run_id)),
        event_type="run_finished",
        occurred_at=DEFAULT_COMPLETED_AT,
        status="success",
        idempotency_key=idempotency_key,
        metrics_snapshot=dict(DEFAULT_METRICS_SNAPSHOT),
    )


def _open_manifest_store(*, data_root: Path) -> FileRunManifestStore:
    control = data_root / "output" / "control"
    return FileRunManifestStore(
        base_path=control / "run_manifest",
        replay_object_verifier=ReplayObjectVerifier(
            config_root=control / "effective_config",
            lock_root=control / "dependency_locks",
            bronze_root=data_root / "output" / "bronze",
        ),
    )


def assert_control_plane_identity_safe(
    *,
    data_root: Path,
    pipeline: str,
    run_id: str,
    manifest_id: str,
) -> None:
    """Fail closed before any report/control-plane publish on identity drift."""
    _assert_manifest_identity_safe(
        _open_manifest_store(data_root=data_root),
        run_id=run_id,
        manifest_id=manifest_id,
        pipeline=pipeline,
    )


def seed_control_plane_evidence(
    *,
    data_root: Path,
    pipeline: str,
    run_id: str,
    workflow_id: str,
    workflow_run_id: str,
    manifest_id: str,
) -> tuple[Path, Path]:
    """Persist DC-6 RunManifest + finished ledger snapshot under ``data_root``."""
    control = data_root / "output" / "control"
    manifest_store = _open_manifest_store(data_root=data_root)
    _assert_manifest_identity_safe(
        manifest_store,
        run_id=run_id,
        manifest_id=manifest_id,
        pipeline=pipeline,
    )
    manifest = _build_manifest(
        pipeline=pipeline,
        run_id=run_id,
        workflow_id=workflow_id,
        workflow_run_id=workflow_run_id,
        manifest_id=manifest_id,
    )
    manifest_store.save(manifest)
    manifest_store.assert_saved(manifest)

    ledger_store = FileRunLedgerStore(base_path=control / "run_ledger")
    ledger_store.append(_build_ledger_entry(run_id=run_id, manifest_id=manifest_id))
    return (
        control / "run_manifest" / f"{manifest_id}.json",
        control / "run_ledger" / f"{manifest_id}.jsonl",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT / "reports/run-reports",
        help="Report root (default: reports/run-reports)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=_default_data_root(),
        help=(
            "Dashboard data root for control-plane evidence "
            "(default: $BIOETL_DASHBOARD_DATA_ROOT or repo data/)"
        ),
    )
    parser.add_argument(
        "--skip-control-plane",
        action="store_true",
        help="Only write the pipeline_run_report (legacy report-only mode).",
    )
    parser.add_argument("--pipeline", default=DEFAULT_PIPELINE)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--workflow-id", default=DEFAULT_WORKFLOW_ID)
    parser.add_argument("--workflow-run-id", default=DEFAULT_WORKFLOW_RUN_ID)
    parser.add_argument(
        "--manifest-id",
        default=None,
        help=(
            "Control-plane manifest_id. Default: DC-6 id for the canonical "
            "run_id, otherwise seed-phase0-dc6-chembl-assay-<uuid-suffix>."
        ),
    )
    args = parser.parse_args(argv)

    if not GOLDEN.is_file():
        raise SystemExit(f"missing golden fixture: {GOLDEN}")

    manifest_id = resolve_manifest_id(run_id=args.run_id, manifest_id=args.manifest_id)
    if not args.skip_control_plane:
        # Identity must be validated before report publish so a rejected
        # reseed cannot leave a mismatched pipeline-run-report (Codex P2).
        assert_control_plane_identity_safe(
            data_root=args.data_root,
            pipeline=args.pipeline,
            run_id=args.run_id,
            manifest_id=manifest_id,
        )
        manifest_path, ledger_path = seed_control_plane_evidence(
            data_root=args.data_root,
            pipeline=args.pipeline,
            run_id=args.run_id,
            workflow_id=args.workflow_id,
            workflow_run_id=args.workflow_run_id,
            manifest_id=manifest_id,
        )
        print(f"wrote {manifest_path}")
        print(f"wrote {ledger_path}")

    payload = _build_payload(
        pipeline=args.pipeline,
        run_id=args.run_id,
        workflow_id=args.workflow_id,
        workflow_run_id=args.workflow_run_id,
        manifest_id=manifest_id,
    )
    json_path, latest = _write_report(
        root=args.root,
        pipeline=args.pipeline,
        run_id=args.run_id,
        payload=payload,
    )
    print(f"wrote {json_path}")
    print(f"wrote {latest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
