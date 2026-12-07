"""Bounded check builders for control-plane retention evidence."""

from __future__ import annotations

from datetime import datetime

from bioetl.application.observability.control_plane_evidence.checks import (
    EvidenceCheckResult,
)
from bioetl.application.observability.control_plane_evidence.persistence_profile import (
    STRICT_PERSISTENCE_PROFILES,
    resolve_persistence_profile,
)
from bioetl.domain.control_plane import (
    ControlPlaneArtifactLifecycleDecision,
    ControlPlaneArtifactRef,
    ControlPlaneArtifactSurface,
    RunManifest,
)


def retention_evidence_checks(
    manifest: RunManifest,
    artifacts: tuple[ControlPlaneArtifactRef, ...],
    *,
    cutoff: datetime,
) -> tuple[EvidenceCheckResult, ...]:
    """Build explicit retention, evidence-floor, and archive results."""
    required_profile, profile_valid = resolve_persistence_profile(manifest)
    delete_count = sum(
        artifact.decision is ControlPlaneArtifactLifecycleDecision.DELETE
        for artifact in artifacts
    )
    return (
        _retention_policy_check(delete_count),
        _evidence_floor_check(
            required_profile,
            protected=_evidence_floor_protected(artifacts),
            profile_valid=profile_valid,
            stale=manifest.created_at < cutoff,
        ),
        _required_evidence_check(
            artifacts,
            required_profile=required_profile,
            profile_valid=profile_valid,
        ),
        _snapshot_evidence_check(
            manifest,
            artifacts,
            required_profile=required_profile,
            profile_valid=profile_valid,
        ),
        _archive_applicability_check(manifest),
    )


def _archive_applicability_check(manifest: RunManifest) -> EvidenceCheckResult:
    """Require an explicit referenced policy before declaring archive N/A."""
    policy = manifest.launch_context.get("archive_policy")
    if isinstance(policy, dict):
        reference = policy.get("policy_ref")
        if (
            policy.get("required") is False
            and isinstance(reference, str)
            and reference.strip()
        ):
            return EvidenceCheckResult(
                "archive",
                "OK",
                "archive_not_applicable",
                "N/A: the manifest records a referenced policy with archive not required.",
            )
    return EvidenceCheckResult(
        "archive",
        "UNKNOWN",
        "archive_evidence_not_recorded",
        "The local lifecycle plan does not attest external archive availability; "
        "no referenced not-required policy was recorded.",
    )


def _evidence_floor_protected(
    artifacts: tuple[ControlPlaneArtifactRef, ...],
) -> bool:
    return any(
        reason.startswith("evidence_floor:")
        for artifact in artifacts
        for reason in artifact.protected_by
    )


def _missing_surfaces(
    artifacts: tuple[ControlPlaneArtifactRef, ...],
    *,
    required_profile: str,
    profile_valid: bool,
) -> list[str]:
    required = {ControlPlaneArtifactSurface.RUN_MANIFEST}
    if not profile_valid or required_profile == "forensic_grade":
        required.update(
            {
                ControlPlaneArtifactSurface.EFFECTIVE_CONFIG,
                ControlPlaneArtifactSurface.RUN_LEDGER,
                ControlPlaneArtifactSurface.LINEAGE,
            }
        )
    elif required_profile == "replay_ready":
        required.add(ControlPlaneArtifactSurface.EFFECTIVE_CONFIG)
    present = {artifact.surface for artifact in artifacts}
    return sorted(surface.value for surface in required - present)


def _retention_policy_check(delete_count: int) -> EvidenceCheckResult:
    if delete_count:
        return EvidenceCheckResult(
            "retention_policy",
            "ERROR",
            "retention_delete_candidates_present",
            f"{delete_count} selected-run artifacts are delete candidates.",
        )
    return EvidenceCheckResult(
        "retention_policy",
        "OK",
        "retention_policy_satisfied",
        "Selected-run artifacts are retained by the current dry-run policy.",
    )


