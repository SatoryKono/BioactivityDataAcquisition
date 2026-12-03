"""Durable attempt intents, sealing and verified recovery for IUPHAR evidence."""

from __future__ import annotations

import base64
from dataclasses import asdict
from typing import TYPE_CHECKING

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationResult,
)
from bioetl.domain.types.merged_transaction import (
    MergedTransactionTargets,
)
from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._evidence_row_io import object_document, row_root, segment
from ._evidence_validation import validate_row_artifacts
from ._manifest import sha256
from .snapshot_loader import OUTPUT_NAMES

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

_segment = segment
_row_root = row_root
_RUN_MANIFEST_NAME = "manifest.json"
_BEGIN_NAME = "begin.json"
_SEAL_NAME = "seal.json"
_OUTCOME_NAME = "outcome.json"
_INTENT_GLOB = "*/*.json"
_OWNERSHIP_ERROR = "classification write ownership is not established"
_CLOSED_ERROR = "classification attempt is closed"
_FINALIZED_ERROR = "classification run is already finalized"
_ATTEMPTS_PATH_ERROR = "classification attempts path is invalid"


def list_attempt_ids(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str
) -> tuple[str, ...]:
    """Enumerate durable attempts without accepting foreign or malformed pins."""
    with store._lock:
        root = store._run_root(run_id) / "attempts"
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
                "pins": store._pins(),
            }:
                raise ValueError("classification attempt identity or pins mismatch")
            ids.append(attempt_id)
        return tuple(ids)


def begin_attempt(
    store: LocalTargetClassificationEvidenceStore, *, run_id: str, attempt_id: str
) -> None:
    """Create and claim a durable attempt with the current pins."""
    with store._lock:
        root = store._run_root(run_id)
        if (root / _RUN_MANIFEST_NAME).exists():
            raise ValueError(_FINALIZED_ERROR)
        attempt = root / "attempts" / _segment(attempt_id)
        if not attempt.resolve().is_relative_to(root):
            raise ValueError("classification attempt path escapes run root")
        if (attempt / _SEAL_NAME).exists() or (attempt / _OUTCOME_NAME).exists():
            raise ValueError(_CLOSED_ERROR)
        identity = (run_id, attempt_id)
        begin = attempt / _BEGIN_NAME
        payload = canonical_json_bytes(
            {"run_id": run_id, "attempt_id": attempt_id, "pins": store._pins()}
        )
        if identity in store._owned_attempts:
            store._write_same(begin, payload)
        elif publish_bytes_if_absent(begin, payload, trusted_base=root):
            store._owned_attempts.add(identity)
        else:
            raise ValueError(_OWNERSHIP_ERROR)


def prepare_result(
    store: LocalTargetClassificationEvidenceStore,
    result: TargetClassificationResult,
    *,
    run_id: str,
    batch_id: str,
    attempt_id: str,
) -> None:
    """Persist a complete immutable intent before the data write begins."""
    with store._lock:
        if (run_id, attempt_id) not in store._owned_attempts:
            raise ValueError(_OWNERSHIP_ERROR)
        root = store._run_root(run_id)
        _row_root(root, result, batch_id)
        validate_row_artifacts(
            result, run_id=run_id, profile_sha256=store._profile_hash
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
                "pins": store._pins(),
            }
        )
        store._write_same(path, payload)


def _intents(
    store: LocalTargetClassificationEvidenceStore, run_id: str, attempt_id: str
) -> list[tuple[str, TargetClassificationResult]]:
    """Load and validate the durable intents for an attempt."""
    root = store._run_root(run_id)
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
            or document.get("pins") != store._pins()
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
        validate_row_artifacts(row, run_id=run_id, profile_sha256=store._profile_hash)
        result.append((batch_id, row))
    return result


def seal_attempt(
    store: LocalTargetClassificationEvidenceStore,
    *,
    run_id: str,
    attempt_id: str,
    rows: tuple[tuple[str, str], ...],
    targets: MergedTransactionTargets,
) -> str:
    """Seal the complete intent set and transaction targets; return its hash."""
    with store._lock:
        if not isinstance(targets, MergedTransactionTargets):
            raise ValueError("classification targets are required")
        if (run_id, attempt_id) not in store._owned_attempts:
            raise ValueError(_OWNERSHIP_ERROR)
        attempt = store._run_root(run_id) / "attempts" / _segment(attempt_id)
        begin = attempt / _BEGIN_NAME
        if not begin.is_file() or object_document(begin.read_bytes()) != {
            "run_id": run_id,
            "attempt_id": attempt_id,
            "pins": store._pins(),
        }:
            raise ValueError("classification attempt was not started or pins mismatch")
        intents = store._intents(run_id, attempt_id)
        actual = sorted((batch, row.input_row_id) for batch, row in intents)
        if len(rows) != len(set(rows)) or actual != sorted(rows):
            raise ValueError("classification intent set is incomplete")
        paths = sorted((attempt / "intents").glob(_INTENT_GLOB))
        payload = canonical_json_bytes(
            {
                "run_id": run_id,
                "attempt_id": attempt_id,
                "pins": store._pins(),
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
        store._write_same(attempt / _SEAL_NAME, payload)
        return sha256(payload)
