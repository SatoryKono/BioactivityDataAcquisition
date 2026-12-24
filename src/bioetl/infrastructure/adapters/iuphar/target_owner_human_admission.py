"""Admit owner decisions from the 2026-12-24 owner instruction, without AI packets."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from types import MappingProxyType

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_owner_qualification import (
    OwnerAuthorization,
    OwnerQualification,
    _owner_qualification_rows,
)
from bioetl.domain.normalization.target_owner_review import (
    OwnerReview,
    owner_reviews,
)
from bioetl.domain.normalization.target_owner_rf003 import (
    OWNER_DECISION_REVIEWER,
    OWNER_INSTRUCTION,
    qualification_ledger,
    qualification_sha256,
    qualify_owner_review,
)

# SHA-256 of the derived RF-003 qualification ledger for owner-decisions-v1.
OWNER_QUALIFICATION_SHA256 = (  # fmt: skip
    "4e0d078c22b788729ac0e26869fdd959438a37a39f447d8d1863898d07c9fe26"  # pragma: allowlist secret
)
_ROLES = frozenset(
    {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
)


def human_authorizations(
    reviews: Mapping[str, OwnerReview],
) -> Mapping[str, OwnerAuthorization]:
    """Bind every named verdict to the owner instruction and frozen registry."""
    digest = qualification_sha256(reviews)
    if digest != OWNER_QUALIFICATION_SHA256:
        raise ValueError("Unrecognized owner qualification ledger")
    ledger = qualification_ledger(reviews)
    if not ledger:
        raise ValueError("Empty owner qualification ledger")
    authorized: dict[str, OwnerAuthorization] = {}
    for key, review in reviews.items():
        verdict, reason = qualify_owner_review(review)
        authorized[key] = OwnerAuthorization(
            f"RF003:v2:{key}",
            verdict,
            review.request.evidence_hash,
            digest,
            digest,
            _ROLES if verdict == "APPLY" else frozenset(),
            formal_verdict=verdict,
            reason=reason,
            reason_source_field="owner_decision",
            supersedes=review.request.decision_id,
            source_evidence_sha256=review.request.evidence_hash,
            historical_reason=review.historical_reason,
            signed_verdicts=MappingProxyType(
                {"owner_decision": verdict, "instruction": OWNER_INSTRUCTION}
            ),
            reconciliation_reason=OWNER_INSTRUCTION,
            reviewer_kind=OWNER_DECISION_REVIEWER,
        )
    return MappingProxyType(authorized)


@contextmanager
def human_owner_qualification(
    owner_raw: bytes, policy: CandidatePolicy
) -> Iterator[OwnerQualification]:
    """Keep the owner-decision qualification live through replay and writes."""
    reviews = owner_reviews(owner_raw, policy, layer="target_gold")
    with _owner_qualification_rows(human_authorizations(reviews)) as scope:
        yield scope
