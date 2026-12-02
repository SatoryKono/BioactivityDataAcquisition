"""Durable incomplete/recovery status for one classification evidence run."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationArtifactReference,
)
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._evidence_row_io import object_document, sha256

_RUN_STATUS_NAME = "run-status.json"
_RUN_MANIFEST_NAME = "manifest.json"
_STATUS_ARTIFACT = "bioetl_iuphar_pipeline_evidence_status"

EvidenceRunStatus = Literal[
    "absent", "incomplete", "FAILED", "recovery_required", "complete"
]
EvidenceFailureStage = Literal["publish", "finalize", "repair"]
_INCOMPLETE_STATUSES = frozenset({"incomplete", "FAILED", "recovery_required"})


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


def read_status(
    run_root: Path,
    *,
    profile_sha256: str,
    snapshot_manifest_sha256: str,
) -> tuple[EvidenceRunStatus, str | None, str | None, tuple[str, ...]]:
    path = status_path(run_root)
    if not path.is_file():
        if (run_root / _RUN_MANIFEST_NAME).is_file():
            return "complete", None, None, ()
        return "absent", None, None, ()
    document = object_document(path.read_bytes())
    if (
        document.get("artifact") != _STATUS_ARTIFACT
        or document.get("schema_version") != 1
        or document.get("run_id") is None
        or document.get("profile_sha256") != profile_sha256
        or document.get("snapshot_manifest_sha256") != snapshot_manifest_sha256
    ):
        raise ValueError("classification evidence status belongs to another profile")
    status = document.get("status")
    if status not in _INCOMPLETE_STATUSES:
        raise ValueError("invalid classification evidence status")
    expected = _require_str_list(
        document.get("expected_row_ids"), label="expected rows"
    )
    stage = _optional_str(document.get("stage"), label="stage")
    reason = _optional_str(document.get("reason"), label="reason")
    return status, stage, reason, expected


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
    completed = run_root / _RUN_MANIFEST_NAME
    if completed.exists():
        return TargetClassificationArtifactReference(
            completed.as_uri(), sha256(completed.read_bytes())
        )
    _, _, _, previous_expected = read_status(
        run_root,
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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)
    return TargetClassificationArtifactReference(path.as_uri(), sha256(payload))


__all__ = [
    "EvidenceFailureStage",
    "EvidenceRunStatus",
    "TargetClassificationEvidenceInspection",
    "clear_status",
    "read_status",
    "status_path",
    "write_incomplete_status",
]
