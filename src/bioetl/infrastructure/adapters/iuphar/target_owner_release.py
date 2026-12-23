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
    owner_reviews,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    AI_REVIEW_SCHEMA,
    OwnerAIReviewArtifacts,
    verify_ai_authority,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_reconciliation import (
    verify_ai_reconciliation,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_release_admission import (
    _authorization,
    _verify_write_eligibility,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_release import (
    VerifiedRF113Reserve,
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
    _verify_write_eligibility(write, admitted, records, frozen, artifacts)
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
    release: VerifiedOwnerRelease,
    *,
    rf113_scope: VerifiedRF113Scope | None = None,
    rf113_reserve: VerifiedRF113Reserve | None = None,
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
    if rf113_reserve is not None and (
        not isinstance(rf113_reserve, VerifiedRF113Reserve)
        or rf113_reserve.base is not release
    ):
        raise ValueError("RF113 reserve requires its exact verified base release")
    scope_rows = {} if rf113_scope is None else dict(rf113_scope.authorizations)
    if rf113_reserve is not None:
        if scope_rows.keys() & rf113_reserve.authorizations.keys():
            raise ValueError("RF113 scope and reserve overlap")
        scope_rows.update(rf113_reserve.authorizations)
    with _owner_qualification_rows(
        release.authorizations,
        scope_rows,
    ) as scope:
        yield scope
