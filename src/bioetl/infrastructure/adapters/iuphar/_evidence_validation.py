"""Verify row bindings and complete classification evidence publications."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
    TargetClassificationResult,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from . import _evidence_recovery as _recovery
from ._evidence_row_io import checked_bytes, object_document, sha256
from ._manifest import decode_json

if TYPE_CHECKING:
    from pathlib import Path

    from .evidence_store import LocalTargetClassificationEvidenceStore

RUN_MANIFEST_NAME = "manifest.json"
_RUN_ARTIFACT = "bioetl_iuphar_pipeline_evidence"


def _known_evidence(value: object, run_id: str, row_id: str) -> set[str]:
    if not isinstance(value, list):
        raise ValueError("classification evidence must be a JSON array")
    identifiers: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("invalid classification evidence record")
        if item.get("run_id") != run_id or item.get("input_row_id") != row_id:
            raise ValueError("classification evidence belongs to another run or row")
        identifier = item.get("evidence_id")
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in identifiers
        ):
            raise ValueError("invalid or duplicate classification evidence identity")
        identifiers.add(identifier)
    return identifiers


def _classification_row(rows: object, row_id: str) -> dict[str, object]:
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("expected exactly one classification artifact row")
    row = rows[0]
    if row.get("input_row_id") != row_id:
        raise ValueError("classification artifact belongs to another source row")
    return row


def validate_row_artifacts(
    result: TargetClassificationResult, *, run_id: str, profile_sha256: str
) -> None:
    if result.projection.get("target_class_profile_sha256") != profile_sha256:
        raise ValueError("classification result belongs to another profile")
    contents = {
        artifact.name: decode_json(artifact.payload) for artifact in result.artifacts
    }
    row = _classification_row(contents["classification.json"], result.input_row_id)
    known = _known_evidence(contents["evidence.json"], run_id, result.input_row_id)
    for key in ("match_evidence_ids", "local_evidence_ids"):
        references = row.get(key, [])
        if not isinstance(references, list) or any(
            item not in known for item in references
        ):
            raise ValueError("unresolvable classification evidence reference")


def manifest_identity(
    store: LocalTargetClassificationEvidenceStore, run_id: str
) -> dict[str, object]:
    return {
        "artifact": _RUN_ARTIFACT,
        "schema_version": 1,
        "pipeline_name": "chembl_target",
        "run_id": run_id,
        "status": "complete",
        **store._pins(),
    }


def manifest_bytes(
    identity: dict[str, object], row_ids: set[str], artifacts: dict[str, str]
) -> bytes:
    return canonical_json_bytes(
        {
            **identity,
            "row_count": len(row_ids),
            "input_row_ids": sorted(row_ids),
            "artifact_sha256": artifacts,
        }
    )


def verify_existing_manifest(
    store: LocalTargetClassificationEvidenceStore,
    run_root: Path,
    run_id: str,
    *,
    minimum_row_ids: tuple[str, ...],
    reference: TargetClassificationArtifactReference | None = None,
) -> tuple[TargetClassificationArtifactReference, tuple[str, ...]] | None:
    """Verify a publication against its durable data and optional known digest."""
    path = run_root / RUN_MANIFEST_NAME
    if not path.exists() and reference is None:
        return None
    if path.resolve().parent != run_root or not path.is_file():
        raise ValueError("classification evidence manifest is missing or invalid")
    if reference is not None and reference.uri != path.as_uri():
        raise ValueError("classification evidence manifest reference mismatch")
    payload = (
        path.read_bytes()
        if reference is None
        else checked_bytes(path, reference.sha256)
    )
    document = object_document(payload)
    identity = manifest_identity(store, run_id)
    if any(document.get(key) != value for key, value in identity.items()):
        raise ValueError("classification evidence manifest identity or pins mismatch")
    row_ids, artifacts = store._collect_rows(run_root, run_id)
    if not row_ids.issuperset(minimum_row_ids):
        raise ValueError("classification evidence repair expected rows drifted")
    rows = tuple(sorted(row_ids))
    _recovery.validate_finalization_intents(store, run_root, run_id, row_ids, rows)
    if payload != manifest_bytes(identity, row_ids, artifacts):
        raise ValueError(
            "classification evidence manifest differs from verified artifacts"
        )
    return TargetClassificationArtifactReference(path.as_uri(), sha256(payload)), rows
