"""Verify the original RF004 reserve's separate science and qualification write receipt."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_owner_scope import ScopeAuthorization
from bioetl.infrastructure.adapters.iuphar.target_owner_ai_authority import (
    OwnerAIReviewArtifacts,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_decisions import (
    derive_reserve,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_inputs import (
    RESERVE_FILES,
    RESERVE_POLICY_SHA256,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_reserve_inputs import (
    read_reserve_evidence as read_reserve_evidence,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_gate import (
    ScopeReceiptContract,
    verify_scope_review_contract,
    verify_scope_write_contract,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_release import (
    _authorization,
    _require_admissible_prestate,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )

_BASE_RELEASE_TYPE = (
    "bioetl.infrastructure.adapters.iuphar.target_owner_release",
    "VerifiedOwnerRelease",
)


def _require_base_release(base: object) -> None:
    """Keep the verified-release identity check without importing the release module."""
    cls = type(base)
    if (cls.__module__, cls.__name__) != _BASE_RELEASE_TYPE:
        raise ValueError("RF113 reserve requires its verified original AI release")


_RESERVE_V1 = ScopeReceiptContract(
    "reserve",
    RESERVE_FILES,
    RESERVE_POLICY_SHA256,
    "bioetl_target_rf113_original_rf004_reserve_v1",
    "owner-accepted-rf113-original-rf004-reserve-corrections",
    "bioetl_owner_rf113_reserve_attestation_v1",
    "ATTEST_SOURCE_BOUND_RESERVE_RELEASE",
    "bioetl_owner_rf113_reserve_write_admission_v1",
    "owner-approved-rf113-reserve-qualification-write",
)


def verify_rf113_reserve_review(
    policy: CandidatePolicy,
    base: VerifiedOwnerRelease,
    base_review_raw: bytes,
    artifacts: OwnerAIReviewArtifacts,
    files: Mapping[str, bytes],
    *,
    review_sha256: str,
) -> list[dict[str, object]]:
    """Verify the independently attested reserve science without opening a write context."""
    derived = derive_reserve(policy, base, base_review_raw, artifacts, files)
    verify_scope_review_contract(
        base, files, derived.decisions, review_sha256, _RESERVE_V1
    )
    return derived.decisions


@dataclass(frozen=True, slots=True, init=False)
class VerifiedRF113Reserve:
    """A distinct verified Silver-only reserve scope, separate from the original RF003 release."""

    base: VerifiedOwnerRelease
    authorizations: Mapping[str, ScopeAuthorization]

    def __init__(
        self,
        base: VerifiedOwnerRelease,
        policy: CandidatePolicy,
        base_review_raw: bytes,
        artifacts: OwnerAIReviewArtifacts,
        files: Mapping[str, bytes],
        *,
        review_sha256: str,
        write_sha256: str,
    ) -> None:
        _require_base_release(base)
        derived = derive_reserve(policy, base, base_review_raw, artifacts, files)
        approved = verify_scope_write_contract(
            base, files, derived.decisions, review_sha256, write_sha256, _RESERVE_V1
        )
        _require_admissible_prestate(derived.decisions, derived.native, approved)
        records: dict[str, ScopeAuthorization] = {}
        for row in derived.decisions:
            target = str(row["target_id"])
            authorization = _authorization(
                row,
                derived.native[target],
                policy,
                files,
                approved,
                review_sha256,
                write_sha256,
            )
            origin = MappingProxyType(
                {
                    key: str(row[key])
                    for key in (
                        "original_case_id",
                        "original_review_card_id",
                        "original_ai_disposition",
                        "original_evidence_sha256",
                    )
                }
            )
            records[target] = replace(
                authorization,
                scope_version="rf113-original-rf004-reserve-v1",
                original_rf004_evidence=origin,
            )
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "authorizations", MappingProxyType(records))
