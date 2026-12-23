"""Verify a new independent owner-review release and separate write authorization."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from bioetl.domain.normalization.target_candidate_policy import (
    CandidatePolicy,
)
from bioetl.domain.normalization.target_owner_qualification import (
    OwnerAuthorization,
    OwnerQualification,
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_review import (
    OwnerReview,
    owner_reviews,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEW_SCHEMA,
    AI_REVIEWER_KIND,
    OwnerAIReviewArtifacts,
    verify_ai_authority,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_reconciliation import (
    verify_ai_reconciliation,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    OwnerReviewArtifacts,
    strict_json,
    verify_formal_authority,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_records import (
    REVIEW_PACKAGE_SHA256 as REVIEW_PACKAGE_SHA256,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_records import (
    ReviewDecision,
    _digest,
    _review_rows,
    _verify_review_header,
    _write_decisions,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_release import (
    VerifiedRF113Scope,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_signed_reconciliation import (
    verify_signed_reconciliation,
)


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


def _verified_rows(
    owner_raw: bytes,
    policy: CandidatePolicy,
    *,
    review_raw: bytes,
    review_sha256: str,
    write_raw: bytes,
    write_sha256: str,
    artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts,
) -> Mapping[str, OwnerAuthorization]:
    """Admit only source-bound independent decisions with an explicit write gate."""
    frozen = owner_reviews(owner_raw, policy, layer="target_gold")
    review = _read(review_raw, review_sha256)
    owner, independent = _verify_review_header(review, policy)
    records = _review_rows(review, frozen)
    ai_review = review.get("schema") == AI_REVIEW_SCHEMA
    if ai_review and isinstance(artifacts, OwnerAIReviewArtifacts):
        verify_ai_authority(review, artifacts)
        verdicts = verify_ai_reconciliation(owner_raw, frozen, review, artifacts)
    elif not ai_review and isinstance(artifacts, OwnerReviewArtifacts):
        verify_formal_authority(review, artifacts)
        verdicts = verify_signed_reconciliation(owner_raw, frozen, review, artifacts)
    else:
        raise ValueError("Owner review schema and evidence authority kind differ")
    write = _read(write_raw, write_sha256)
    admitted = _write_decisions(write, review_sha256, owner, independent)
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
    return MappingProxyType(
        {
            key: _authorization(
                row,
                frozen[key],
                admitted,
                review_sha256,
                write_sha256,
                verdicts[key],
                ai_review=ai_review,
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
        artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts,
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
    artifacts: OwnerReviewArtifacts | OwnerAIReviewArtifacts,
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
def owner_qualification(
    release: VerifiedOwnerRelease, *, rf113_scope: VerifiedRF113Scope | None = None
) -> Iterator[OwnerQualification]:
    """Keep the verified release live through replay, schema DQ and physical writers."""
    if not isinstance(release, VerifiedOwnerRelease):
        raise ValueError(
            "Owner qualification requires the verified independent release"
        )
    if rf113_scope is not None and (
        not isinstance(rf113_scope, VerifiedRF113Scope)
        or rf113_scope.base is not release
    ):
        raise ValueError(
            "RF113 qualification scope requires its exact verified base release"
        )
    with _owner_qualification_rows(
        release.authorizations,
        None if rf113_scope is None else rf113_scope.authorizations,
    ) as scope:
        yield scope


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
