"""Publish and finalize immutable IUPHAR evidence artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from iuphar_target_class.stage0.io import sha256_bytes as sha256

from . import _evidence_recovery as _recovery
from ._evidence_row_io import (
    publish_files,
    row_manifest,
    row_root,
    verified_artifacts,
)
from ._evidence_status import (
    EvidenceFailureStage,
    EvidenceRunStatus,
    TargetClassificationEvidenceInspection,
    clear_status,
    read_status_marker,
    write_incomplete_status,
)
from ._evidence_validation import (
    RUN_MANIFEST_NAME,
    manifest_bytes,
    manifest_identity,
    validate_row_artifacts,
)
from ._evidence_validation import (
    verify_existing_manifest as verify_existing_manifest,
)

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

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
        if (run_root / RUN_MANIFEST_NAME).exists() and not manifest_path.exists():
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
        read_marker(store, run_root, run_id)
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


def read_marker(
    store: LocalTargetClassificationEvidenceStore, run_root: Path, run_id: str
) -> tuple[EvidenceRunStatus, str | None, str | None, tuple[str, ...]]:
    """Check the durable marker against this run and the store's profile."""
    return read_status_marker(
        run_root,
        run_id=run_id,
        mode=store._mode,
        profile_sha256=store._profile_hash,
        snapshot_manifest_sha256=store._snapshot_hash,
    )


def read_status(
    store: LocalTargetClassificationEvidenceStore,
    run_root: Path,
    run_id: str,
    *,
    reference: TargetClassificationArtifactReference | None = None,
) -> TargetClassificationEvidenceInspection:
    """Inspect a run without declaring completion from a path or marker alone."""
    status, stage, reason, expected = read_marker(store, run_root, run_id)
    published: tuple[str, ...] = ()
    invalid_manifest = False
    try:
        completed = verify_existing_manifest(
            store, run_root, run_id, minimum_row_ids=expected, reference=reference
        )
    except (OSError, ValueError):
        invalid_manifest = True
        if status not in {"FAILED", "recovery_required"}:
            status, stage, reason = "recovery_required", "finalize", "invalid_manifest"
    else:
        if completed is not None:
            _, published = completed
            status, stage, reason, expected = "complete", None, None, published
    if status != "complete" and run_root.exists():
        try:
            row_ids, _ = store._collect_rows(run_root, run_id, allow_incomplete=True)
            published = tuple(sorted(row_ids))
        except (OSError, ValueError):
            if not invalid_manifest:
                raise
    return TargetClassificationEvidenceInspection(
        run_id,
        status,
        stage,
        reason,
        published,
        expected,
        store._profile_hash,
        store._snapshot_hash,
    )


def mark_run_incomplete(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    stage: EvidenceFailureStage,
    reason: str,
    expected_row_ids: tuple[str, ...],
    status: Literal["incomplete", "FAILED", "recovery_required"],
) -> TargetClassificationArtifactReference:
    """Preserve a verified publication or write its durable recovery status."""
    run_root = store._run_root(run_id)
    old_status, _, _, old_expected = read_marker(store, run_root, run_id)
    minimum = tuple(sorted(set(old_expected).union(expected_row_ids)))
    try:
        completed = verify_existing_manifest(
            store, run_root, run_id, minimum_row_ids=minimum
        )
    except (OSError, ValueError):
        status = "FAILED" if "FAILED" in (old_status, status) else "recovery_required"
    else:
        if completed is not None:
            return completed[0]
    return write_incomplete_status(
        run_root=run_root,
        run_id=run_id,
        mode=store._mode,
        profile_sha256=store._profile_hash,
        snapshot_manifest_sha256=store._snapshot_hash,
        stage=stage,
        reason=reason,
        expected_row_ids=expected_row_ids,
        status=status,
        versions=store._versions,
    )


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
        _, _, _, status_expected = read_marker(store, run_root, run_id)
        if not set(status_expected).issubset(expected_row_ids):
            # Allow expected growth after sibling success; forbid shrink.
            raise ValueError("classification evidence repair expected rows drifted")
        completed = verify_existing_manifest(
            store, run_root, run_id, minimum_row_ids=status_expected
        )
        if completed is not None:
            reference, rows = completed
            if set(rows) != set(expected_row_ids):
                raise ValueError(
                    "classification evidence does not cover the expected rows"
                )
            clear_status(run_root)
            return reference
        row_ids, artifacts = store._collect_rows(run_root, run_id)
        if row_ids != set(expected_row_ids):
            raise ValueError("classification evidence does not cover the expected rows")
        _recovery.validate_finalization_intents(
            store, run_root, run_id, row_ids, expected_row_ids
        )
        payload = manifest_bytes(manifest_identity(store, run_id), row_ids, artifacts)
        path = run_root / RUN_MANIFEST_NAME
        store._write_same(path, payload)
        clear_status(run_root)
        return TargetClassificationArtifactReference(path.as_uri(), sha256(payload))
