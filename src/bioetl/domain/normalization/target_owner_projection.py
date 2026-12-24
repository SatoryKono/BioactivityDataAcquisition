"""Apply independently authorized RF-003 operations within a qualification scope."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_candidate_correction import (
    validate_candidate_source,
)
from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_owner_operation import (
    authorize_layer,
    operation_changes,
)
from bioetl.domain.normalization.target_owner_qualification import (
    _ACTIVE,
    OwnerAuthorization,
    OwnerQualification,
)
from bioetl.domain.normalization.target_owner_rf003 import annotation_base_ok
from bioetl.domain.normalization.target_owner_scope import project_scope_correction
from bioetl.domain.normalization.target_working_subclass_sync import owner_source_row

if TYPE_CHECKING:
    from bioetl.domain.normalization.target_owner_review import OwnerReview


type Row = Mapping[str, object]


def _layers(composite: bool) -> tuple[str, str]:
    if composite:
        return (
            "composite_silver_classification_projection",
            "composite_gold_classification_projection",
        )
    return "target_silver", "target_gold"


def owner_review_verdict_evidence(authority: OwnerAuthorization) -> dict[str, object]:
    """Keep human signed verdicts and separate AI scientific provenance distinct."""
    if authority.reviewer_kind == "ai-source-bound-independent":
        return {
            "reviewer_kind": authority.reviewer_kind,
            "ai_scientific_verdicts": dict(authority.ai_scientific_verdicts),
        }
    return {"signed_verdicts": dict(authority.signed_verdicts)}


def _evidence(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    layers: tuple[str, str],
) -> str:
    data = json.loads(str(row["target_subclass_evidence"]))
    req = review.request
    data["owner_admission"] = {
        "decision_id": authority.decision_id,
        "supersedes": req.decision_id,
        "operation": req.operation,
        "approved_label": review.approved_label,
        "activity": review.activity,
        "formal_verdict": authority.formal_verdict,
        **owner_review_verdict_evidence(authority),
        "reconciliation_reason": authority.reconciliation_reason,
        "formal_reason": authority.reason,
        "reason_source_field": authority.reason_source_field,
        "source_evidence_sha256": req.evidence_hash,
        "independent_evidence_sha256": authority.evidence_sha256,
        "review_release_sha256": authority.review_sha256,
        "write_admission_sha256": authority.write_sha256,
        "baseline_sha256": req.baseline_sha256,
        "candidate_sha256": req.candidate_sha256,
        "rules_version": req.rules_version,
        "snapshot_versions": {layer: f"{BASELINES[layer]}:0" for layer in layers},
    }
    if req.operation == "ANNOTATE_ACTIVITY":
        data["owner_admission"]["prior_subclass_evidence"] = row[
            "target_subclass_evidence"
        ]
    return serialize_json_canonical(data)


def _disposition(
    review: OwnerReview,
    authority: OwnerAuthorization,
    outcome: str,
    *,
    detail: str | None = None,
) -> dict[str, object]:
    req = review.request
    return {
        "disposition": outcome,
        "decision_id": authority.decision_id,
        "supersedes": req.decision_id,
        "formal_verdict": authority.formal_verdict,
        **owner_review_verdict_evidence(authority),
        "reconciliation_reason": authority.reconciliation_reason,
        "formal_reason": authority.reason,
        "reason_source_field": authority.reason_source_field,
        "reason": detail or authority.reason,
        "historical_reason": review.historical_reason,
        "historical_hold_reason": review.reason,
        "source_evidence_sha256": req.evidence_hash,
        "independent_evidence_sha256": authority.evidence_sha256,
        "blocked_evidence": [] if outcome == "APPLY" else [req.evidence_hash],
        "review_release_sha256": authority.review_sha256,
        "write_admission_sha256": authority.write_sha256,
    }


def _refusal_projection(
    row: Row, disposition: dict[str, object]
) -> dict[str, str | None]:
    evidence = json.loads(str(row["target_subclass_evidence"]))
    evidence["owner_review_disposition"] = {
        **disposition,
        "prior_subclass_evidence": row["target_subclass_evidence"],
    }
    if row.get("target_working_subclass") is None:
        evidence["candidate_step8"] = {
            "reason": f"OWNER_REVIEW_{disposition['disposition']}",
            "decision": "preserve_nullable",
        }
    return {"target_subclass_evidence": serialize_json_canonical(evidence)}


def _skip_owner_operation(
    scope: OwnerQualification,
    review: OwnerReview,
    authority: OwnerAuthorization,
    layers: tuple[str, str],
) -> bool:
    req = review.request
    if review.identity_status != "MATCHED_RF112":
        scope.record(
            layers, req.target_id, _disposition(review, authority, "IDENTITY_HOLD")
        )
        return True
    if req.operation == "ANNOTATE_ACTIVITY" and review.activity is None:
        outcome = (
            "NO_OP_MULTIFUNCTIONAL"
            if authority.verdict in {"APPLY", "NO_OP_MULTIFUNCTIONAL"}
            else authority.verdict
        )
        disposition = _disposition(review, authority, outcome)
        disposition["no_op"] = True
        scope.record(layers, req.target_id, disposition)
        return True
    return False


def _apply_changes(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layers: tuple[str, str],
) -> dict[str, str | None]:
    for layer in layers:
        authorize_layer(review, authority, row, policy, layer)
    changes = operation_changes(review, row, policy)
    changes["target_subclass_evidence"] = _evidence(review, authority, row, layers)
    return changes


def _base_assignment_ok(review: OwnerReview, row: Row) -> bool:
    """Check the ADR-066 annotation base or the versioned subclass assignment."""
    if review.request.operation == "ANNOTATE_ACTIVITY":
        return annotation_base_ok(row)
    return valid_effective_subclasses(
        row, projection_version=EFFECTIVE_SUBCLASS_V4_VERSION
    )


def _authorized_changes(
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layers: tuple[str, str],
    disposition: dict[str, object],
) -> dict[str, str | None]:
    review.check_original(row)
    applying = authority.verdict == "APPLY"
    unchanged = not applying or review.request.operation == "ANNOTATE_ACTIVITY"
    if unchanged and not _base_assignment_ok(review, row):
        raise ValueError(
            "Unchanged owner operation cannot authorize an invalid base assignment"
        )
    if applying:
        return _apply_changes(review, authority, row, policy, layers)
    validate_candidate_source(review.request, row, policy)
    return _refusal_projection(row, disposition)


def _project_authorized(
    scope: OwnerQualification,
    review: OwnerReview,
    authority: OwnerAuthorization,
    row: Row,
    policy: CandidatePolicy,
    layers: tuple[str, str],
) -> dict[str, str | None]:
    req = review.request
    if _skip_owner_operation(scope, review, authority, layers):
        return {}
    row = owner_source_row(row)
    disposition = _disposition(review, authority, authority.verdict)
    try:
        changes = _authorized_changes(
            review, authority, row, policy, layers, disposition
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        scope.record(
            layers,
            req.target_id,
            _disposition(review, authority, "CONFLICT_HOLD", detail=str(exc)),
        )
        return {}
    scope.seal(layers, req.target_id, {**row, **changes})
    scope.record(layers, req.target_id, disposition)
    return changes


def _scoped_owner_overlay(
    scope: OwnerQualification,
    row: Row,
    policy: CandidatePolicy,
    *,
    composite: bool,
) -> dict[str, str | None] | None:
    """Return the RF113 overlay result, or None when the original path applies."""
    overlay = scope.scope_authorizations.get(str(row.get("target_id")))
    if overlay is None or composite:
        return None
    return project_scope_correction(scope, overlay, row, policy, composite=composite)


def project_owner(
    review: OwnerReview | None, row: Row, policy: CandidatePolicy, *, composite: bool
) -> dict[str, str | None] | None:
    """Apply the verified source operation or seal its explicit refusal evidence."""
    scope = _ACTIVE.get()
    if scope is None:
        return None
    scoped = _scoped_owner_overlay(scope, row, policy, composite=composite)
    if scoped is not None:
        return scoped
    if review is None:
        return None
    authority = scope.authorizations.get(review.request.target_id)
    if authority is None:
        return None
    return _project_authorized(
        scope, review, authority, row, policy, _layers(composite)
    )