def _evidence_floor_check(
    required_profile: str,
    *,
    protected: bool,
    profile_valid: bool,
    stale: bool,
) -> EvidenceCheckResult:
    if not profile_valid:
        return EvidenceCheckResult(
            "evidence_floor",
            "ERROR",
            "retention_persistence_profile_unsupported",
            "Retention validation rejects an unsupported persistence profile.",
        )
    if required_profile not in STRICT_PERSISTENCE_PROFILES:
        return EvidenceCheckResult(
            "evidence_floor",
            "OK",
            "reproducibility_evidence_floor_satisfied",
            "No strict replay evidence floor is declared for this run.",
        )
    if not stale:
        return EvidenceCheckResult(
            "evidence_floor",
            "OK",
            "reproducibility_evidence_within_retention",
            "Strict replay evidence remains inside the retention window.",
        )
    if protected:
        return EvidenceCheckResult(
            "evidence_floor",
            "OK",
            "reproducibility_evidence_floor_satisfied",
            f"The {required_profile} evidence floor is protected.",
        )
    return EvidenceCheckResult(
        "evidence_floor",
        "ERROR",
        "reproducibility_evidence_floor_unprotected",
        f"The {required_profile} evidence floor lacks planner protection.",
    )


def _required_evidence_check(
    artifacts: tuple[ControlPlaneArtifactRef, ...],
    *,
    required_profile: str,
    profile_valid: bool,
) -> EvidenceCheckResult:
    missing_surfaces = _missing_surfaces(
        artifacts,
        required_profile=required_profile,
        profile_valid=profile_valid,
    )
    if missing_surfaces:
        return EvidenceCheckResult(
            "required_evidence",
            "ERROR",
            "required_evidence_surfaces_missing",
            "Missing lifecycle evidence surfaces: " + ", ".join(missing_surfaces),
        )
    return EvidenceCheckResult(
        "required_evidence",
        "OK",
        "required_evidence_surfaces_present",
        "Required lifecycle evidence surfaces are represented in the plan.",
    )


def _snapshot_evidence_check(
    manifest: RunManifest,
    artifacts: tuple[ControlPlaneArtifactRef, ...],
    *,
    required_profile: str,
    profile_valid: bool,
) -> EvidenceCheckResult:
    if not profile_valid:
        return EvidenceCheckResult(
            "snapshot_evidence",
            "ERROR",
            "retention_persistence_profile_unsupported",
            "Snapshot requirements cannot be evaluated for an unsupported profile.",
        )
    if required_profile not in STRICT_PERSISTENCE_PROFILES:
        return EvidenceCheckResult(
            "snapshot_evidence",
            "OK",
            "snapshot_evidence_not_required",
            "The degraded observable profile does not require snapshot evidence.",
        )
    snapshot_ids = {
        snapshot.snapshot_id
        for source in manifest.source_refs
        for snapshot in source.input_snapshots
    }
    if not snapshot_ids:
        return EvidenceCheckResult(
            "snapshot_evidence",
            "ERROR",
            "manifest_snapshot_evidence_missing",
            "The strict persistence profile requires manifest input snapshots.",
        )
    observed_snapshot_ids = {
        artifact.artifact_id
        for artifact in artifacts
        if artifact.surface
        in (
            ControlPlaneArtifactSurface.CACHED_BRONZE,
            ControlPlaneArtifactSurface.REFERENCE_INPUT,
        )
        and artifact.artifact_id in snapshot_ids
    }
    missing_count = len(snapshot_ids - observed_snapshot_ids)
    if missing_count == 0:
        return EvidenceCheckResult(
            "snapshot_evidence",
            "OK",
            "snapshot_lifecycle_evidence_present",
            "The lifecycle plan contains every manifested input snapshot.",
        )
    return EvidenceCheckResult(
        "snapshot_evidence",
        "UNKNOWN",
        "snapshot_lifecycle_evidence_incomplete",
        f"Missing input snapshot lifecycle evidence count: {missing_count}.",
    )


__all__ = ["retention_evidence_checks"]
