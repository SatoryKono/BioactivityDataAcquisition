"""Owner-hold guards for the isolated candidate cascade."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.reference_ids import agreed_target_id
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_RULE,
    PROTEIN_CLASS_SHA256,
)
from bioetl.domain.normalization.target_owner_review import OwnerReview
from iuphar_target_class.candidate_protein_class import (
    ProteinClassCatalog,
    ProteinClassHit,
)
from iuphar_target_class.cascade_catalog import Hit
from iuphar_target_class.cascade_fallback import evidence_digest


def qualified_hold(prior: Mapping[str, object]) -> dict[str, object] | None:
    """Return the sealed hold or disposition already recorded on the row."""
    hold = prior.get("owner_review_hold")
    disposition = prior.get("owner_review_disposition")
    if isinstance(hold, dict) and "owner_review_disposition" in prior:
        return hold
    if isinstance(disposition, dict):
        return disposition
    return None


def blocked_for(
    prior: Mapping[str, object], review: OwnerReview | None
) -> frozenset[str]:
    """Prefer the sealed blocked digests, otherwise the live owner review."""
    sealed = qualified_hold(prior)
    if sealed is not None:
        raw = sealed.get("blocked_evidence")
        if isinstance(raw, list) and raw:
            return frozenset(str(item) for item in raw)
    return review.blocked_evidence if review is not None else frozenset()


def independent_for(
    row: Mapping[str, object],
    review: OwnerReview | None,
    blocked: frozenset[str] | None,
    independent_evidence: Mapping[str, frozenset[str]],
) -> frozenset[str]:
    """Admit only explicitly listed independent digests, never the blocked hash."""
    if blocked is not None:
        held = blocked
    elif review is not None:
        held = review.blocked_evidence
    else:
        held = frozenset()
    if review is None or not held:
        return frozenset()
    listed = independent_evidence.get(str(row.get("target_id")), frozenset())
    return frozenset(
        digest
        for digest in listed
        if digest not in held and review.allows_evidence(digest, independent=listed)
    )


def record_hold(
    prior: dict[str, object],
    review: OwnerReview,
    blocked: frozenset[str],
) -> None:
    """Record the owner refusal once, without replacing a sealed hold."""
    if qualified_hold(prior) is not None:
        return
    prior["owner_review_hold"] = {
        "reason": review.reason,
        "decision_id": review.request.decision_id,
        "blocked_evidence": sorted(blocked),
    }


def preserve_existing_hold(
    row: Mapping[str, object],
    review: OwnerReview | None,
) -> dict[str, str | None]:
    """Record the refusal without replacing or authorizing the populated value."""
    raw = row.get("target_subclass_evidence")
    prior = json.loads(raw) if isinstance(raw, str) else None
    if isinstance(prior, dict) and qualified_hold(prior):
        return {}
    if review is None or not review.blocked_evidence:
        return {}
    if agreed_target_id(row) != review.request.target_id:
        raise ValueError("Conflicting owner hold target identity")
    if not isinstance(raw, str):
        raise ValueError("Missing original subclass evidence for owner hold")
    if not isinstance(prior, dict):
        raise ValueError("Invalid original subclass evidence for owner hold")
    prior["owner_review_hold"] = review.existing_hold_audit()
    return {"target_subclass_evidence": serialize_json_canonical(prior)}


def project_class_hit(
    row: Mapping[str, object], hit_in: ProteinClassHit
) -> tuple[Hit, dict[str, object], dict[str, str]] | None:
    """Validate a source-bound class hit without replacing an incompatible parent."""
    hit = Hit(
        hit_in.label,
        0,
        f"ChEMBL_37:{hit_in.class_id}:{hit_in.level}:{hit_in.source_hash}",
    )
    details: dict[str, object] = {
        "protein_class_id": hit_in.class_id,
        "protein_class_level": hit_in.level,
        "protein_class_catalog_sha256": PROTEIN_CLASS_SHA256,
    }
    parent_projection: dict[str, str] = {}
    if row.get("effective_class") is None and row.get("iuphar_class") is None:
        parent_projection.update(
            effective_class=hit_in.parent,
            effective_source="local_rule",
            local_class=hit_in.parent,
            local_status="supported",
            local_rule_ids=serialize_json_canonical([CASCADE_RULE]),
            local_subclasses=serialize_json_canonical([hit.label]),
        )
    elif row.get("effective_class") != hit_in.parent:
        return None
    return hit, details, parent_projection


def protein_class_projection(
    catalog: ProteinClassCatalog | None,
    row: Mapping[str, object],
    prior: dict[str, object],
    scope: Mapping[str, str],
    *,
    composite: bool,
    blocked: frozenset[str],
    independent: frozenset[str],
) -> tuple[Hit, dict[str, object], dict[str, str]] | str | None:
    """Return a class hit, a parent-hold reason, or None to continue the cascade."""
    if not composite or catalog is None:
        return None
    class_hit = catalog.resolve(row, scope)
    if class_hit is None:
        return None
    classification = project_class_hit(row, class_hit)
    if classification is None:
        return "PARENT_REVIEW_REQUIRED"
    hit, details, parent_projection = classification
    digest = evidence_digest({**row, **parent_projection}, hit)
    if blocked and digest not in independent:
        return None
    return hit, details, parent_projection
