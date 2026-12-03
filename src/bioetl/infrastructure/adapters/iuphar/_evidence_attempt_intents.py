"""Load and validate durable classification attempt intents."""

from __future__ import annotations

import base64
import hashlib
from typing import TYPE_CHECKING

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifact,
    TargetClassificationResult,
)

from ._evidence_row_io import object_document, segment
from ._evidence_validation import validate_row_artifacts
from .snapshot_loader import OUTPUT_NAMES

if TYPE_CHECKING:
    from .evidence_store import LocalTargetClassificationEvidenceStore

_INTENT_GLOB = "*/*.json"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def load_intents(
    store: LocalTargetClassificationEvidenceStore, run_id: str, attempt_id: str
) -> list[tuple[str, TargetClassificationResult]]:
    """Load and validate the durable intents for an attempt."""
    root = store._run_root(run_id)
    result = []
    for path in sorted(
        (root / "attempts" / segment(attempt_id) / "intents").glob(_INTENT_GLOB)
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
            / segment(attempt_id)
            / "intents"
            / segment(batch_id)
            / (_sha256(row_id.encode("utf-8")) + ".json")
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
