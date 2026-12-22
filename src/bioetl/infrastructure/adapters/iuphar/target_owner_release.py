"""Verify a new independent owner-review release and separate write authorization."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from bioetl.domain.normalization.target_candidate_policy import (
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_owner_qualification import (
    OwnerAuthorization,
    OwnerQualification,
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_review import (
    OWNER_REVIEW_SHA256,
    OwnerReview,
    owner_reviews,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    OwnerReviewArtifacts,
    strict_json,
    verify_formal_authority,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_reconciliation import (
    verify_signed_reconciliation,
)

# Exact review intake package delivered for the 979 owner decisions on 2026-12-22.
REVIEW_PACKAGE_SHA256 = "5c49398171a187759b2b2da2810aa6dd03c03e619ffcc65de74802dc68362f6e"  # pragma: allowlist secret


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _read(raw: bytes, expected_sha256: str) -> dict[str, object]:
    """Validate the separately supplied pin before parsing external bytes."""
    if (
        not _digest(expected_sha256)
        or hashlib.sha256(raw).hexdigest() != expected_sha256
    ):
        raise ValueError("Owner admission receipt SHA-256 mismatch")
    data = strict_json(raw)
    if not isinstance(data, dict):
        raise ValueError("Owner admission receipt must be an object")
    return cast(dict[str, object], data)


def _actor(data: Mapping[str, object], name: str) -> str:
    actor = data.get(name)
    if not isinstance(actor, str) or not actor.strip() or actor != actor.strip():
        raise ValueError(f"Missing owner admission actor: {name}")
    return actor


def _verify_review_header(
    review: Mapping[str, object], policy: CandidatePolicy
) -> tuple[str, str]:
    expected = {
        "schema": "bioetl_owner_independent_review_v2",
        "authority": "formal-independent-scientific-adjudication",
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


def _verified_rows(
    owner_raw: bytes,
    policy: CandidatePolicy,
    *,
    review_raw: bytes,
    review_sha256: str,
    write_raw: bytes,
    write_sha256: str,
    artifacts: OwnerReviewArtifacts,
) -> Mapping[str, OwnerAuthorization]:
    """Admit only source-bound independent decisions with an explicit write gate."""
    frozen = owner_reviews(owner_raw, policy, layer="target_gold")
    review = _read(review_raw, review_sha256)
    owner, independent = _verify_review_header(review, policy)
    verify_formal_authority(review, artifacts)
    records = _review_rows(review, frozen)
    signed_verdicts = verify_signed_reconciliation(owner_raw, frozen, review, artifacts)
    write = _read(write_raw, write_sha256)
    admitted = _write_decisions(write, review_sha256, owner, independent)
    eligible = {
        row.decision_id
        for key, row in records.items()
        if row.verdict == "APPROVED"
        and frozen[key].identity_status == "MATCHED_RF112"
        and not _no_op(frozen[key])
    }
    if not admitted <= eligible:
        raise ValueError(
            "Write gate authorizes an unreviewed, ineligible or no-op target"
        )
    return MappingProxyType(
        {
            key: _authorization(
                row,
                frozen[key],
                admitted,
                review_sha256,
                write_sha256,
                signed_verdicts[key],
            )
            for key, row in records.items()
        }
    )


@dataclass(frozen=True, slots=True, init=False)
class VerifiedOwnerRelease:
    """Only the receipt verifier can create the normal runtime admission object."""

    authorizations: Mapping[str, OwnerAuthorization]

    def __init__(
        self,
        owner_raw: bytes,
        policy: CandidatePolicy,
        *,
        review_raw: bytes,
        review_sha256: str,
        write_raw: bytes,
        write_sha256: str,
        artifacts: OwnerReviewArtifacts,
    ) -> None:
        decisions = _verified_rows(
            owner_raw,
            policy,
            review_raw=review_raw,
            review_sha256=review_sha256,
            write_raw=write_raw,
            write_sha256=write_sha256,
            artifacts=artifacts,
        )
        object.__setattr__(self, "authorizations", decisions)


def verify_owner_release(
    owner_raw: bytes,
    policy: CandidatePolicy,
    *,
    review_raw: bytes,
    review_sha256: str,
    write_raw: bytes,
    write_sha256: str,
    artifacts: OwnerReviewArtifacts,
) -> VerifiedOwnerRelease:
    """Create the runtime admission only after verifying both independent receipts."""
    return VerifiedOwnerRelease(
        owner_raw,
        policy,
        review_raw=review_raw,
        review_sha256=review_sha256,
        write_raw=write_raw,
        write_sha256=write_sha256,
        artifacts=artifacts,
    )


@contextmanager
def owner_qualification(release: VerifiedOwnerRelease) -> Iterator[OwnerQualification]:
    """Keep the verified release live through replay, schema DQ and physical writers."""
    if not isinstance(release, VerifiedOwnerRelease):
        raise ValueError(
            "Owner qualification requires the verified independent release"
        )
    with _owner_qualification_rows(release.authorizations) as scope:
        yield scope


def _no_op(review: OwnerReview) -> bool:
    return review.request.operation == "ANNOTATE_ACTIVITY" and review.activity is None


def _authorization(
    row: ReviewDecision,
    prior: OwnerReview,
    admitted: frozenset[str],
    review_sha256: str,
    write_sha256: str,
    signed: tuple[dict[str, str], str],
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
        signed_verdicts=MappingProxyType(signed[0]),
        reconciliation_reason=signed[1],
    )
