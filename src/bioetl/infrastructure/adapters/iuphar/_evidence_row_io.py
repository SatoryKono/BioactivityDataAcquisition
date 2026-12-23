"""Row-scoped publish and verification helpers for classification evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationResult,
)
from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
    read_existing_bytes,
)

from .snapshot_loader import OUTPUT_NAMES

_ROW_MANIFEST_NAME = "row-manifest.json"


def sha256(payload: bytes) -> str:
    """Return the lowercase SHA-256 digest of the artifact bytes."""
    return hashlib.sha256(payload).hexdigest()


def require_sha256(value: object) -> str:
    """Validate a digest before comparing it with an artifact hash."""
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected a lowercase SHA-256 digest")
    return value


def object_document(payload: bytes) -> dict[str, object]:
    """Decode a UTF-8 JSON object and reject duplicate keys."""

    def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = item
        return result

    value = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_pairs)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def checked_bytes(path: Path, expected_sha256: str) -> bytes:
    """Read an artifact and verify its contents against the expected digest."""
    payload = path.read_bytes()
    if sha256(payload) != require_sha256(expected_sha256):
        raise ValueError("IUPHAR artifact digest mismatch")
    return payload


def segment(value: str) -> str:
    """Validate a run or batch identifier for use as a single path segment."""
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", value) is None:
        raise ValueError("invalid classification run or batch path segment")
    return value


def write_same(path: Path, payload: bytes) -> None:
    """Publish immutable bytes or verify an identical earlier publication."""
    existing = read_existing_bytes(path, trusted_base=path.parent)
    if existing is None:
        if publish_bytes_if_absent(path, payload, trusted_base=path.parent):
            return
        # A competing writer may have published since the initial read.
        existing = read_existing_bytes(path, trusted_base=path.parent)
        if existing is None:
            raise FileNotFoundError(path)
    if existing != payload:
        raise ValueError("conflicting immutable classification artifact")


def row_root(run_root: Path, result: TargetClassificationResult, batch_id: str) -> Path:
    """Validate the output names and derive the row directory from its identity."""
    row_key = sha256(result.input_row_id.encode("utf-8"))
    path = run_root / "batches" / segment(batch_id) / "rows" / row_key
    if not path.resolve().is_relative_to(run_root):
        raise ValueError("classification row path escapes artifact root")
    names = [artifact.name for artifact in result.artifacts]
    if len(names) != len(set(names)) or set(names) != OUTPUT_NAMES:
        raise ValueError("classification evidence needs all six unique outputs")
    return path


def publish_files(
    result: TargetClassificationResult,
    row_root_path: Path,
    run_root: Path,
    *,
    write: Callable[[Path, bytes], None] = write_same,
) -> None:
    """Write the row artifacts after checking each path against the run root."""
    for artifact in result.artifacts:
        path = row_root_path / artifact.name
        if not path.resolve().is_relative_to(run_root):
            raise ValueError("classification artifact path escapes run root")
        write(path, artifact.payload)


def row_manifest(
    path: Path, run_root: Path, run_id: str, profile_hash: str
) -> tuple[str, dict[str, str]]:
    """Validate the run, profile and output digests recorded for one row."""
    if not path.resolve().is_relative_to(run_root):
        raise ValueError("classification manifest path escapes run root")
    manifest = object_document(path.read_bytes())
    if (
        manifest.get("run_id") != run_id
        or manifest.get("profile_sha256") != profile_hash
    ):
        raise ValueError("classification row belongs to another run or profile")
    row_id, raw_hashes = manifest.get("input_row_id"), manifest.get("artifact_sha256")
    if not isinstance(row_id, str) or not isinstance(raw_hashes, dict):
        raise ValueError("invalid classification row manifest")
    if set(raw_hashes) != OUTPUT_NAMES:
        raise ValueError("classification row evidence is incomplete")
    return row_id, {name: require_sha256(value) for name, value in raw_hashes.items()}


def verified_artifacts(
    path: Path, run_root: Path, hashes: dict[str, str]
) -> dict[str, str]:
    """Verify the row files and return their run-relative paths and digests."""
    artifacts: dict[str, str] = {}
    for name, digest in hashes.items():
        target = path.parent / name
        if not target.resolve().is_relative_to(run_root):
            raise ValueError("classification evidence path escapes run root")
        checked_bytes(target, digest)
        artifacts[target.relative_to(run_root).as_posix()] = digest
    artifacts[path.relative_to(run_root).as_posix()] = sha256(path.read_bytes())
    return artifacts


__all__ = [
    "checked_bytes",
    "object_document",
    "publish_files",
    "require_sha256",
    "row_manifest",
    "row_root",
    "segment",
    "sha256",
    "verified_artifacts",
    "write_same",
]
