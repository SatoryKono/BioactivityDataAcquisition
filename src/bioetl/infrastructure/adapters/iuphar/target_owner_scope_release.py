"""Verify the RF113 standalone scope, independent science and separate write gate."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from bioetl.domain.normalization.target_candidate_policy import (
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
    CandidateCorrection,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_owner_operation import _AdmittedCandidateFields
from bioetl.domain.normalization.target_owner_scope import ScopeAuthorization
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_decisions import _derive
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_decisions import (
    derive_rf113_scope_decisions as derive_rf113_scope_decisions,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_gate import (
    _verify_scope_gate,
    _verify_scope_review,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    POLICY_SHA256 as POLICY_SHA256,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    SCOPE_FILES as SCOPE_FILES,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    canonical_scope_digest as canonical_scope_digest,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    read_scope_evidence as read_scope_evidence,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import obj
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import sha as sha

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )

_TARGET_ID = "target_id"
_BASE_RELEASE_TYPE = (
    "bioetl.infrastructure.adapters.iuphar.target_owner_release",
    "VerifiedOwnerRelease",
)


_ROLES = frozenset(
    {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
)


def _require_base_release(base: object) -> None:
    """Keep the verified-release identity check without importing the release module."""
    cls = type(base)
    if (cls.__module__, cls.__name__) != _BASE_RELEASE_TYPE:
        raise ValueError("RF113 scope requires the verified base AI release")


@dataclass(frozen=True, slots=True, init=False)
class VerifiedRF113Scope:
    """Verified scope may only enter qualification alongside its original base release."""

    authorizations: Mapping[str, ScopeAuthorization]
    base: VerifiedOwnerRelease

    def __init__(
        self,
        base: VerifiedOwnerRelease,
        owner_raw: bytes,
        policy: CandidatePolicy,
        files: Mapping[str, bytes],
        *,
        review_sha256: str,
        write_sha256: str,
    ) -> None:
        _require_base_release(base)
        derived = _derive(owner_raw, policy, base, files)
        approved = _verify_scope_gate(
            base, files, derived.decisions, review_sha256, write_sha256
        )
        _require_admissible_prestate(derived.decisions, derived.native, approved)
        result = {
            str(row[_TARGET_ID]): _authorization(
                row,
                derived.native[str(row[_TARGET_ID])],
                policy,
                files,
                approved,
                review_sha256,
                write_sha256,
            )
            for row in derived.decisions
        }
        object.__setattr__(self, "authorizations", MappingProxyType(result))
        object.__setattr__(self, "base", base)


def _require_admissible_prestate(
    rows: list[dict[str, object]],
    native: Mapping[str, dict[str, object]],
    approved: set[str],
) -> None:
    """The separate scientific conclusion cannot waive a previously refused source."""
    for row in rows:
        if row["decision_id"] not in approved:
            continue
        state = obj(native[str(row[_TARGET_ID])]["pre_owner_state"])
        if _prior_no_go(state):
            raise ValueError("RF113 scope write gate includes a prior No-Go source")


def _prior_no_go(state: Mapping[str, object]) -> bool:
    evidence = obj(json.loads(str(state["target_subclass_evidence"])))
    return evidence.get("admission") == "No-Go"


def verify_rf113_scope_review(
    owner_raw: bytes,
    policy: CandidatePolicy,
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
    *,
    review_sha256: str,
) -> list[dict[str, object]]:
    """Verify the separately attested scientific scope without granting any write."""
    rows = derive_rf113_scope_decisions(owner_raw, policy, base, files)
    _verify_scope_review(base, files, rows, review_sha256)
    return rows


def _authorization(
    row: Mapping[str, object],
    native: Mapping[str, object],
    policy: CandidatePolicy,
    files: Mapping[str, bytes],
    approved: set[str],
    review_sha256: str,
    write_sha256: str,
) -> ScopeAuthorization:
    identity = obj(native["canonical_identity_before"])
    state = obj(native["pre_owner_state"])
    decision_id, operation, label = (
        str(row["decision_id"]),
        str(row["operation"]),
        str(row["subclass"]),
    )
    prior = cast(str | None, row["supersedes"])
    request_fields: _AdmittedCandidateFields = {
        "decision_id": decision_id,
        "profile": "L3A",
        "operation": operation,
        "target_id": str(row[_TARGET_ID]),
        "component_id": str(identity["component_id"]),
        "taxon": str(identity["taxon"]),
        "accession": str(identity["accession"]),
        "entity": str(identity["target_type"]),
        "snapshot_version": str(row["before_state_sha256"]),
        "previous_class": cast(str | None, state["effective_class"]),
        "previous_subclasses": frozenset(
            json.loads(str(state["effective_subclasses"]))
        ),
        "proposed_class": str(row["parent"]),
        "proposed_subclasses": frozenset({label}),
        "supersedes": prior,
        "rules_version": CANDIDATE_RULES_VERSION,
        "evidence_hash": str(row["independent_evidence_sha256"]),
        "independent_conclusion": "APPROVED",
        "approvals": _ROLES,
        "iuphar_class": cast(str | None, state["iuphar_class"]),
        "review_status": "APPLY",
        "category": None,
        "known_decision_ids": frozenset({prior}) if prior is not None else frozenset(),
        "supersession_edges": None,
        "mutate_official_fields": False,
        "entity_id": str(identity["entity_id"]),
        "form_sha256": str(identity["native_form_sha256"]),
        "candidate_sha256": CANDIDATE_SHA256,
        "baseline_sha256": policy.baseline_sha256,
        "previous_working_subclass": None,
        "previous_status": str(state["target_subclass_status"]),
        "previous_decision_status": str(state["decision_status"]),
    }
    request: CandidateCorrection
    if operation == "SYNC_WORKING_SUBCLASS":
        request = WorkingSubclassSync(
            **request_fields,
            proposed_working_subclass=label,
            approved_label=label,
        )
    else:
        request = CandidateCorrection(**request_fields)
    if decision_id in approved:
        status = "APPLY"
    elif _prior_no_go(state):
        status = "HOLD_PRIOR_NO_GO"
    elif row["scope_verdict"] == "ELIGIBLE":
        status = "APPROVED_NO_WRITE_GATE"
    else:
        status = "HOLD_UNVERIFIED_EC_GROUPS"
    layers = tuple(cast(list[str], row["layers"]))
    return ScopeAuthorization(
        request,
        MappingProxyType(state),
        layers,
        status,
        str(row["scientific_reason"]),
        review_sha256,
        write_sha256,
        MappingProxyType(
            {
                layer: sha(
                    files[layer.removeprefix("target_") + "-prestate-ledger.json"]
                )
                for layer in layers
            }
        ),
    )
