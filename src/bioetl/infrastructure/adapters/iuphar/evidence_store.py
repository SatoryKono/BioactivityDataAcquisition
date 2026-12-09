"""Idempotent row artifacts and a verified manifest for one completed run."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import RLock
from typing import Literal

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from bioetl.domain.types.merged_transaction import MergedTransactionTargets

from . import _evidence_attempts as _attempts
from . import _evidence_publication as _publication
from . import _evidence_recovery as _recovery
from . import _evidence_row_io as _row_io
from ._artifact_fields import require_sha256
from ._evidence_row_io import segment
from ._evidence_status import (
    EvidenceFailureStage,
    TargetClassificationEvidenceInspection,
    write_incomplete_status,
)

_DUPLICATE_ROWS_ERROR = "duplicate expected classification row identity"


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
        self._owned_attempts: set[tuple[str, str]] = set()

    @staticmethod
    def _write_same(path: Path, payload: bytes) -> None:
        _write_same(path, payload)

    def _run_root(self, run_id: str) -> Path:
        path = (self._root / segment(run_id)).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("classification run path escapes artifact root")
        return path

    def _pins(self) -> dict[str, object]:
        return {
            "mode": self._mode,
            "snapshot_manifest_sha256": self._snapshot_hash,
            "profile_sha256": self._profile_hash,
            **self._versions,
        }

    def list_attempt_ids(self, *, run_id: str) -> tuple[str, ...]:
        """Enumerate durable attempts without accepting foreign or malformed pins."""
        return _attempts.list_attempt_ids(self, run_id=run_id)

    def begin_attempt(self, *, run_id: str, attempt_id: str) -> None:
        return _attempts.begin_attempt(self, run_id=run_id, attempt_id=attempt_id)

    def prepare_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
        attempt_id: str,
    ) -> None:
        """Persist a complete immutable intent before the data write begins."""
        return _attempts.prepare_result(
            self, result, run_id=run_id, batch_id=batch_id, attempt_id=attempt_id
        )

    def _intents(
        self, run_id: str, attempt_id: str
    ) -> list[tuple[str, TargetClassificationResult]]:
        return _attempts._intents(self, run_id, attempt_id)

    def seal_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        rows: tuple[tuple[str, str], ...],
        targets: MergedTransactionTargets,
    ) -> str:
        return _attempts.seal_attempt(
            self, run_id=run_id, attempt_id=attempt_id, rows=rows, targets=targets
        )

    def _seal(self, run_id: str, attempt_id: str) -> bytes:
        return _recovery._seal(self, run_id, attempt_id)

    def sealed_targets(
        self, *, run_id: str, attempt_id: str
    ) -> MergedTransactionTargets:
        """Return targets only after validating the complete seal and its pins."""
        return _recovery.sealed_targets(self, run_id=run_id, attempt_id=attempt_id)

    def commit_attempt(self, *, run_id: str, attempt_id: str) -> None:
        return _recovery.commit_attempt(self, run_id=run_id, attempt_id=attempt_id)

    def abandon_attempt(self, *, run_id: str, attempt_id: str) -> None:
        return _recovery.abandon_attempt(self, run_id=run_id, attempt_id=attempt_id)

    def recover_run(self, *, run_id: str, attempt_id: str) -> tuple[str, ...]:
        """Replay only an explicitly committed and sealed write attempt."""
        return _recovery.recover_run(self, run_id=run_id, attempt_id=attempt_id)

    def recover_verified_run(
        self,
        *,
        run_id: str,
        attempt_id: str,
        silver_uri: str,
        gold_uri: str,
        silver_table: str,
        gold_table: str,
        verify: Callable[..., bool],
    ) -> tuple[str, ...]:
        """Reconcile an uncertain write only after both physical commits verify."""
        return _recovery.recover_verified_run(
            self,
            run_id=run_id,
            attempt_id=attempt_id,
            silver_uri=silver_uri,
            gold_uri=gold_uri,
            silver_table=silver_table,
            gold_table=gold_table,
            verify=verify,
        )

    def publish_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
    ) -> TargetClassificationArtifactReference:
        return _publication.publish_result(
            self, result, run_id=run_id, batch_id=batch_id
        )

    def _collect_rows(
        self, run_root: Path, run_id: str, *, allow_incomplete: bool = False
    ) -> tuple[set[str], dict[str, str]]:
        return _publication._collect_rows(
            self, run_root, run_id, allow_incomplete=allow_incomplete
        )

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
            raise ValueError(_DUPLICATE_ROWS_ERROR)
        with self._lock:
            run_root = self._run_root(run_id)
            old_status, _, _, old_expected = _publication.read_marker(
                self, run_root, run_id
            )
            minimum = tuple(sorted(set(old_expected).union(expected_row_ids)))
            try:
                completed = _publication.verify_existing_manifest(
                    self, run_root, run_id, minimum_row_ids=minimum
                )
            except (OSError, ValueError):
                if old_status == "FAILED":
                    status = "FAILED"
                elif status != "FAILED":
                    status = "recovery_required"
            else:
                if completed is not None:
                    return completed[0]
            return write_incomplete_status(
                run_root=run_root,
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

    def inspect_run(
        self,
        *,
        run_id: str,
        reference: TargetClassificationArtifactReference | None = None,
    ) -> TargetClassificationEvidenceInspection:
        """Reload verified publication or durable incomplete status after restart."""
        with self._lock:
            return _publication.read_status(
                self, self._run_root(run_id), run_id, reference=reference
            )

    def _verify_recovery_boundary(self, run_id: str) -> None:
        run_root = self._run_root(run_id)
        _, _, _, expected = _publication.read_marker(self, run_root, run_id)
        _publication.verify_existing_manifest(
            self, run_root, run_id, minimum_row_ids=expected
        )

    def finalize_run(
        self, *, run_id: str, expected_row_ids: tuple[str, ...]
    ) -> TargetClassificationArtifactReference:
        return _publication.finalize_run(
            self, run_id=run_id, expected_row_ids=expected_row_ids
        )


__all__ = [
    "LocalTargetClassificationEvidenceStore",
    "TargetClassificationEvidenceInspection",
]
