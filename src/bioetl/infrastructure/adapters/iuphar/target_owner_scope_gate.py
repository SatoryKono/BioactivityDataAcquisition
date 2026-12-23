"""Verify the distinct RF113 review attestation and owner write receipts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    POLICY_SHA256,
    SCOPE_FILES,
    _document,
    _ids,
    canonical_scope_digest,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import sha

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )


_OWNER = "SatoryKono"
_SCHEMA = "schema"


@dataclass(frozen=True, slots=True)
class ScopeReceiptContract:
    """Immutable receipt vocabulary and artifact roster for one separate scope version."""

    prefix: str
    evidence_files: tuple[str, ...]
    policy_sha256: str
    review_schema: str
    review_authority: str
    attestation_schema: str
    attestation_decision: str
    write_schema: str
    write_authority: str


_SCOPE_V1 = ScopeReceiptContract(
    "scope",
    SCOPE_FILES,
    POLICY_SHA256,
    "bioetl_target_rf113_qualification_scope_v1",
    "owner-accepted-rf113-bounded-source-corrections",
    "bioetl_owner_rf113_scope_attestation_v1",
    "ATTEST_SOURCE_BOUND_SCOPE_RELEASE",
    "bioetl_owner_rf113_scope_write_admission_v1",
    "owner-approved-rf113-scope-qualification-write",
)


def _verify_scope_review(
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    rows: list[dict[str, object]],
    review_sha256: str,
) -> None:
    verify_scope_review_contract(base, files, rows, review_sha256, _SCOPE_V1)


def verify_scope_review_contract(
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    rows: list[dict[str, object]],
    review_sha256: str,
    contract: ScopeReceiptContract,
) -> None:
    """Verify distinct typed authority against exact scientific rows and native evidence."""
    review_name = f"{contract.prefix}-review.json"
    attest_name = f"{contract.prefix}-attestation.json"
    review = _document(files, review_name)
    attest = _document(files, attest_name)
    base_pins = {row.review_sha256 for row in base.authorizations.values()}
    if len(base_pins) != 1 or not all(
        row.reviewer_kind == "ai-source-bound-independent"
        for row in base.authorizations.values()
    ):
        raise ValueError("RF113 scope requires one original AI release")
    normalized = canonical_scope_digest(rows)
    pins = {name: sha(files[name]) for name in contract.evidence_files}
    actor = review.get("reviewer_actor")
    common = {
        "owner_actor": _OWNER,
        "coordinator_actor": _OWNER,
        "reviewer_actor": actor,
        "base_review_release_sha256": next(iter(base_pins)),
        "normalized_scope_decisions_sha256": normalized,
    }
    review_expected = {
        **common,
        _SCHEMA: contract.review_schema,
        "authority": contract.review_authority,
        "status": "FINAL",
        "artifact_sha256": pins,
        f"{contract.prefix}_attestation_sha256": sha(files[attest_name]),
        "decisions": rows,
    }
    attestation_expected = {
        **common,
        _SCHEMA: contract.attestation_schema,
        "decision": contract.attestation_decision,
        "policy_approval_sha256": contract.policy_sha256,
        "artifact_sha256": pins,
        "qualification_write_approved": False,
        "production_cutover_approved": False,
    }
    if not all(
        (
            actor == "Codex AI, GPT-6; exact runtime model identifier unavailable",
            sha(files[review_name]) == review_sha256,
            review_expected.items() <= review.items(),
            attestation_expected.items() <= attest.items(),
            isinstance(attest.get("attestation_reference"), str)
            and bool(str(attest["attestation_reference"]).strip()),
        )
    ):
        raise ValueError("RF113 release or coordinator attestation is invalid")


def _verify_scope_gate(
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    rows: list[dict[str, object]],
    review_sha256: str,
    write_sha256: str,
) -> set[str]:
    return verify_scope_write_contract(
        base, files, rows, review_sha256, write_sha256, _SCOPE_V1
    )


def verify_scope_write_contract(
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    rows: list[dict[str, object]],
    review_sha256: str,
    write_sha256: str,
    contract: ScopeReceiptContract,
) -> set[str]:
    """Require the independently pinned write receipt for the same versioned review."""
    verify_scope_review_contract(base, files, rows, review_sha256, contract)
    write_name = f"{contract.prefix}-write-admission.json"
    write = _document(files, write_name)
    expected = {
        _SCHEMA: contract.write_schema,
        "authority": contract.write_authority,
        "review_release_sha256": review_sha256,
        "owner_actor": _OWNER,
        "write_admission_actor": _OWNER,
        "qualification_write_approved": True,
        "production_cutover_approved": False,
    }
    if not all(
        (
            sha(files[write_name]) == write_sha256,
            expected.items() <= write.items(),
            isinstance(write.get("approval_reference"), str),
            bool(str(write.get("approval_reference", "")).strip()),
        )
    ):
        raise ValueError("RF113 independent owner write gate is invalid")
    admitted = _ids(write["approved_decision_ids"])
    if not admitted <= {
        str(row["decision_id"]) for row in rows if row["scope_verdict"] == "ELIGIBLE"
    }:
        raise ValueError(
            "RF113 write gate includes a withheld or out-of-scope decision"
        )
    return admitted
