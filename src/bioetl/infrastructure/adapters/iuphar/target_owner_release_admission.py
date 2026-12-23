"""Write-gate eligibility and immutable owner authorization dispositions."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from bioetl.domain.normalization.target_owner_qualification import OwnerAuthorization
from bioetl.domain.normalization.target_owner_review import OwnerReview
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEWER_KIND,
    OwnerAIReviewArtifacts,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    OwnerReviewArtifacts,
    strict_json,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_records import (
    ReviewDecision,
)


def _verify_write_eligibility(
    write: Mapping[str, object],
    admitted: frozenset[str],
    records: Mapping[str, ReviewDecision],
    frozen: Mapping[str, OwnerReview],
    artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts,
) -> None:
    """Keep the explicit write gate restricted to eligible, independently reviewed rows."""
    if isinstance(artifacts, OwnerAIReviewArtifacts):
        run = strict_json(artifacts.ai_run_receipt)
        if (
            not isinstance(run, dict)
            or str(write["write_admission_actor"]).casefold()
            == str(run["primary_csv_reviewer"]).casefold()
        ):
            raise ValueError("AI reviewer cannot self-authorize the write gate")
    eligible = {
        row.decision_id
        for key, row in records.items()
        if row.verdict == "APPROVED"
        and frozen[key].identity_status == "MATCHED_RF112"
        and not _no_op(frozen[key])
    }
    if isinstance(artifacts, OwnerAIReviewArtifacts):
        attestation = strict_json(artifacts.coordinator_attestation)
        if not isinstance(attestation, dict) or attestation.get(
            "identity_eligible_non_noop"
        ) != len(eligible):
            raise ValueError(
                "AI concrete release attestation differs from the actual eligible roster"
            )
    if not admitted <= eligible:
        raise ValueError(
            "Write gate authorizes an unreviewed, ineligible or no-op target"
        )


def _no_op(review: OwnerReview) -> bool:
    return review.request.operation == "ANNOTATE_ACTIVITY" and review.activity is None


def _authorization(
    row: ReviewDecision,
    prior: OwnerReview,
    admitted: frozenset[str],
    review_sha256: str,
    write_sha256: str,
    adjudication: tuple[dict[str, str], str],
    *,
    ai_review: bool = False,
) -> OwnerAuthorization:
    if row.decision_id in admitted:
        verdict = "APPLY"
    elif row.verdict == "REJECT":
        verdict = "REJECT"
    elif row.verdict == "APPROVED" and _no_op(prior):
        verdict = "NO_OP_MULTIFUNCTIONAL"
    elif row.verdict == "APPROVED":
        verdict = (
            "APPROVED_NO_WRITE_GATE"
            if prior.identity_status == "MATCHED_RF112"
            else "IDENTITY_HOLD"
        )
    else:
        verdict = "HOLD"
    return OwnerAuthorization(
        row.decision_id,
        verdict,
        row.evidence_sha256,
        review_sha256,
        write_sha256,
        frozenset(
            {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
        )
        if verdict == "APPLY"
        else frozenset(),
        formal_verdict=row.verdict,
        reason=row.reason,
        reason_source_field=row.reason_source_field,
        supersedes=prior.request.decision_id,
        source_evidence_sha256=prior.request.evidence_hash,
        historical_reason=prior.historical_reason,
        signed_verdicts=MappingProxyType({} if ai_review else adjudication[0]),
        reconciliation_reason=adjudication[1],
        reviewer_kind=AI_REVIEWER_KIND if ai_review else "human-formal-independent",
        ai_scientific_verdicts=MappingProxyType(adjudication[0] if ai_review else {}),
    )
