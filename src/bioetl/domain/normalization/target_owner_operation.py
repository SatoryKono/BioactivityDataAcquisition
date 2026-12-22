"""Validate and project each permitted owner correction operation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    OWNER_STATUS,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction import (
    evaluate_correction,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CandidateCorrection,
    WorkingSubclassSync,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass_scope import (
    transporter_subgroup,
)

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_qualification import (
        OwnerAuthorization,
    )
    from bioetl.domain.normalization.target_owner_review import OwnerReview

type Row = Mapping[str, object]


class _AdmittedCandidateFields(TypedDict):
    """Typed fields shared by the two existing candidate correction constructors."""

    decision_id: str
    profile: str
    operation: str
    target_id: str
    component_id: str
    taxon: str
    accession: str
    entity: str
    snapshot_version: str
    previous_class: str | None
    previous_subclasses: frozenset[str]
    proposed_class: str | None
    proposed_subclasses: frozenset[str]
    supersedes: str | None
    rules_version: str
    evidence_hash: str
    independent_conclusion: str | None
    approvals: frozenset[str]
    iuphar_class: str | None
    category: str | None
    review_status: str | None
    known_decision_ids: frozenset[str]
    supersession_edges: Mapping[str, str | None] | None
    mutate_official_fields: bool
    entity_id: str
    form_sha256: str
    candidate_sha256: str
    baseline_sha256: str
    previous_working_subclass: str | None
    previous_status: str
    previous_decision_status: str


def _admitted_correction(
    prior: object, authority: OwnerAuthorization, layer: str
) -> CandidateCorrection:
    """Copy every prior binding and replace only the admitted review fields."""
    if not isinstance(prior, CandidateCorrection):
        raise ValueError("Owner replacement must retain the candidate correction type")
    fields: _AdmittedCandidateFields = {
        "decision_id": authority.decision_id,
        "profile": prior.profile,
        "operation": prior.operation,
        "target_id": prior.target_id,
        "component_id": prior.component_id,
        "taxon": prior.taxon,
        "accession": prior.accession,
        "entity": prior.entity,
        "snapshot_version": f"{BASELINES[layer]}:0",
        "previous_class": prior.previous_class,
        "previous_subclasses": prior.previous_subclasses,
        "proposed_class": prior.proposed_class,
        "proposed_subclasses": prior.proposed_subclasses,
        "supersedes": prior.decision_id,
        "rules_version": prior.rules_version,
        "evidence_hash": prior.evidence_hash,
        "independent_conclusion": "APPROVED",
        "approvals": authority.roles,
        "iuphar_class": prior.iuphar_class,
        "category": prior.category,
        "review_status": "APPLY",
        "known_decision_ids": prior.known_decision_ids | {prior.decision_id},
        "supersession_edges": prior.supersession_edges,
        "mutate_official_fields": prior.mutate_official_fields,
        "entity_id": prior.entity_id,
        "form_sha256": prior.form_sha256,
        "candidate_sha256": prior.candidate_sha256,
        "baseline_sha256": prior.baseline_sha256,
        "previous_working_subclass": prior.previous_working_subclass,
        "previous_status": prior.previous_status,
        "previous_decision_status": prior.previous_decision_status,
    }
    if isinstance(prior, WorkingSubclassSync):
        return WorkingSubclassSync(
            **fields,
            proposed_working_subclass=prior.proposed_working_subclass,
            approved_label=prior.approved_label,
        )
    return CandidateCorrection(**fields)


def _compatible_subgroup(row: Row, label: str) -> str | None:
    old = row.get("target_subgroup")
    if (
        isinstance(old, str)
        and row.get("effective_class") == "Transporter"
        and transporter_subgroup(row.get("iuphar_family_paths"), label) == old
    ):
        return old
    return None


def _validate_refinement(req: CandidateCorrection, label: str) -> None:
    if (
        req.previous_status != "official"
        or req.previous_working_subclass in (None, label)
        or req.previous_subclasses != {label}
        or req.proposed_subclasses != {label}
    ):
        raise ValueError(
            "Owner family refinement requires the exact prior broad scalar"
        )


def _validate_activity(review: OwnerReview, row: Row, label: str) -> None:
    if (
        review.request.previous_working_subclass != "Multifunctional"
        or row.get("ec_assignment_status") != "multiple_groups"
        or review.activity != label
        or not valid_ec_decision(row)
    ):
        raise ValueError("Owner activity requires the verified multifunctional form")


def _subclass_changes(
    req: CandidateCorrection, label: str, subgroup: str | None
) -> dict[str, str | None]:
    changes: dict[str, str | None] = {
        "target_working_subclass": label,
        "target_subgroup": subgroup,
        "target_subclass_status": OWNER_STATUS,
    }
    if req.operation == "CORRECT_SUBCLASS":
        if req.proposed_subclasses != {label}:
            raise ValueError("Owner subclass must be an exact singleton")
        changes["effective_subclasses"] = serialize_json_canonical([label])
    elif req.operation == "REFINE_FAMILY":
        _validate_refinement(req, label)
    return changes


def operation_changes(
    review: OwnerReview, row: Row, policy: CandidatePolicy
) -> dict[str, str | None]:
    """Project the exact local label or independent annotation while retaining the parent."""
    req = review.request
    label = review.approved_label
    if (
        req.previous_class != req.proposed_class
        or (req.previous_class, label) not in policy.vocabulary
    ):
        raise ValueError("Owner parent or vocabulary conflict")
    subgroup = _compatible_subgroup(row, label)
    if req.operation in {"SYNC_WORKING_SUBCLASS", "CORRECT_SUBCLASS", "REFINE_FAMILY"}:
        return _subclass_changes(req, label, subgroup)
    if req.operation == "ANNOTATE_ACTIVITY":
        _validate_activity(review, row, label)
        return {}
    raise ValueError("Unsupported owner operation")


def authorize_layer(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layer: str,
) -> None:
    """Evaluate the superseding independently approved request on its actual layer."""
    prior = review.request
    if (
        not {"scientific_reviewer", "independent_reviewer", "write_admission"}
        <= authority.roles
    ):
        raise ValueError("Owner operation lacks formal review and write authority")
    req = _admitted_correction(prior, authority, layer)
    verdict = evaluate_correction(req, candidate=policy, row=row, layer=layer)
    if not verdict.allowed:
        raise ValueError(verdict.reason)
