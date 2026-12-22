"""Validate the persisted working subclass and its source-scoped evidence."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import TypeGuard

from bioetl.domain.normalization import target_subclass_provenance as provenance
from bioetl.domain.normalization import target_subclass_reviews as subclass_reviews
from bioetl.domain.normalization import target_working_subclass_sync as sync
from bioetl.domain.normalization.reference_ids import (
    normalize_target_taxon_id,
    target_scope_taxon_id,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    scoped_subclass_review,
)
from bioetl.domain.normalization.target_subclass_candidate import (
    matches_unprojected_subclasses,
)
from bioetl.domain.normalization.target_subclass_values import (
    ASSIGNED_STATUSES,
    _all_persisted_fields_missing,
    _has_text,
    _missing,
    _persisted_fields_canonical,
    _text,
)
from bioetl.domain.normalization.target_subclass_values import (
    SUBCLASS_STATUSES as SUBCLASS_STATUSES,
)
from bioetl.domain.normalization.target_subclass_values import (
    normalize_subclass_value as _normalize_subclass_value,
)

ION_CHANNEL_REVIEWS = subclass_reviews.ION_CHANNEL_REVIEWS
NUCLEAR_RECEPTOR_MEMBERSHIP = subclass_reviews.NUCLEAR_RECEPTOR_MEMBERSHIP
NUCLEAR_RECEPTOR_SUBCLASS = subclass_reviews.NUCLEAR_RECEPTOR_SUBCLASS
confirmed_nuclear_receptor = subclass_reviews.confirmed_nuclear_receptor
projects_effective_subclass = subclass_reviews.projects_effective_subclass

LEGACY_EFFECTIVE_CLASS_PATTERN = r"^(?:Enzyme|Receptor|Transporters?)\."
_ION_CHANNEL = "Ion Channel"

OFFICIAL_SUBCLASS_CLASSES = {
    "G protein-coupled receptors": "Receptor",
    "Catalytic receptors": "Receptor",
    "Nuclear hormone receptors": "Receptor",
    "Ligand-gated ion channels": _ION_CHANNEL,
    "Voltage-gated ion channels": _ION_CHANNEL,
    "Other ion channels": _ION_CHANNEL,
    "Enzymes": "Enzyme",
    "Transporters": "Transporter",
    "Other protein targets": "Other Protein Target",
}


def normalize_subclass_value(field_name: str, value: object) -> str | None:
    """Preserve the published subclass normalization callable identity."""
    return _normalize_subclass_value(field_name, value)


def ion_channel_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> tuple[str, str, str, tuple[str, ...], str | None, str | None]:
    """Return the reviewed pore-forming channel decision or an unresolved abstention."""
    review = None
    if evidence.get("reason") in {"source_unavailable", "not_found"}:
        review = scoped_subclass_review(row, evidence, ION_CHANNEL_REVIEWS)
    if review is not None:
        return (
            review.label,
            "family",
            "reviewed_component_family",
            review.references,
            review.subgroup,
            "pore-forming alpha subunit",
        )
    return (
        "Unresolved ion channel subclass",
        "unresolved",
        str(evidence["reason"]),
        (),
        None,
        None,
    )


def matches_effective_projection(
    row: Mapping[str, object], expected: Mapping[str, object]
) -> bool:
    """Require either the explicit projection or the original source labels."""
    if re.match(LEGACY_EFFECTIVE_CLASS_PATTERN, str(row.get("effective_class"))):
        return False
    if "effective_subclasses" not in expected and not matches_unprojected_subclasses(
        row
    ):
        return False
    return all(row.get(key) == value for key, value in expected.items())


def _official_labels(row: Mapping[str, object]) -> list[str]:
    raw = row.get("iuphar_subclasses")
    if _missing(raw):
        return []
    if not isinstance(raw, str):
        raise ValueError("official subclass field must be JSON text")
    labels = json.loads(raw)
    if not _labels_belong_to_class(labels, row):
        raise ValueError("official subclass does not belong to the provider class")
    return labels


def _labels_belong_to_class(
    labels: object, row: Mapping[str, object]
) -> TypeGuard[list[str]]:
    return isinstance(labels, list) and all(
        _label_matches_class(label, row) for label in labels
    )


def _label_matches_class(label: object, row: Mapping[str, object]) -> bool:
    return (
        isinstance(label, str)
        and label in OFFICIAL_SUBCLASS_CLASSES
        and OFFICIAL_SUBCLASS_CLASSES[label] == row.get("iuphar_class")
    )


def _consistent_assignment(
    row: Mapping[str, object], evidence: dict[str, object], labels: list[str]
) -> bool:
    status = row.get("target_subclass_status")
    working = row.get("target_working_subclass")
    if status not in ASSIGNED_STATUSES:
        return _missing(working) and _missing(row.get("target_subgroup"))
    if not _assigned_scope_complete(working, evidence):
        return False
    if status == "official":
        return _official_assignment(row, evidence, labels, working)
    return evidence["source"] != "GtoPdb"


def _assigned_scope_complete(working: object, evidence: dict[str, object]) -> bool:
    return (
        _text(working)
        and evidence["entity"] == "SINGLE PROTEIN"
        and _has_text(
            evidence,
            (
                "target_id",
                "taxon",
                "source",
                "release",
                "snapshot_id",
                "profile_sha256",
            ),
        )
    )


def _official_assignment(
    row: Mapping[str, object],
    evidence: dict[str, object],
    labels: list[str],
    working: object,
) -> bool:
    return (
        working in labels
        and evidence["source"] == "GtoPdb"
        and _text(evidence["provider_target_id"])
        and evidence["provider_target_id"] == row.get("iuphar_target_id")
    )


def _matches_row_scope(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    for field, key in (
        ("target_id", "target_id"),
        ("target_type", "entity"),
        ("target_class_profile_sha256", "profile_sha256"),
    ):
        if not _scope_value_matches(row, field, evidence[key]):
            return False
    taxon = target_scope_taxon_id(row)
    expected = evidence["taxon"]
    return (
        taxon is None
        or expected is None
        or taxon == normalize_target_taxon_id(expected)
    )


def _scope_value_matches(
    row: Mapping[str, object], field: str, expected: object
) -> bool:
    value = row.get(field)
    if _missing(value):
        value = row.get(f"chembl.target.{field}")
    if _missing(value) or expected is None:
        return True
    return _scope_value_text(value) == expected


def _scope_value_text(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _validate_subclass_decision(row: Mapping[str, object], labels: list[str]) -> bool:
    raw = row.get("target_subclass_evidence")
    if _missing(row.get("target_subclass_status")) or _missing(raw):
        return _all_persisted_fields_missing(row)
    if not isinstance(raw, str):
        return False
    evidence = json.loads(raw)
    scoped = _matches_row_scope(row, evidence)
    return scoped and _consistent_assignment(row, evidence, labels)


def valid_subclass_decision(
    row: Mapping[str, object],
    *,
    accepted: Mapping[str, str | None] | None = None,
    owner_layer: str | None = None,
) -> bool:
    """Check official vocabulary, nullable groups and evidence as a single decision."""
    try:
        original = sync.owner_validation_input(row, accepted, layer=owner_layer)
        if original is None:
            return False
        return _valid_bound_decision(*original, owner_layer=owner_layer)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _valid_bound_decision(
    row: Mapping[str, object],
    accepted: Mapping[str, str | None] | None,
    *,
    owner_layer: str | None,
) -> bool:
    labels = _official_labels(row)
    if row.get("target_subclass_status") == "owner_approved" or sync.owner_evidence(
        row
    ):
        return sync.matches_owner(row, accepted, layer=owner_layer)
    return (
        _persisted_fields_canonical(row)
        and _validate_subclass_decision(row, labels)
        and provenance.matches_subclass_provenance(row, accepted)
    )
