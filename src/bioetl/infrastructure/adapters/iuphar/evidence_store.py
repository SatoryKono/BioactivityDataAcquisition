"""Idempotent row artifacts and a verified manifest for one completed run."""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from threading import RLock
from typing import Literal

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionMetadata,
    MergedTransactionTargets,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from . import _evidence_row_io as _row_io
from ._evidence_row_io import (
    object_document,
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
from .snapshot_loader import OUTPUT_NAMES

_segment = segment
_row_root = row_root
_row_manifest = row_manifest

_RUN_MANIFEST_NAME = "manifest.json"
_ROW_MANIFEST_NAME = "row-manifest.json"
_BEGIN_NAME = "begin.json"
_SEAL_NAME = "seal.json"
_OUTCOME_NAME = "outcome.json"
_INTENT_GLOB = "*/*.json"
_OWNERSHIP_ERROR = "classification write ownership is not established"
_CLOSED_ERROR = "classification attempt is closed"
_FINALIZED_ERROR = "classification run is already finalized"
_COMMIT_ERROR = "classification attempt commit is not established"
_INCOMPLETE_INTENTS_ERROR = "classification evidence has incomplete durable intents"
_ATTEMPTS_PATH_ERROR = "classification attempts path is invalid"
_SEAL_TARGETS_ERROR = "classification attempt seal targets invalid"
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
        with self._lock:
            root = self._run_root(run_id) / "attempts"
            if root.is_symlink():
                raise ValueError(_ATTEMPTS_PATH_ERROR)
            if not root.exists():
                return ()
            if not root.is_dir():
                raise ValueError(_ATTEMPTS_PATH_ERROR)
            ids = []
            for attempt in sorted(root.iterdir()):
                if attempt.is_symlink() or not attempt.is_dir():
                    raise ValueError("classification attempt path is invalid")
                attempt_id = _segment(attempt.name)
                begin = attempt / _BEGIN_NAME
                if begin.is_symlink() or not begin.is_file():
                    raise ValueError("classification attempt record is missing")
                if object_document(begin.read_bytes()) != {
                    "run_id": run_id,
                    "attempt_id": attempt_id,
                    "pins": self._pins(),
                }:
                    raise ValueError("classification attempt identity or pins mismatch")
                ids.append(attempt_id)
            return tuple(ids)

    def begin_attempt(self, *, run_id: str, attempt_id: str) -> None:
        with self._lock:
            root = self._run_root(run_id)
            if (root / _RUN_MANIFEST_NAME).exists():
                raise ValueError(_FINALIZED_ERROR)
            attempt = root / "attempts" / _segment(attempt_id)
            if not attempt.resolve().is_relative_to(root):
                raise ValueError("classification attempt path escapes run root")
            if (attempt / _BEGIN_NAME).exists() and (
                run_id,
                attempt_id,
            ) not in self._owned_attempts:
                raise ValueError(_OWNERSHIP_ERROR)
            if (attempt / _SEAL_NAME).exists() or (attempt / _OUTCOME_NAME).exists():
                raise ValueError(_CLOSED_ERROR)
            _write_same(
                attempt / _BEGIN_NAME,
                canonical_json_bytes(
                    {"run_id": run_id, "attempt_id": attempt_id, "pins": self._pins()}
                ),
            )
            self._owned_attempts.add((run_id, attempt_id))

    def prepare_result(
        self,
        result: TargetClassificationResult,
        *,
        run_id: str,
        batch_id: str,
        attempt_id: str,
    ) -> None:
        """Persist a complete immutable intent before the data write begins."""
        with self._lock:
            if (run_id, attempt_id) not in self._owned_attempts:
                raise ValueError(_OWNERSHIP_ERROR)
            root = self._run_root(run_id)
            _row_root(root, result, batch_id)
            validate_row_artifacts(
                result, run_id=run_id, profile_sha256=self._profile_hash
            )
            path = (
                root
                / "attempts"
                / _segment(attempt_id)
                / "intents"
                / _segment(batch_id)
                / (sha256(result.input_row_id.encode("utf-8")) + ".json")
            )
            if not path.resolve().is_relative_to(root):
                raise ValueError("classification intent path escapes run root")
            attempt = root / "attempts" / _segment(attempt_id)
            if not (attempt / _BEGIN_NAME).is_file():
                raise ValueError("classification attempt was not started")
            if (attempt / _SEAL_NAME).exists() or (attempt / _OUTCOME_NAME).exists():
                raise ValueError(_CLOSED_ERROR)
            if (root / _RUN_MANIFEST_NAME).exists() and not path.exists():
                raise ValueError(_FINALIZED_ERROR)
            payload = canonical_json_bytes(
                {
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "attempt_id": attempt_id,
                    "input_row_id": result.input_row_id,
                    "projection": dict(result.projection),
                    "diagnostic_codes": list(result.diagnostic_codes),
                    "artifacts": {
                        a.name: base64.b64encode(a.payload).decode("ascii")
                        for a in result.artifacts
                    },
                    "pins": self._pins(),
                }
            )
            _write_same(path, payload)

    def _intents(
        self, run_id: str, attempt_id: str
    ) -> list[tuple[str, TargetClassificationResult]]:
        root = self._run_root(run_id)
        result = []
        for path in sorted(
            (root / "attempts" / _segment(attempt_id) / "intents").glob(_INTENT_GLOB)
        ):
            if not path.resolve().is_relative_to(root):
                raise ValueError("classification intent path escapes run root")
            document = object_document(path.read_bytes())
            if (
                document.get("run_id") != run_id
                or document.get("attempt_id") != attempt_id
                or document.get("pins") != self._pins()
            ):
                raise ValueError("classification intent run or pins mismatch")
            row_id, batch_id = document.get("input_row_id"), document.get("batch_id")
            artifacts, projection = (
                document.get("artifacts"),
                document.get("projection"),
            )
            codes = document.get("diagnostic_codes")
            if (
                not isinstance(row_id, str)
                or not isinstance(batch_id, str)
                or not isinstance(artifacts, dict)
                or not isinstance(projection, dict)
                or not isinstance(codes, list)
            ):
                raise ValueError("invalid classification intent")
            expected = (
                root
                / "attempts"
                / _segment(attempt_id)
                / "intents"
                / _segment(batch_id)
                / (sha256(row_id.encode("utf-8")) + ".json")
            )
            if path != expected or set(artifacts) != OUTPUT_NAMES:
                raise ValueError("classification intent identity or outputs mismatch")
            try:
                values = tuple(
                    TargetClassificationArtifact(
                        name, base64.b64decode(value, validate=True)
                    )
                    for name, value in artifacts.items()
                )
            except (ValueError, TypeError) as exc:
                raise ValueError("invalid classification intent payload") from exc
            row = TargetClassificationResult(row_id, projection, values, tuple(codes))
            validate_row_artifacts(
                row, run_id=run_id, profile_sha256=self._profile_hash
            )
            result.append((batch_id, row))
        return result

    def seal_attempt(
        self,
        *,
        run_id: str,
        attempt_id: str,
        rows: tuple[tuple[str, str], ...],
        targets: MergedTransactionTargets,
    ) -> str:
        with self._lock:
            if not isinstance(targets, MergedTransactionTargets):
                raise ValueError("classification targets are required")
            if (run_id, attempt_id) not in self._owned_attempts:
                raise ValueError(_OWNERSHIP_ERROR)
            attempt = self._run_root(run_id) / "attempts" / _segment(attempt_id)
            begin = attempt / _BEGIN_NAME
            if not begin.is_file() or object_document(begin.read_bytes()) != {
                "run_id": run_id,
                "attempt_id": attempt_id,
                "pins": self._pins(),
            }:
                raise ValueError(
                    "classification attempt was not started or pins mismatch"
                )
            intents = self._intents(run_id, attempt_id)
            actual = sorted((batch, row.input_row_id) for batch, row in intents)
            if len(rows) != len(set(rows)) or actual != sorted(rows):
                raise ValueError("classification intent set is incomplete")
            paths = sorted((attempt / "intents").glob(_INTENT_GLOB))
            payload = canonical_json_bytes(
                {
                    "run_id": run_id,
                    "attempt_id": attempt_id,
                    "pins": self._pins(),
                    "rows": actual,
                    "targets": asdict(targets),
                    "intents": {
                        p.relative_to(attempt).as_posix(): sha256(p.read_bytes())
                        for p in paths
                    },
                }
            )
            if (attempt / _OUTCOME_NAME).exists():
                raise ValueError(_CLOSED_ERROR)
            _write_same(attempt / _SEAL_NAME, payload)
            return sha256(payload)

    def _seal(self, run_id: str, attempt_id: str) -> bytes:
        attempt = self._run_root(run_id) / "attempts" / _segment(attempt_id)
        path = attempt / _SEAL_NAME
        if not path.is_file():
            raise ValueError("classification attempt is not sealed")
        seal = path.read_bytes()
        document = object_document(seal)
        targets = document.get("targets")
        if "targets" in document:
            try:
                if not isinstance(targets, dict):
                    raise ValueError("invalid targets")
                targets = asdict(MergedTransactionTargets(**targets))
            except (TypeError, ValueError) as exc:
                raise ValueError(_SEAL_TARGETS_ERROR) from exc
        intents = self._intents(run_id, attempt_id)
        paths = sorted((attempt / "intents").glob(_INTENT_GLOB))
        expected: dict[str, object] = {
            "run_id": run_id,
            "attempt_id": attempt_id,
            "pins": self._pins(),
            "rows": [
                list(item)
                for item in sorted((batch, row.input_row_id) for batch, row in intents)
            ],
            "intents": {
                p.relative_to(attempt).as_posix(): sha256(p.read_bytes()) for p in paths
            },
        }
        if "targets" in document:
            expected["targets"] = targets
        if document != expected:
            raise ValueError("classification attempt seal mismatch")
        return seal

    def sealed_targets(
        self, *, run_id: str, attempt_id: str
    ) -> MergedTransactionTargets:
        """Return targets only after validating the complete seal and its pins."""
        with self._lock:
            document = object_document(self._seal(run_id, attempt_id))
            targets = document.get("targets")
            if not isinstance(targets, dict):
                raise ValueError("classification attempt has no sealed targets")
            try:
                return MergedTransactionTargets(**targets)
            except (TypeError, ValueError) as exc:
                raise ValueError(_SEAL_TARGETS_ERROR) from exc

    def commit_attempt(self, *, run_id: str, attempt_id: str) -> None:
        with self._lock:
            if (run_id, attempt_id) not in self._owned_attempts:
                raise ValueError(_OWNERSHIP_ERROR)
            seal = self._seal(run_id, attempt_id)
            attempt = self._run_root(run_id) / "attempts" / _segment(attempt_id)
            _write_same(
                attempt / _OUTCOME_NAME,
                canonical_json_bytes(
                    {"status": "committed", "seal_sha256": sha256(seal)}
                ),
            )

    def abandon_attempt(self, *, run_id: str, attempt_id: str) -> None:
        with self._lock:
            attempt = self._run_root(run_id) / "attempts" / _segment(attempt_id)
            _write_same(
                attempt / _OUTCOME_NAME, canonical_json_bytes({"status": "abandoned"})
            )

    def recover_run(self, *, run_id: str, attempt_id: str) -> tuple[str, ...]:
        """Replay only an explicitly committed and sealed write attempt."""
        with self._lock:
            seal = self._seal(run_id, attempt_id)
            outcome = (
                self._run_root(run_id)
                / "attempts"
                / _segment(attempt_id)
                / _OUTCOME_NAME
            )
            if not outcome.is_file() or object_document(outcome.read_bytes()) != {
                "status": "committed",
                "seal_sha256": sha256(seal),
            }:
                raise ValueError(_COMMIT_ERROR)
            intents = self._intents(run_id, attempt_id)
            for batch_id, result in intents:
                self.publish_result(result, run_id=run_id, batch_id=batch_id)
            return tuple(sorted({result.input_row_id for _, result in intents}))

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
        with self._lock:
            seal = self._seal(run_id, attempt_id)
            targets = MergedTransactionTargets(
                silver_uri, gold_uri, silver_table, gold_table
            )
            if object_document(seal).get("targets") != asdict(targets):
                raise ValueError("classification recovery targets mismatch")
            digest = sha256(seal)
            silver = MergedTransactionMetadata(
                run_id, attempt_id, digest, "silver", silver_table
            )
            gold = MergedTransactionMetadata(
                run_id, attempt_id, digest, "gold", gold_table
            )
            if verify(silver_uri, gold_uri, silver=silver, gold=gold) is not True:
                raise ValueError("classification physical commits are not established")
            attempt = self._run_root(run_id) / "attempts" / _segment(attempt_id)
            _write_same(
                attempt / _OUTCOME_NAME,
                canonical_json_bytes({"status": "committed", "seal_sha256": digest}),
            )
            return self.recover_run(run_id=run_id, attempt_id=attempt_id)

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
                raise ValueError(_FINALIZED_ERROR)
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
            raise ValueError(_DUPLICATE_ROWS_ERROR)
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

    def _committed_intents(
        self,
        run_root: Path,
        run_id: str,
    ) -> list[tuple[str, TargetClassificationResult]]:
        intents: list[tuple[str, TargetClassificationResult]] = []
        seen_attempt = False
        committed_attempt = False
        for attempt in sorted((run_root / "attempts").glob("*")):
            if not attempt.is_dir():
                continue
            seen_attempt = True
            outcome = attempt / _OUTCOME_NAME
            if outcome.is_file() and object_document(outcome.read_bytes()) == {
                "status": "abandoned"
            }:
                continue
            seal = self._seal(run_id, attempt.name)
            if not outcome.is_file() or object_document(outcome.read_bytes()) != {
                "status": "committed",
                "seal_sha256": sha256(seal),
            }:
                raise ValueError(_COMMIT_ERROR)
            committed_attempt = True
            intents.extend(self._intents(run_id, attempt.name))
        if seen_attempt and not committed_attempt:
            raise ValueError(_COMMIT_ERROR)
        return intents

    def _validate_finalization_intents(
        self,
        run_root: Path,
        run_id: str,
        row_ids: set[str],
        expected_row_ids: tuple[str, ...],
    ) -> None:
        intents = self._committed_intents(run_root, run_id)
        intended = {result.input_row_id for _, result in intents}
        if not intended.issubset(row_ids) or not intended.issubset(expected_row_ids):
            raise ValueError(_INCOMPLETE_INTENTS_ERROR)
        for batch_id, result in intents:
            path = _row_root(run_root, result, batch_id) / _ROW_MANIFEST_NAME
            if not path.is_file():
                raise ValueError(_INCOMPLETE_INTENTS_ERROR)
            row_id, hashes = _row_manifest(path, run_root, run_id, self._profile_hash)
            if row_id != result.input_row_id or hashes != {
                artifact.name: sha256(artifact.payload) for artifact in result.artifacts
            }:
                raise ValueError(
                    "classification evidence conflicts with durable intent"
                )

    def finalize_run(
        self, *, run_id: str, expected_row_ids: tuple[str, ...]
    ) -> TargetClassificationArtifactReference:
        with self._lock:
            if len(expected_row_ids) != len(set(expected_row_ids)):
                raise ValueError(_DUPLICATE_ROWS_ERROR)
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
            self._validate_finalization_intents(
                run_root, run_id, row_ids, expected_row_ids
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
