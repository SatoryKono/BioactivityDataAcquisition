"""Row-scoped publish and verification helpers for classification evidence."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationResult,
)
from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)

from ._manifest import checked_bytes, object_document, require_sha256, sha256
from .snapshot_loader import OUTPUT_NAMES

_ROW_MANIFEST_NAME = "row-manifest.json"


def segment(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", value) is None:
        raise ValueError("invalid classification run or batch path segment")
    return value


def write_same(path: Path, payload: bytes) -> None:
    if not publish_bytes_if_absent(path, payload, trusted_base=path.parent):
        if path.read_bytes() != payload:
            raise ValueError("conflicting immutable classification artifact")


def row_root(run_root: Path, result: TargetClassificationResult, batch_id: str) -> Path:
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
    for artifact in result.artifacts:
        path = row_root_path / artifact.name
        if not path.resolve().is_relative_to(run_root):
            raise ValueError("classification artifact path escapes run root")
        write(path, artifact.payload)


def row_manifest(
    path: Path, run_root: Path, run_id: str, profile_hash: str
) -> tuple[str, dict[str, str]]:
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
    "publish_files",
    "row_manifest",
    "row_root",
    "segment",
    "verified_artifacts",
    "write_same",
]
