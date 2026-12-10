"""Durable incomplete/recovery status for one classification evidence run."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, TypeGuard

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._evidence_row_io import object_document, sha256

_RUN_STATUS_NAME = "run-status.json"
_STATUS_ARTIFACT = "bioetl_iuphar_pipeline_evidence_status"

EvidenceRunStatus = Literal[
    "absent", "incomplete", "FAILED", "recovery_required", "complete"
]
EvidenceFailureStage = Literal["publish", "finalize", "repair"]


@dataclass(frozen=True, slots=True)
class TargetClassificationEvidenceInspection:
    """Durable view of one run's evidence completeness after restart."""

    run_id: str
    status: EvidenceRunStatus
    stage: str | None
    reason: str | None
    published_row_ids: tuple[str, ...]
    expected_row_ids: tuple[str, ...]
    profile_sha256: str
    snapshot_manifest_sha256: str

    @property
    def missing_row_ids(self) -> tuple[str, ...]:
        published = set(self.published_row_ids)
        return tuple(
            row_id for row_id in self.expected_row_ids if row_id not in published
        )


def status_path(run_root: Path) -> Path:
    return run_root / _RUN_STATUS_NAME


def clear_status(run_root: Path) -> None:
    path = status_path(run_root)
    if path.exists():
        path.unlink()


def _require_str_list(value: object, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"invalid classification evidence {label}")
    return tuple(value)


def _optional_str(value: object, *, label: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"invalid classification evidence status {label}")
    return value


def _is_marker_status(value: object) -> TypeGuard[EvidenceRunStatus]:
    return value in ("incomplete", "FAILED", "recovery_required")


def read_status_marker(
    run_root: Path,
    *,
    run_id: str,
    mode: str,
    profile_sha256: str,
    snapshot_manifest_sha256: str,
) -> tuple[EvidenceRunStatus, str | None, str | None, tuple[str, ...]]:
    """Read only the incomplete marker, without opening the run publication."""
    path = status_path(run_root)
    if not path.exists():
        return "absent", None, None, ()
    if path.resolve().parent != run_root or not path.is_file():
        raise ValueError("invalid classification evidence status path")
    document = object_document(path.read_bytes())
    identity = {
        "artifact": _STATUS_ARTIFACT,
        "schema_version": 1,
        "pipeline_name": "chembl_target",
        "profile_sha256": profile_sha256,
        "snapshot_manifest_sha256": snapshot_manifest_sha256,
    }
    if {key: document.get(key) for key in identity} != identity or type(
        document.get("schema_version")
    ) is not int:
        raise ValueError("classification evidence status belongs to another profile")
    if document.get("run_id") != run_id or document.get("mode") != mode:
        raise ValueError(
            "classification evidence status belongs to another run or mode"
        )
    status = document.get("status")
    if not _is_marker_status(status):
        raise ValueError("invalid classification evidence status")
    expected = _require_str_list(
        document.get("expected_row_ids"), label="expected rows"
    )
    if len(set(expected)) != len(expected):
        raise ValueError("duplicate expected classification row identity")
    stage = _optional_str(document.get("stage"), label="stage")
    reason = _optional_str(document.get("reason"), label="reason")
    return status, stage, reason, expected


def _flush_file_descriptor(file_descriptor: int) -> None:
    # Keep durability local: adapters must not import control-plane private helpers.
    os.fsync(file_descriptor)


def _sync_directory(path: Path) -> None:
    # Windows cannot open directory handles with os.open().
    if os.name != "posix":
        return
    directory_flag = getattr(os, "O_DIRECTORY", None)
    if not isinstance(directory_flag, int):
        raise AttributeError("POSIX directory synchronization requires O_DIRECTORY")
    file_descriptor = os.open(path, os.O_RDONLY | directory_flag)
    try:
        _flush_file_descriptor(file_descriptor)
    finally:
        os.close(file_descriptor)


def write_incomplete_status(
    *,
    run_root: Path,
    run_id: str,
    mode: str,
    profile_sha256: str,
    snapshot_manifest_sha256: str,
    stage: EvidenceFailureStage,
    reason: str,
    expected_row_ids: tuple[str, ...],
    status: Literal["incomplete", "FAILED", "recovery_required"],
    versions: dict[str, str | None],
) -> TargetClassificationArtifactReference:
    """Record failed evidence work without treating file existence as completion."""
    _, _, _, previous_expected = read_status_marker(
        run_root,
        run_id=run_id,
        mode=mode,
        profile_sha256=profile_sha256,
        snapshot_manifest_sha256=snapshot_manifest_sha256,
    )
    document = {
        "artifact": _STATUS_ARTIFACT,
        "schema_version": 1,
        "pipeline_name": "chembl_target",
        "run_id": run_id,
        "mode": mode,
        "snapshot_manifest_sha256": snapshot_manifest_sha256,
        "profile_sha256": profile_sha256,
        "status": status,
        "stage": stage,
        "reason": reason,
        "expected_row_ids": sorted(set(previous_expected).union(expected_row_ids)),
        **versions,
    }
    payload = canonical_json_bytes(document)
    path = status_path(run_root)
    new_directory = not run_root.is_dir()
    run_root.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=run_root, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            _flush_file_descriptor(handle.fileno())
        temporary.replace(path)
        _sync_directory(run_root)
        if new_directory:
            _sync_directory(run_root.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return TargetClassificationArtifactReference(path.as_uri(), sha256(payload))


__all__ = [
    "EvidenceFailureStage",
    "EvidenceRunStatus",
    "TargetClassificationEvidenceInspection",
    "clear_status",
    "read_status_marker",
    "status_path",
    "write_incomplete_status",
]
