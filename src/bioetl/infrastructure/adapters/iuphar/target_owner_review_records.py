"""Parse independently approved owner-review and separate write-gate records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from bioetl.domain.normalization.target_candidate_policy import (
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_owner_review import (
    OWNER_REVIEW_SHA256,
    OwnerReview,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEW_AUTHORITY,
    AI_REVIEW_SCHEMA,
)

# Exact review intake package delivered for the 979 owner decisions on 2026-12-22.
REVIEW_PACKAGE_SHA256 = "5c49398171a187759b2b2da2810aa6dd03c03e619ffcc65de74802dc68362f6e"  # pragma: allowlist secret


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _actor(data: Mapping[str, object], name: str) -> str:
    actor = data.get(name)
    if not isinstance(actor, str) or not actor.strip() or actor != actor.strip():
        raise ValueError(f"Missing owner admission actor: {name}")
    return actor


def _verify_review_header(
    review: Mapping[str, object], policy: CandidatePolicy
) -> tuple[str, str]:
    ai_review = review.get("schema") == AI_REVIEW_SCHEMA
    expected = {
        "schema": AI_REVIEW_SCHEMA
        if ai_review
        else "bioetl_owner_independent_review_v2",
        "authority": AI_REVIEW_AUTHORITY
        if ai_review
        else "formal-independent-scientific-adjudication",
        "status": "FINAL",
        "owner_release_sha256": OWNER_REVIEW_SHA256,
        "review_package_sha256": REVIEW_PACKAGE_SHA256,
        "candidate_sha256": CANDIDATE_SHA256,
        "baseline_sha256": policy.baseline_sha256,
        "profile_sha256": policy.profile_sha256,
    }
    if not expected.items() <= review.items():
        raise ValueError("Owner independent review does not bind the admitted source")
    owner = _actor(review, "owner_actor")
    independent = _actor(review, "independent_reviewer")
    _actor(review, "scientific_reviewer")
    _actor(review, "review_reference")
    if independent.casefold() == owner.casefold():
        raise ValueError("Owner review is not independent")
    return owner, independent


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    """A formal reviewer disposition for the frozen operation."""

    decision_id: str
    verdict: str
    evidence_sha256: str
    reason: str
    reason_source_field: str


def _row(review: Mapping[str, object], prior: OwnerReview) -> ReviewDecision:
    req = prior.request
    expected = {
        "target_id": req.target_id,
        "supersedes": req.decision_id,
        "owner_evidence_sha256": req.evidence_hash,
        "operation": req.operation,
        "approved_label": prior.approved_label,
    }
    if not expected.items() <= review.items():
        raise ValueError("Independent review differs from the frozen owner operation")
    decision = _actor(review, "decision_id")
    if decision in req.known_decision_ids | {req.decision_id}:
        raise ValueError(
            "Owner review decision must supersede, not reuse, a decision ID"
        )
    verdict = review.get("verdict")
    if not isinstance(verdict, str) or verdict not in {"APPROVED", "HOLD", "REJECT"}:
        raise ValueError("Owner review verdict is incomplete")
    evidence = review.get("independent_evidence_sha256")
    if verdict == "APPROVED" and (
        not _digest(evidence) or evidence == req.evidence_hash
    ):
        raise ValueError("Owner approval lacks independent source evidence")
    reason = review.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Missing signed owner disposition rationale")
    return ReviewDecision(
        decision,
        str(verdict),
        str(evidence) if evidence is not None else "",
        reason,
        _actor(review, "reason_source_field"),
    )


def _review_rows(
    review: Mapping[str, object], frozen: Mapping[str, OwnerReview]
) -> dict[str, ReviewDecision]:
    records: dict[str, ReviewDecision] = {}
    historical_ids = {
        key
        for item in frozen.values()
        for key in item.request.known_decision_ids | {item.request.decision_id}
    }
    decisions: set[str] = set()
    rows = review.get("decisions")
    if not isinstance(rows, list):
        raise ValueError("Missing formal owner review decisions")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed owner review decision")
        target = row.get("target_id")
        if not isinstance(target, str) or target not in frozen or target in records:
            raise ValueError("Unknown or repeated owner review target")
        decision = _row(row, frozen[target])
        if decision.decision_id in historical_ids or decision.decision_id in decisions:
            raise ValueError("Duplicate independent review decision")
        decisions.add(decision.decision_id)
        records[target] = decision
    if records.keys() != frozen.keys():
        raise ValueError("Owner independent review must account for all 979 targets")
    return records


def _write_decisions(
    write: Mapping[str, object], review_sha256: str, owner: str, independent: str
) -> frozenset[str]:
    if (
        write.get("schema") != "bioetl_owner_write_admission_v2"
        or write.get("review_release_sha256") != review_sha256
    ):
        raise ValueError(
            "Owner write gate does not bind the independent review release"
        )
    if (
        write.get("authority") != "owner-approved-qualification-write"
        or _actor(write, "owner_actor") != owner
    ):
        raise ValueError(
            "Missing separate owner approval for the qualification write gate"
        )
    _actor(write, "owner_approval_reference")
    if _actor(write, "write_admission_actor").casefold() == independent.casefold():
        raise ValueError("Independent reviewer cannot self-authorize the write gate")
    _actor(write, "write_admission_reference")
    items = write.get("approved_decision_ids")
    if (
        not isinstance(items, list)
        or not all(isinstance(item, str) and item for item in items)
        or len(items) != len(set(items))
    ):
        raise ValueError("Malformed or repeated owner write admission decision")
    return frozenset(cast(list[str], items))
