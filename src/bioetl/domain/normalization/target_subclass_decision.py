"""Validate the persisted working subclass and its source-scoped evidence."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import TypeGuard

from bioetl.domain.normalization import target_subclass_provenance as provenance
from bioetl.domain.normalization import target_subclass_reviews as subclass_reviews
from bioetl.domain.normalization.json import serialize_json_canonical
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
ASSIGNED_STATUSES = frozenset({"official", "local", "fallback"})
SUBCLASS_STATUSES = ASSIGNED_STATUSES | {"unassigned", "conflicting", "out_of_scope"}
_TEXT_FIELDS = {"target_working_subclass", "target_subgroup", "target_subclass_status"}
_EVIDENCE_FIELDS = {
    "source",
    "release",
    "provider_target_id",
    "target_id",
    "taxon",
    "entity",
    "scope",
    "component_id",
    "accession",
    "snapshot_id",
    "profile_sha256",
    "rule_version",
    "reason",
}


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


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip() == value


def _valid_evidence(evidence: object) -> bool:
    if not isinstance(evidence, dict) or not _EVIDENCE_FIELDS.issubset(evidence):
        return False
    return _valid_evidence_values(evidence) and _has_text(
        evidence, ("scope", "rule_version", "reason")
    )


def _valid_evidence_values(evidence: Mapping[str, object]) -> bool:
    return all(
        evidence[key] is None or _text(evidence[key]) for key in _EVIDENCE_FIELDS
    )


def _has_text(evidence: Mapping[str, object], keys: tuple[str, ...]) -> bool:
    return all(_text(evidence[key]) for key in keys)


def normalize_subclass_value(
    field_name: str, value: object, *, candidate: bool = False
) -> str | None:
    """Validate a nullable field and return deterministic text for storage."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("target subclass fields require text")
    if field_name == "target_subclass_evidence":
        return _normalize_evidence(value)
    if (candidate, field_name, value) == (
        True,
        "target_subclass_status",
        "owner_approved",
    ):
        return value
    return _normalize_subclass_text(field_name, value)


def _normalize_evidence(value: str) -> str:
    evidence = json.loads(value)
    if not _valid_evidence(evidence):
        raise ValueError("invalid target subclass evidence")
    return serialize_json_canonical(evidence)


def _normalize_subclass_text(field_name: str, value: str) -> str:
    if field_name not in _TEXT_FIELDS or not _text(value):
        raise ValueError("invalid target subclass field")
    if field_name == "target_subclass_status" and value not in SUBCLASS_STATUSES:
        raise ValueError("invalid target subclass status")
    return value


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


def _persisted_fields_canonical(row: Mapping[str, object]) -> bool:
    for name in (*_TEXT_FIELDS, "target_subclass_evidence"):
        value = row.get(name)
        if not _missing(value) and normalize_subclass_value(name, value) != value:
            return False
    return True


def _all_persisted_fields_missing(row: Mapping[str, object]) -> bool:
    return all(
        _missing(row.get(name)) for name in (*_TEXT_FIELDS, "target_subclass_evidence")
    )


def _validate_subclass_decision(row: Mapping[str, object], labels: list[str]) -> bool:
    raw = row.get("target_subclass_evidence")
    if _missing(row.get("target_subclass_status")) or _missing(raw):
        return _all_persisted_fields_missing(row)
    if not isinstance(raw, str):
        return False
    evidence = json.loads(raw)
    return _matches_row_scope(row, evidence) and _consistent_assignment(
        row, evidence, labels
    )


def valid_subclass_decision(
    row: Mapping[str, object], *, accepted: Mapping[str, str | None] | None = None
) -> bool:
    """Check official vocabulary, nullable groups and evidence as a single decision."""
    try:
        labels = _official_labels(row)
        if row.get("target_subclass_status") == "owner_approved":
            return _matches_owner(row, accepted)
        if not _persisted_fields_canonical(row):
            return False
        if not _validate_subclass_decision(row, labels):
            return False
        return provenance.matches_subclass_provenance(row, accepted)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _matches_owner(
    row: Mapping[str, object], accepted: Mapping[str, str | None] | None
) -> bool:
    from bioetl.domain.normalization.target_classification_correction import (
        matches_working_sync,
    )

    return matches_working_sync(row) and (
        accepted is None or accepted.items() <= row.items()
    )
