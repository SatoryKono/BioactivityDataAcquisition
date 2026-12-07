"""Typed request and journal record for isolated candidate qualification."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict

from iuphar_target_class.models import RunProvenance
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
    frozen_inputs: str
    frozen_inputs_sha256: str
    stage0_manifest: str
    stage0_manifest_sha256: str
    stage0_cohort_source: str
    raw_profile: NotRequired[str]
    raw_profile_sha256: NotRequired[str]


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
    frozen_inputs: Path
    frozen_inputs_sha256: str
    stage0_manifest: Path
    stage0_manifest_sha256: str
    stage0_cohort_source: str
    raw_profile: Path | None = None
    raw_profile_sha256: str | None = None
