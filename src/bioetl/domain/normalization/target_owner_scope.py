"""Guard the separately versioned, standalone RF113 qualification corrections."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_correction import (
    _check_before,
    _matches_assignment,
    _sync_authority,
)
from bioetl.domain.normalization.target_candidate_policy import (
    OWNER_STATUS,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_cascade_contract import CASCADE_PARENTS
from bioetl.domain.normalization.target_classification_correction import (
    _evaluate_matrix,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CandidateCorrection,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_owner_operation import _compatible_subgroup
from bioetl.domain.normalization.target_working_subclass_sync import owner_source_row

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_qualification import (
        OwnerQualification,
    )


_FILL = "FILL_MISSING"
_EVIDENCE = "target_subclass_evidence"
_SCOPE_OPERATIONS = frozenset({_FILL, "CORRECT_SUBCLASS", "SYNC_WORKING_SUBCLASS"})
_SCOPE_ROLES = frozenset(
    {
        "owner",
        "scientific_reviewer",
        "independent_reviewer",
        "write_admission",
    }
)


@dataclass(frozen=True, slots=True)
class ScopeAuthorization:
    """An independently verified replacement with an exact native before-state."""

    request: CandidateCorrection
    before: Mapping[str, object]
    layers: tuple[str, ...]
    verdict: str
    reason: str
    review_sha256: str
    write_sha256: str
    ledger_sha256: Mapping[str, str]
    scope_version: str = "rf113-qualification-v1"
    original_rf004_evidence: Mapping[str, str] = field(default_factory=dict)


def _require_scope_authority(req: CandidateCorrection) -> None:
    if (
        req.operation not in _SCOPE_OPERATIONS
        or req.review_status != "APPLY"
        or req.independent_conclusion != "APPROVED"
        or not _SCOPE_ROLES.issubset(req.approvals)
    ):
        raise ValueError(
            "RF113 unsupported operation or incomplete independent authority"
        )


def _require_scope_before(
    decision: ScopeAuthorization, row: Mapping[str, object], policy: CandidatePolicy
) -> None:
    if not decision.before.items() <= row.items():
        raise ValueError("RF113 native before-state changed")
    refusal = _check_before(decision.request, row, policy)
    if refusal is not None:
        raise ValueError(refusal.reason)


def _scope_label(
    req: CandidateCorrection, policy: CandidatePolicy
) -> tuple[str | None, str]:
    parent = req.proposed_class
    (label,) = req.proposed_subclasses
    allowed = (parent, label) in policy.vocabulary or (
        req.operation == _FILL and CASCADE_PARENTS.get(label) == parent
    )
    if not allowed or label == "Multifunctional":
        raise ValueError("RF113 unsupported parent/subclass or unverified EC groups")
    return parent, label


def _require_scope_verdict(
    req: CandidateCorrection, row: Mapping[str, object], policy: CandidatePolicy
) -> None:
    if isinstance(req, WorkingSubclassSync):
        sync_refusal = _sync_authority(req)
        if sync_refusal is not None or not _matches_assignment(req, row, policy):
            raise ValueError("RF113 sync requires the exact prior singleton")
        return
    verdict = _evaluate_matrix(req, candidate=True)
    if not verdict.allowed:
        raise ValueError(verdict.reason)


def _authorize_operation(
    decision: ScopeAuthorization, row: Mapping[str, object], policy: CandidatePolicy
) -> tuple[str | None, str]:
    req = decision.request
    _require_scope_authority(req)
    _require_scope_before(decision, row, policy)
    parent, label = _scope_label(req, policy)
    _require_scope_verdict(req, row, policy)
    return parent, label


def _scope_changes(
    decision: ScopeAuthorization, row: Mapping[str, object], policy: CandidatePolicy
) -> dict[str, str | None]:
    req = decision.request
    parent, label = _authorize_operation(decision, row, policy)
    changes: dict[str, str | None] = {
        "target_working_subclass": label,
        "target_subclass_status": OWNER_STATUS,
        "target_subgroup": _compatible_subgroup(row, label),
    }
    if req.operation in {"CORRECT_SUBCLASS", _FILL}:
        changes["effective_subclasses"] = serialize_json_canonical([label])
    if req.operation == _FILL:
        if row.get("iuphar_class") is not None or req.previous_class is not None:
            raise ValueError("RF113 fill requires an absent parent and official class")
        changes.update(
            effective_class=parent,
            effective_source="local_rule",
            local_class=parent,
            local_status="supported",
            local_rule_ids=serialize_json_canonical([req.decision_id]),
            local_subclasses=serialize_json_canonical([label]),
        )
    changes[_EVIDENCE] = _record_scope_admission(decision, row, label)
    return changes


def _record_scope_admission(
    decision: ScopeAuthorization, row: Mapping[str, object], label: str
) -> str:
    req = decision.request
    evidence = json.loads(str(row[_EVIDENCE]))
    evidence["owner_admission"] = {
        "decision_id": req.decision_id,
        "supersedes": req.supersedes,
        "operation": req.operation,
        "approved_label": label,
        "reviewer_kind": "ai-source-bound-independent",
        "scope_version": decision.scope_version,
        "formal_verdict": "APPROVED",
        "independent_evidence_sha256": req.evidence_hash,
        "review_release_sha256": decision.review_sha256,
        "write_admission_sha256": decision.write_sha256,
        "native_before_state_ledger_sha256": dict(decision.ledger_sha256),
        "prior_subclass_evidence": row[_EVIDENCE],
    }
    if decision.original_rf004_evidence:
        evidence["owner_admission"]["original_rf004_reconciliation"] = dict(
            decision.original_rf004_evidence
        )
    return serialize_json_canonical(evidence)


def project_scope_correction(
    scope: OwnerQualification,
    decision: ScopeAuthorization,
    row: Mapping[str, object],
    policy: CandidatePolicy,
    *,
    composite: bool,
) -> dict[str, str | None] | None:
    """Replay only the separately authorized standalone layers and capture refusal."""
    if composite:
        return None
    target = decision.request.target_id
    disposition: dict[str, object] = {
        "disposition": decision.verdict,
        "decision_id": decision.request.decision_id,
        "supersedes": decision.request.supersedes,
        "operation": decision.request.operation,
        "reason": decision.reason,
        "review_release_sha256": decision.review_sha256,
        "write_admission_sha256": decision.write_sha256,
        "independent_evidence_sha256": decision.request.evidence_hash,
        "reviewer_kind": "ai-source-bound-independent",
        "scope_version": decision.scope_version,
    }
    if decision.verdict != "APPLY":
        scope.record_scope(decision.layers, target, disposition)
        return None
    row = owner_source_row(row)
    try:
        changes = _scope_changes(decision, row, policy)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        disposition.update(disposition="CONFLICT_HOLD", reason=str(exc))
        scope.record_scope(decision.layers, target, disposition)
        return {}
    scope.seal(decision.layers, target, {**row, **changes})
    scope.record_scope(decision.layers, target, disposition)
    return changes
