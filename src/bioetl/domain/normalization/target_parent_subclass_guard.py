"""Five-parent subclass compatibility, independent of the presented labels."""

from __future__ import annotations

import math
from collections.abc import Mapping

from bioetl.domain.normalization._reference_id_support import (
    _parse_json_array,
    _parse_json_object,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_subclass_scope import (
    scoped_subclass_review,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    ION_CHANNEL_REVIEWS,
    NUCLEAR_RECEPTOR_SUBCLASS,
    SubclassReview,
    confirmed_nuclear_receptor,
)

GPCR_LABEL = "G protein-coupled receptors"
GPCR_ALIAS = "GPCR"
# RF-103/RF-105 admissions stay empty until the GPCR packet is versioned.
GPCR_REVIEWS: dict[str, SubclassReview] = {}
_DecisionTuple = tuple[str, str, str, tuple[str, ...], str | None, str | None]


def normalize_registry_subclass(label: str) -> str:
    """Map the registry synonym GPCR onto the official receptor vocabulary."""
    return GPCR_LABEL if label == GPCR_ALIAS else label


def parent_projects_effective_subclass(row: Mapping[str, object]) -> bool:
    parent = row.get("effective_class")
    target_id = str(row.get("target_id"))
    return (
        parent in ("Enzyme", "Transporter")
        or (
            parent == "Receptor"
            and (confirmed_nuclear_receptor(row) or _gpcr_admitted(row))
        )
        or (parent == "Ion Channel" and target_id in ION_CHANNEL_REVIEWS)
    )


def gpcr_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _DecisionTuple:
    """Return a locally verified GPCR label or abstain without using Receptor alone."""
    review = None
    if evidence.get("reason") in {"source_unavailable", "not_found"}:
        review = scoped_subclass_review(row, evidence, GPCR_REVIEWS)
    if review is not None and row.get("effective_class") == "Receptor":
        return (
            normalize_registry_subclass(review.label),
            "family",
            "reviewed_component_family",
            review.references,
            review.subgroup,
            None,
        )
    reason = str(evidence.get("reason") or "unassigned")
    return ("", "unresolved", reason, (), None, None)


def select_projected_parent(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _DecisionTuple:
    """Dispatch a reviewed channel or receptor without a nuclear default."""
    if row.get("effective_class") == "Ion Channel":
        from bioetl.domain.normalization.target_subclass_decision import (
            ion_channel_decision,
        )

        return ion_channel_decision(row, evidence)
    if row.get("effective_class") == "Receptor":
        return select_receptor_projection(row, evidence)
    raise ValueError("effective subclass parent is not projectable")


def select_receptor_projection(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _DecisionTuple:
    """Split confirmed nuclear receptors from locally verified GPCR rows."""
    if confirmed_nuclear_receptor(row):
        return (
            NUCLEAR_RECEPTOR_SUBCLASS,
            "family",
            str(evidence["reason"]),
            (),
            None,
            None,
        )
    return gpcr_decision(row, evidence)


def unprojected_labels_match(row: Mapping[str, object]) -> bool:
    """Keep official membership and reject a local label without a projection."""
    current = _canonical_labels(row.get("effective_subclasses"))
    allowed = _original_allowed_labels(row)
    if current is None or allowed is None or current != allowed:
        return False
    return NUCLEAR_RECEPTOR_SUBCLASS not in _label_tuple(current)


def _gpcr_admitted(row: Mapping[str, object]) -> bool:
    evidence = _parse_json_object(row.get("target_subclass_evidence"))
    if evidence is None or evidence.get("reason") not in {
        "source_unavailable",
        "not_found",
    }:
        return False
    return scoped_subclass_review(row, evidence, GPCR_REVIEWS) is not None


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _label_tuple(canonical: str) -> tuple[str, ...]:
    parsed = _parse_json_array(canonical)
    if parsed is None:
        return ()
    return tuple(item for item in parsed if isinstance(item, str))


def _canonical_labels(value: object) -> str | None:
    if _missing(value) or value == "[]":
        return "[]"
    parsed = _parse_json_array(value)
    if parsed is None:
        return None
    labels = [item for item in parsed if isinstance(item, str) and item == item.strip()]
    if len(labels) != len(parsed) or any(not item for item in labels):
        return None
    return serialize_json_canonical(sorted(set(labels)))


def _original_allowed_labels(row: Mapping[str, object]) -> str | None:
    return _canonical_labels(row.get("iuphar_subclasses"))
