"""Publish and finalize immutable IUPHAR evidence artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from iuphar_target_class.stage0.io import sha256_bytes as sha256

from . import _evidence_recovery as _recovery
from ._evidence_row_io import publish_files, row_manifest, row_root, verified_artifacts
from ._evidence_status import clear_status, read_status
from ._evidence_validation import validate_row_artifacts

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

_RUN_MANIFEST_NAME = "manifest.json"
_ROW_MANIFEST_NAME = "row-manifest.json"
_FINALIZED_ERROR = "classification run is already finalized"
_DUPLICATE_ROWS_ERROR = "duplicate expected classification row identity"


def publish_result(
    store: LocalTargetClassificationEvidenceStore,
    result: TargetClassificationResult,
    *,
    run_id: str,
    batch_id: str,
) -> TargetClassificationArtifactReference:
    """Publish validated row artifacts and return their manifest reference."""
    with store._lock:
        run_root = store._run_root(run_id)
        target = row_root(run_root, result, batch_id)
        manifest_path = target / _ROW_MANIFEST_NAME
        if (run_root / _RUN_MANIFEST_NAME).exists() and not manifest_path.exists():
            raise ValueError(_FINALIZED_ERROR)
        validate_row_artifacts(
            result, run_id=run_id, profile_sha256=store._profile_hash
        )
        artifact_hashes = {
            artifact.name: sha256(artifact.payload) for artifact in result.artifacts
        }
        payload = canonical_json_bytes(
            {
                "input_row_id": result.input_row_id,
                "run_id": run_id,
                "profile_sha256": store._profile_hash,
                "artifact_sha256": artifact_hashes,
            }
        )
        if manifest_path.exists() and manifest_path.read_bytes() != payload:
            raise ValueError("conflicting classification row retry")
        # Fail closed on a foreign recovery marker before immutable row writes.
        read_status(
            run_root,
            profile_sha256=store._profile_hash,
            snapshot_manifest_sha256=store._snapshot_hash,
        )
        publish_files(result, target, run_root, write=store._write_same)
        store._write_same(manifest_path, payload)
        return TargetClassificationArtifactReference(
            manifest_path.as_uri(), sha256(payload)
        )


def _collect_rows(
    store: LocalTargetClassificationEvidenceStore,
    run_root: Path,
    run_id: str,
    *,
    allow_incomplete: bool = False,
) -> tuple[set[str], dict[str, str]]:
    """Collect row identities and verified artifact hashes for a run."""
    rows: dict[str, dict[str, str]] = {}
    artifacts: dict[str, str] = {}
    for path in run_root.glob("batches/*/rows/*"):
        if path.is_dir() and not (path / _ROW_MANIFEST_NAME).is_file():
            if allow_incomplete:
                continue
            raise ValueError("incomplete classification row requires repair")
    for path in sorted(run_root.glob(f"batches/*/rows/*/{_ROW_MANIFEST_NAME}")):
        row_id, hashes = row_manifest(path, run_root, run_id, store._profile_hash)
        if row_id in rows and rows[row_id] != hashes:
            raise ValueError("conflicting duplicated classification row")
        rows[row_id] = hashes
        artifacts.update(verified_artifacts(path, run_root, hashes))
    return set(rows), artifacts


def finalize_run(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    expected_row_ids: tuple[str, ...],
) -> TargetClassificationArtifactReference:
    """Validate run coverage and publish the final evidence manifest."""
    with store._lock:
        if len(expected_row_ids) != len(set(expected_row_ids)):
            raise ValueError(_DUPLICATE_ROWS_ERROR)
        run_root = store._run_root(run_id)
        status, _stage, _reason, status_expected = read_status(
            run_root,
            profile_sha256=store._profile_hash,
            snapshot_manifest_sha256=store._snapshot_hash,
        )
        if (
            status in {"incomplete", "FAILED", "recovery_required"}
            and status_expected
            and not set(status_expected).issubset(expected_row_ids)
        ):
            # Allow expected growth after sibling success; forbid shrink.
            raise ValueError("classification evidence repair expected rows drifted")
        row_ids, artifacts = store._collect_rows(run_root, run_id)
        if row_ids != set(expected_row_ids):
            raise ValueError("classification evidence does not cover the expected rows")
        _recovery.validate_finalization_intents(
            store, run_root, run_id, row_ids, expected_row_ids
        )
        payload = canonical_json_bytes(
            {
                "artifact": "bioetl_iuphar_pipeline_evidence",
                "schema_version": 1,
                "pipeline_name": "chembl_target",
                "run_id": run_id,
                "mode": store._mode,
                "snapshot_manifest_sha256": store._snapshot_hash,
                "profile_sha256": store._profile_hash,
                "status": "complete",
                **store._versions,
                "row_count": len(row_ids),
                "input_row_ids": sorted(row_ids),
                "artifact_sha256": artifacts,
            }
        )
        path = run_root / _RUN_MANIFEST_NAME
        store._write_same(path, payload)
        clear_status(run_root)
        return TargetClassificationArtifactReference(path.as_uri(), sha256(payload))
