"""Named RF-003 verdicts derived from the frozen owner-decision registry."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

from bioetl.domain.normalization.target_ec_decision import valid_ec_decision

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_classification_correction_contract import (
        CandidateCorrection,
    )
    from bioetl.domain.normalization.target_owner_review import OwnerReview

OWNER_DECISION_REVIEWER: Final = "owner-decision-source"
OWNER_INSTRUCTION: Final = "OWNER-INSTRUCTION-2026-12-24"
_RF112_REJECT: Final = "UNIPROT_IDMAPPING_ABSENT"
# Live ChEMBL EC for this signed Multifunctional row is conflicting_activity_name.
_EC_HOLD: Final = {"CHEMBL5725068": "ADR_066_CONFLICTING_ACTIVITY_NAME"}
_APPLY_ROLES: Final = (
    "independent_reviewer",
    "owner",
    "scientific_reviewer",
    "write_admission",
)


def annotation_base_ok(row: Mapping[str, object]) -> bool:
    """ADR-066 annotation keeps Multifunctional when the EC mixture is verified."""
    return (
        row.get("target_working_subclass") == "Multifunctional"
        and row.get("ec_assignment_status") == "multiple_groups"
        and valid_ec_decision(row)
    )


def _identity_verdict(review: OwnerReview) -> tuple[str, str] | None:
    """Return the RF-112 identity refusal, if the source identity is not matched."""
    if review.identity_status == _RF112_REJECT:
        return "REJECT", _RF112_REJECT
    if review.identity_status != "MATCHED_RF112":
        return "HOLD", review.identity_status
    return None


def _ec_verdict(review: OwnerReview) -> tuple[str, str] | None:
    """Hold the signed Multifunctional row whose live EC name conflicts."""
    held = _EC_HOLD.get(review.request.target_id)
    if held is None:
        return None
    return "HOLD", held


def _activity_verdict(review: OwnerReview) -> tuple[str, str] | None:
    """Hold ADR-066 rows whose activity annotation is missing or out of scope."""
    request = review.request
    if request.operation == "ANNOTATE_ACTIVITY" and review.activity is None:
        return "HOLD", "NO_OP_MULTIFUNCTIONAL"
    if (
        request.previous_working_subclass == "Multifunctional"
        and request.operation != "ANNOTATE_ACTIVITY"
    ):
        return "HOLD", "ADR_066_MULTIFUNCTIONAL"
    return None


def _sync_conflict(request: CandidateCorrection) -> bool:
    """True when a sync decision is outside the canonical unassigned baseline."""
    return request.operation == "SYNC_WORKING_SUBCLASS" and (
        request.previous_status != "unassigned"
        or request.previous_decision_status != "resolved"
    )


def _correction_conflict(request: CandidateCorrection) -> bool:
    """True when a subclass correction still sits on a conflicting source row."""
    return (
        request.operation == "CORRECT_SUBCLASS"
        and request.previous_status == "conflicting"
    )


def _conflict_verdict(review: OwnerReview) -> tuple[str, str] | None:
    """Hold sync and correction rows that still require review."""
    request = review.request
    if _sync_conflict(request) or _correction_conflict(request):
        return "HOLD", "CONFLICT_REQUIRES_REVIEW"
    return None


def qualify_owner_review(review: OwnerReview) -> tuple[str, str]:
    """Return the named APPLY, HOLD or REJECT verdict for one owner decision."""
    for decide in (
        _identity_verdict,
        _ec_verdict,
        _activity_verdict,
        _conflict_verdict,
    ):
        verdict = decide(review)
        if verdict is not None:
            return verdict
    return "APPLY", "OWNER_DECISION_ADMITTED"


def qualification_record(review: OwnerReview) -> dict[str, object]:
    """Build one deterministic named verdict bound to the prior decision."""
    verdict, reason = qualify_owner_review(review)
    request = review.request
    blocked = [] if verdict == "APPLY" else [request.evidence_hash]
    return {
        "activity": review.activity,
        "approved_label": review.approved_label,
        "blocked_evidence": blocked,
        "decision_id": f"RF003:v2:{request.target_id}",
        "identity_status": review.identity_status,
        "operation": request.operation,
        "previous_class": request.previous_class,
        "previous_decision_status": request.previous_decision_status,
        "previous_status": request.previous_status,
        "previous_subclasses": sorted(request.previous_subclasses),
        "previous_working_subclass": request.previous_working_subclass,
        "reason": reason,
        "roles": list(_APPLY_ROLES) if verdict == "APPLY" else [],
        "supersedes": request.decision_id,
        "target_id": request.target_id,
        "verdict": verdict,
    }


def qualification_ledger(reviews: Mapping[str, OwnerReview]) -> bytes:
    """Serialize all named verdicts in target order with a trailing newline."""
    if len(reviews) != 979:
        raise ValueError("Incomplete owner qualification")
    lines = [
        json.dumps(
            qualification_record(reviews[key]),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        for key in sorted(reviews)
    ]
    return ("\n".join(lines) + "\n").encode()


def qualification_sha256(reviews: Mapping[str, OwnerReview]) -> str:
    """Return the SHA-256 of the derived qualification ledger."""
    return hashlib.sha256(qualification_ledger(reviews)).hexdigest()
