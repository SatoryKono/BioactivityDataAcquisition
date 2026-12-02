"""Idempotent row artifacts and a verified manifest for one completed run."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import Literal

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from . import _evidence_row_io as _row_io
from ._evidence_row_io import (
    publish_files,
    row_manifest,
    row_root,
    segment,
    verified_artifacts,
)
from ._evidence_status import (
    EvidenceFailureStage,
    TargetClassificationEvidenceInspection,
    clear_status,
    read_status,
    write_incomplete_status,
)
from ._evidence_validation import validate_row_artifacts
from ._manifest import require_sha256, sha256

_RUN_MANIFEST_NAME = "manifest.json"
_ROW_MANIFEST_NAME = "row-manifest.json"


def _write_same(path: Path, payload: bytes) -> None:
    """Module seam retained for fault-injection monkeypatches in unit tests."""
    _row_io.write_same(path, payload)


class LocalTargetClassificationEvidenceStore:
    """Store outside business rows; only a complete expected set may finalize."""

    def __init__(
        self,
        root: Path,
        *,
        mode: str = "shadow",
        snapshot_manifest_sha256: str,
        profile_sha256: str,
        normalization_version: str | None = None,
        rules_version: str | None = None,
        classification_schema_version: str | None = None,
        matching_policy_version: str | None = None,
    ) -> None:
        if mode not in {"shadow", "enrich"}:
            raise ValueError("evidence store needs shadow or enrich mode")
        self._root = root.resolve()
        self._mode = mode
        self._snapshot_hash = require_sha256(snapshot_manifest_sha256)
        self._profile_hash = require_sha256(profile_sha256)
        self._versions = {
            "normalization_version": normalization_version,
            "rules_version": rules_version,
            "classification_schema_version": classification_schema_version,
            "matching_policy_version": matching_policy_version,
        }
        self._lock = RLock()

    def _run_root(self, run_id: str) -> Path:
        path = (self._root / segment(run_id)).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("classification run path escapes artifact root")
        return path

    def publish_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
    ) -> TargetClassificationArtifactReference:
        with self._lock:
            run_root = self._run_root(run_id)
            target = row_root(run_root, result, batch_id)
            manifest_path = target / _ROW_MANIFEST_NAME
            if (run_root / _RUN_MANIFEST_NAME).exists() and not manifest_path.exists():
                raise ValueError("classification run is already finalized")
            validate_row_artifacts(
                result, run_id=run_id, profile_sha256=self._profile_hash
            )
            artifact_hashes = {
                artifact.name: sha256(artifact.payload) for artifact in result.artifacts
            }
            payload = canonical_json_bytes(
                {
                    "input_row_id": result.input_row_id,
                    "run_id": run_id,
                    "profile_sha256": self._profile_hash,
                    "artifact_sha256": artifact_hashes,
                }
            )
            if manifest_path.exists() and manifest_path.read_bytes() != payload:
                raise ValueError("conflicting classification row retry")
            # Fail closed on a foreign recovery marker before immutable row writes.
            read_status(
                run_root,
                profile_sha256=self._profile_hash,
                snapshot_manifest_sha256=self._snapshot_hash,
            )
            publish_files(result, target, run_root, write=_write_same)
            _write_same(manifest_path, payload)
            return TargetClassificationArtifactReference(
                manifest_path.as_uri(), sha256(payload)
            )

    def _collect_rows(
        self, run_root: Path, run_id: str, *, allow_incomplete: bool = False
    ) -> tuple[set[str], dict[str, str]]:
        rows: dict[str, dict[str, str]] = {}
        artifacts: dict[str, str] = {}
        for path in run_root.glob("batches/*/rows/*"):
            if path.is_dir() and not (path / _ROW_MANIFEST_NAME).is_file():
                if allow_incomplete:
                    continue
                raise ValueError("incomplete classification row requires repair")
        for path in sorted(run_root.glob(f"batches/*/rows/*/{_ROW_MANIFEST_NAME}")):
            row_id, hashes = row_manifest(path, run_root, run_id, self._profile_hash)
            if row_id in rows and rows[row_id] != hashes:
                raise ValueError("conflicting duplicated classification row")
            rows[row_id] = hashes
            artifacts.update(verified_artifacts(path, run_root, hashes))
        return set(rows), artifacts

    def mark_run_incomplete(
        self,
        *,
        run_id: str,
        stage: EvidenceFailureStage,
        reason: str,
        expected_row_ids: tuple[str, ...],
        status: Literal["incomplete", "FAILED", "recovery_required"] = (
            "recovery_required"
        ),
    ) -> TargetClassificationArtifactReference:
        """Persist a non-complete marker after data commit when evidence fails."""
        if stage not in {"publish", "finalize", "repair"}:
            raise ValueError("unsupported classification evidence failure stage")
        if not reason.strip():
            raise ValueError("classification evidence failure reason is required")
        if len(expected_row_ids) != len(set(expected_row_ids)):
            raise ValueError("duplicate expected classification row identity")
        with self._lock:
            return write_incomplete_status(
                run_root=self._run_root(run_id),
                run_id=run_id,
                mode=self._mode,
                profile_sha256=self._profile_hash,
                snapshot_manifest_sha256=self._snapshot_hash,
                stage=stage,
                reason=reason,
                expected_row_ids=expected_row_ids,
                status=status,
                versions=self._versions,
            )

    def inspect_run(self, *, run_id: str) -> TargetClassificationEvidenceInspection:
        """Reload published rows and durable incomplete status after restart."""
        with self._lock:
            run_root = self._run_root(run_id)
            status, stage, reason, expected = read_status(
                run_root,
                profile_sha256=self._profile_hash,
                snapshot_manifest_sha256=self._snapshot_hash,
            )
            published: tuple[str, ...] = ()
            if run_root.exists():
                found, _ = self._collect_rows(run_root, run_id, allow_incomplete=True)
                published = tuple(sorted(found))
            return TargetClassificationEvidenceInspection(
                run_id,
                status,
                stage,
                reason,
                published,
                expected,
                self._profile_hash,
                self._snapshot_hash,
            )

    def finalize_run(
        self, *, run_id: str, expected_row_ids: tuple[str, ...]
    ) -> TargetClassificationArtifactReference:
        with self._lock:
            if len(expected_row_ids) != len(set(expected_row_ids)):
                raise ValueError("duplicate expected classification row identity")
            run_root = self._run_root(run_id)
            status, _stage, _reason, status_expected = read_status(
                run_root,
                profile_sha256=self._profile_hash,
                snapshot_manifest_sha256=self._snapshot_hash,
            )
            if (
                status in {"incomplete", "FAILED", "recovery_required"}
                and status_expected
                and not set(status_expected).issubset(expected_row_ids)
            ):
                # Allow expected growth after sibling success; forbid shrink.
                raise ValueError("classification evidence repair expected rows drifted")
            row_ids, artifacts = self._collect_rows(run_root, run_id)
            if row_ids != set(expected_row_ids):
                raise ValueError(
                    "classification evidence does not cover the expected rows"
                )
            payload = canonical_json_bytes(
                {
                    "artifact": "bioetl_iuphar_pipeline_evidence",
                    "schema_version": 1,
                    "pipeline_name": "chembl_target",
                    "run_id": run_id,
                    "mode": self._mode,
                    "snapshot_manifest_sha256": self._snapshot_hash,
                    "profile_sha256": self._profile_hash,
                    "status": "complete",
                    **self._versions,
                    "row_count": len(row_ids),
                    "input_row_ids": sorted(row_ids),
                    "artifact_sha256": artifacts,
                }
            )
            path = run_root / _RUN_MANIFEST_NAME
            _write_same(path, payload)
            clear_status(run_root)
            return TargetClassificationArtifactReference(path.as_uri(), sha256(payload))


__all__ = [
    "LocalTargetClassificationEvidenceStore",
    "TargetClassificationEvidenceInspection",
]
