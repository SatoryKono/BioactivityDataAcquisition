"""Replay a saved, pinned EX-007 qualification without granting admission."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from bioetl.infrastructure.adapters.iuphar import (
    load_isolated_extended_qualification,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    collect_target_candidate_dependencies,
)
from iuphar_target_class.candidate_projection_validation import (
    validate_saved_candidate_projections,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline_io import (
    read_bioetl_target_kernel_csv_v2,
    render_isolated_candidate_qualification,
)
from iuphar_target_class.reference_catalog import Limits


class QualificationProvenance(TypedDict):
    snapshot_id: str
    normalization_version: str | None
    rules_version: str | None
    schema_version: str | None
    retrieved_at: str
    run_started_at: str
    matching_policy_version: str | None


class QualificationLimits(TypedDict):
    max_records: int
    max_candidates: int


class CandidateQualificationRecord(TypedDict):
    profile: str
    profile_sha256: str
    cohort: str
    cohort_sha256: str
    output: str
    output_sha256: str
    limits: QualificationLimits
    provenance: QualificationProvenance
    run_id: str
    target_kind: str
    snapshot_sha256: str


@dataclass(frozen=True, slots=True)
class CandidateQualificationInput:
    """Externally pinned candidate, cohort, and persisted qualification bytes."""

    profile: Path
    profile_sha256: str
    cohort: Path
    cohort_sha256: str
    output: Path
    output_sha256: str
    limits: Limits
    provenance: RunProvenance
    run_id: str
    target_kind: str


def add_candidate_qualification(
    workspace: Path,
    dependencies: dict[str, str],
    request: CandidateQualificationInput | None,
) -> CandidateQualificationRecord | None:
    """Verify an optional qualification and add its pinned dependencies."""
    if request is None:
        return None
    qualification, candidate_dependencies = verify_candidate_qualification(
        workspace, request
    )
    for name, digest in candidate_dependencies.items():
        if name in dependencies and dependencies[name] != digest:
            raise ValueError("target dependency changed during collection")
        dependencies[name] = digest
    return qualification


def _read_pinned(path: Path, digest: str) -> bytes:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("candidate qualification dependency digest mismatch")
    return raw


def verify_candidate_qualification(
    workspace: Path, request: CandidateQualificationInput
) -> tuple[CandidateQualificationRecord, dict[str, str]]:
    """Replay the output from a separately pinned cohort and verified candidate.

    The expected IDs and scopes come from the cohort and matcher, not from the
    saved output. External pins establish integrity, not curator acceptance.
    """
    root = workspace.resolve(strict=True)
    profile = _local_path(root, str(request.profile), base=root)
    cohort = _local_path(root, str(request.cohort), base=root)
    output = _local_path(root, str(request.output), base=root)
    dependencies = collect_target_candidate_dependencies(
        workspace=root, profile=profile, profile_sha256=request.profile_sha256
    )
    cohort_bytes = _read_pinned(cohort, request.cohort_sha256)
    output_bytes = _read_pinned(output, request.output_sha256)
    for path, digest in (
        (cohort, request.cohort_sha256),
        (output, request.output_sha256),
    ):
        relative = path.relative_to(root).as_posix()
        if relative in dependencies and dependencies[relative] != digest:
            raise ValueError("candidate qualification dependencies overlap")
        dependencies[relative] = digest
    candidate = load_isolated_extended_qualification(
        profile,
        request.profile_sha256,
        usage="isolated_qualification",
        limits=request.limits,
    )
    rows = read_bioetl_target_kernel_csv_v2(
        cohort_bytes,
        source_path=cohort.relative_to(root).as_posix(),
        target_kind=request.target_kind,
    )
    validate_saved_candidate_projections(
        output_bytes,
        rows,
        snapshot=candidate.snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
    )
    expected = render_isolated_candidate_qualification(
        rows,
        snapshot=candidate.snapshot,
        source_snapshot=candidate.candidate.snapshot_bytes,
        provenance=request.provenance,
        run_id=request.run_id,
    )
    if output_bytes != expected:
        raise ValueError(
            "saved candidate qualification differs from independent replay"
        )
    provenance = request.provenance
    record: CandidateQualificationRecord = {
        "profile": profile.relative_to(root).as_posix(),
        "profile_sha256": request.profile_sha256,
        "cohort": cohort.relative_to(root).as_posix(),
        "cohort_sha256": request.cohort_sha256,
        "output": output.relative_to(root).as_posix(),
        "output_sha256": request.output_sha256,
        "limits": {
            "max_records": request.limits.max_records,
            "max_candidates": request.limits.max_candidates,
        },
        "provenance": {
            "snapshot_id": provenance.snapshot_id,
            "normalization_version": provenance.normalization_version,
            "rules_version": provenance.rules_version,
            "schema_version": provenance.schema_version,
            "retrieved_at": provenance.retrieved_at,
            "run_started_at": provenance.run_started_at,
            "matching_policy_version": provenance.matching_policy_version,
        },
        "run_id": request.run_id,
        "target_kind": request.target_kind,
        "snapshot_sha256": candidate.candidate.snapshot_sha256,
    }
    return record, dict(sorted(dependencies.items()))


def qualification_from_record(
    record: CandidateQualificationRecord,
) -> CandidateQualificationInput:
    """Reconstruct the pinned replay request from a persisted journal."""
    return CandidateQualificationInput(
        profile=Path(record["profile"]),
        profile_sha256=record["profile_sha256"],
        cohort=Path(record["cohort"]),
        cohort_sha256=record["cohort_sha256"],
        output=Path(record["output"]),
        output_sha256=record["output_sha256"],
        limits=Limits(**record["limits"]),
        provenance=RunProvenance(**record["provenance"]),
        run_id=record["run_id"],
        target_kind=record["target_kind"],
    )
