"""Seal skipped owner outcomes so cascade cannot reuse a refused basis."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_owner_qualification import _ACTIVE
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import CandidateCascade


def project_qualified_owner(
    cascade: CandidateCascade,
    row: Mapping[str, object],
    *,
    composite: bool,
) -> dict[str, str | None] | None:
    """Return an applied owner change or a sealed refusal before cascade fallback."""
    changes = cascade.project_owner(row, composite=composite)
    if changes:
        return changes
    if changes is None:
        return None
    scope = _ACTIVE.get()
    review = cascade._review_for(row, composite=composite)
    if scope is None or review is None:
        return changes
    layers = (
        (
            "composite_silver_classification_projection",
            "composite_gold_classification_projection",
        )
        if composite
        else ("target_silver", "target_gold")
    )
    disposition = scope.dispositions.get(layers[0], {}).get(review.request.target_id)
    if disposition is None or disposition.get("disposition") == "APPLY":
        return changes
    raw = row.get("target_subclass_evidence")
    evidence = json.loads(raw) if isinstance(raw, str) else {}
    if not isinstance(evidence, dict):
        evidence = {}
    blocked_raw = disposition.get("blocked_evidence")
    blocked = (
        [str(item) for item in blocked_raw]
        if isinstance(blocked_raw, list)
        else [review.request.evidence_hash]
    )
    evidence["owner_review_disposition"] = {
        **disposition,
        "blocked_evidence": blocked,
        "prior_subclass_evidence": raw if isinstance(raw, str) else None,
    }
    evidence["owner_review_hold"] = {
        "reason": disposition.get("reason") or review.reason,
        "decision_id": review.request.decision_id,
        "blocked_evidence": blocked,
        "review_status": disposition.get("disposition"),
        "identity_status": review.identity_status,
    }
    return {"target_subclass_evidence": serialize_json_canonical(evidence)}
