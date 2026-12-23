"""Reconcile frozen scientific wave results with the permitted native operations."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_cascade_contract import CASCADE_PARENTS
from bioetl.domain.normalization.target_owner_qualification import OwnerAuthorization
from bioetl.domain.normalization.target_owner_review import OwnerReview, owner_reviews
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_inputs import (
    _ledger,
    _scope_roster,
    canonical_scope_digest,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_scope_sources import (
    obj,
    supplementary_conclusions,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.target_owner_release import (
        VerifiedOwnerRelease,
    )


_NEW_SUPPLEMENTAL = "NEW_SUPPLEMENTAL"
_SYNC = "SYNC_WORKING_SUBCLASS"


@dataclass(frozen=True, slots=True)
class _DerivedScope:
    decisions: list[dict[str, object]]
    native: Mapping[str, dict[str, object]]


def _scientific(
    target: str,
    actual: Mapping[str, object],
    authority: OwnerAuthorization | None,
    supplementary: Mapping[str, tuple[str, str, str, str]],
) -> tuple[str, str, str, str]:
    if authority is not None and authority.verdict == "APPLY":
        raise ValueError("RF113 scope overlaps the existing owner write gate")
    if target in supplementary:
        parent, label, reason, evidence = supplementary[target]
    elif (
        actual["scientific_source_bundle"] == "mapped"
        and authority is not None
        and authority.formal_verdict == "APPROVED"
        and authority.reviewer_kind == "ai-source-bound-independent"
    ):
        parent = authority.ai_scientific_verdicts["candidate_parent"]
        label = authority.ai_scientific_verdicts["candidate_primary_subclass"]
        reason, evidence = authority.reason, authority.evidence_sha256
    else:
        raise ValueError(
            "RF113 target lacks an independently supported source conclusion"
        )
    return parent, label, reason, evidence


def _verify_prior(
    target: str,
    kind: str,
    prior: OwnerReview | None,
    actual: Mapping[str, object],
    identity: Mapping[str, object],
    parent: str,
    label: str,
) -> None:
    if prior is not None:
        req = prior.request
        if not all(
            (
                kind in {"SAME_PARENT_REBIND", "QA_SLC_ORIGINAL"},
                prior.identity_status == "MATCHED_RF112",
                req.decision_id == actual["original_registry_decision_id"],
                req.target_id == target,
                req.entity_id == identity["entity_id"],
                req.component_id == identity["component_id"],
                req.taxon == identity["taxon"],
                req.accession == identity["accession"],
                req.form_sha256 == identity["native_form_sha256"],
                req.proposed_class == parent,
                prior.approved_label == label,
            )
        ):
            raise ValueError(
                "RF113 re-binding changes the immutable owner identity or approved label"
            )
    elif (
        kind not in {_NEW_SUPPLEMENTAL, "FRESH_SLC"}
        or actual.get("original_registry_decision_id") is not None
    ):
        raise ValueError("RF113 scope misstates whether the frozen owner case exists")


def _verify_operation(
    state: Mapping[str, object],
    previous: object,
    operation: str,
    parent: str,
    label: str,
) -> None:
    if operation == "FILL_MISSING":
        if (
            state["effective_class"] is not None
            or previous != []
            or state["iuphar_class"] is not None
        ):
            raise ValueError("RF113 supplemental fill would replace a prior assignment")
    elif (
        state["effective_class"] != parent
        or (operation == _SYNC and previous != [label])
        or (operation == "CORRECT_SUBCLASS" and previous == [label])
    ):
        raise ValueError("RF113 operation and native previous subclass set differ")


def _paired_layers(
    actual: Mapping[str, object], gold: Mapping[str, object]
) -> list[str]:
    layers = ["target_silver"]
    if gold["present_native"] is True:
        if any(
            actual[key] != gold[key]
            for key in (
                "canonical_identity_before",
                "pre_owner_state",
                "pinned_bronze_component",
            )
        ):
            raise ValueError(
                "RF113 Silver and Gold before-state differ on a paired native key"
            )
        layers.append("target_gold")
    return layers


def _derive(
    owner_raw: bytes,
    policy: CandidatePolicy,
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
) -> _DerivedScope:
    roster = _scope_roster(files)
    native = _ledger(files, "silver", roster)
    gold = _ledger(files, "gold", roster)
    frozen = owner_reviews(owner_raw, policy, layer="target_gold")
    supplementary = supplementary_conclusions(files, native)
    rows: list[dict[str, object]] = []
    for target, kind in sorted(roster.items()):
        actual = native[target]
        identity = obj(actual["canonical_identity_before"])
        state = obj(actual["pre_owner_state"])
        prior = frozen.get(target)
        authority = base.authorizations.get(target)
        parent, label, reason, evidence = _scientific(
            target, actual, authority, supplementary
        )
        if (parent, label) not in policy.vocabulary and not (
            kind == _NEW_SUPPLEMENTAL and CASCADE_PARENTS.get(label) == parent
        ):
            raise ValueError(
                "RF113 scientific conclusion is outside the candidate vocabulary"
            )
        operation = {
            "SAME_PARENT_REBIND": "CORRECT_SUBCLASS",
            "QA_SLC_ORIGINAL": _SYNC,
            _NEW_SUPPLEMENTAL: "FILL_MISSING",
            "FRESH_SLC": _SYNC,
        }[kind]
        previous = json.loads(str(state["effective_subclasses"]))
        _verify_prior(target, kind, prior, actual, identity, parent, label)
        _verify_operation(state, previous, operation, parent, label)
        eligible = (
            label != "Multifunctional"
            and state["ec_assignment_status"] != "multiple_groups"
        )
        layers = _paired_layers(actual, gold[target])
        rows.append(
            {
                "target_id": target,
                "decision_id": f"RF113:scope:v1:{target}",
                "supersedes": prior.request.decision_id if prior is not None else None,
                "operation": operation,
                "parent": parent,
                "subclass": label,
                "independent_evidence_sha256": evidence,
                "scientific_reason": reason,
                "scope_verdict": "ELIGIBLE"
                if eligible
                else "HOLD_UNVERIFIED_EC_GROUPS",
                "layers": layers,
                "before_state_sha256": canonical_scope_digest(state),
                "identity_sha256": canonical_scope_digest(identity),
            }
        )
    return _DerivedScope(rows, native)


def derive_rf113_scope_decisions(
    owner_raw: bytes,
    policy: CandidatePolicy,
    base: VerifiedOwnerRelease,
    files: Mapping[str, bytes],
) -> list[dict[str, object]]:
    """Prepare the exact review roster without granting scope release or write authority."""
    return _derive(owner_raw, policy, base, files).decisions
