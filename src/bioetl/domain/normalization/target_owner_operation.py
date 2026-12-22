"""Validate and project each permitted owner correction operation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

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
    req: object = replace(
        prior,
        decision_id=authority.decision_id,
        supersedes=prior.decision_id,
        known_decision_ids=prior.known_decision_ids | {prior.decision_id},
        snapshot_version=f"{BASELINES[layer]}:0",
        independent_conclusion="APPROVED",
        approvals=authority.roles,
        review_status="APPLY",
    )
    if not isinstance(req, CandidateCorrection):
        raise ValueError("Owner replacement must retain the candidate correction type")
    verdict = evaluate_correction(req, candidate=policy, row=row, layer=layer)
    if not verdict.allowed:
        raise ValueError(verdict.reason)
