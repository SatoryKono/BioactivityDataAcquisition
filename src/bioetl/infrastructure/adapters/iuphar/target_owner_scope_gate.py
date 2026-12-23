"""Verify the distinct RF113 review attestation and owner write receipts."""

from __future__ import annotations

from collections.abc import Mapping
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


def _verify_scope_review(
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    rows: list[dict[str, object]],
    review_sha256: str,
) -> None:
    review = _document(files, "scope-review.json")
    attest = _document(files, "scope-attestation.json")
    base_pins = {row.review_sha256 for row in base.authorizations.values()}
    if len(base_pins) != 1 or not all(
        row.reviewer_kind == "ai-source-bound-independent"
        for row in base.authorizations.values()
    ):
        raise ValueError("RF113 scope requires one original AI release")
    normalized = canonical_scope_digest(rows)
    pins = {name: sha(files[name]) for name in SCOPE_FILES}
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
        _SCHEMA: "bioetl_target_rf113_qualification_scope_v1",
        "authority": "owner-accepted-rf113-bounded-source-corrections",
        "status": "FINAL",
        "artifact_sha256": pins,
        "scope_attestation_sha256": sha(files["scope-attestation.json"]),
        "decisions": rows,
    }
    attestation_expected = {
        **common,
        _SCHEMA: "bioetl_owner_rf113_scope_attestation_v1",
        "decision": "ATTEST_SOURCE_BOUND_SCOPE_RELEASE",
        "policy_approval_sha256": POLICY_SHA256,
        "artifact_sha256": pins,
        "qualification_write_approved": False,
        "production_cutover_approved": False,
    }
    if not all(
        (
            actor == "Codex AI, GPT-6; exact runtime model identifier unavailable",
            sha(files["scope-review.json"]) == review_sha256,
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
    _verify_scope_review(base, files, rows, review_sha256)
    write = _document(files, "scope-write-admission.json")
    expected = {
        _SCHEMA: "bioetl_owner_rf113_scope_write_admission_v1",
        "authority": "owner-approved-rf113-scope-qualification-write",
        "review_release_sha256": review_sha256,
        "owner_actor": _OWNER,
        "write_admission_actor": _OWNER,
        "qualification_write_approved": True,
        "production_cutover_approved": False,
    }
    if not all(
        (
            sha(files["scope-write-admission.json"]) == write_sha256,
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
