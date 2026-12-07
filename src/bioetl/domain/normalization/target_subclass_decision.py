"""Validate the persisted working subclass and its source-scoped evidence."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical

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


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip() == value


def _optional_text(value: object) -> bool:
    return value is None or _text(value)


def _valid_evidence(evidence: object) -> bool:
    if not isinstance(evidence, dict) or not _EVIDENCE_FIELDS.issubset(evidence):
        return False
    return _well_formed_evidence(evidence)


def _well_formed_evidence(evidence: dict) -> bool:
    return all(_optional_text(evidence[key]) for key in _EVIDENCE_FIELDS) and all(
        _text(evidence[key]) for key in ("scope", "rule_version", "reason")
    )


def normalize_subclass_value(field_name: str, value: object) -> str | None:
    """Validate a nullable field and return deterministic text for storage."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("target subclass fields require text")
    if field_name == "target_subclass_evidence":
        return _normalize_evidence(value)
    return _normalize_label(field_name, value)


def _normalize_evidence(value: str) -> str:
    evidence = json.loads(value)
    if not _valid_evidence(evidence):
        raise ValueError("invalid target subclass evidence")
    return serialize_json_canonical(evidence)


def _normalize_label(field_name: str, value: str) -> str:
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
    if not isinstance(labels, list) or not _labels_match(
        labels, row.get("iuphar_class")
    ):
        raise ValueError("official subclass does not belong to the provider class")
    return labels


def _labels_match(labels: list[object], provider_class: object) -> bool:
    return all(
        isinstance(label, str)
        and label in OFFICIAL_SUBCLASS_CLASSES
        and OFFICIAL_SUBCLASS_CLASSES[label] == provider_class
        for label in labels
    )


def _consistent_assignment(
    row: Mapping[str, object], evidence: dict[str, object], labels: list[str]
) -> bool:
    status = row.get("target_subclass_status")
    working = row.get("target_working_subclass")
    if status not in ASSIGNED_STATUSES:
        return _missing(working) and _missing(row.get("target_subgroup"))
    if not _valid_assigned_scope(working, evidence):
        return False
    if status == "official":
        return _confirmed_official_label(row, evidence, labels)
    return evidence["source"] != "GtoPdb"


def _valid_assigned_scope(working: object, evidence: dict[str, object]) -> bool:
    fields = (
        "target_id",
        "taxon",
        "source",
        "release",
        "snapshot_id",
        "profile_sha256",
    )
    return (
        _text(working)
        and evidence["entity"] == "SINGLE PROTEIN"
        and all(_text(evidence[key]) for key in fields)
    )


def _confirmed_official_label(
    row: Mapping[str, object], evidence: dict[str, object], labels: list[str]
) -> bool:
    return (
        row.get("target_working_subclass") in labels
        and evidence["source"] == "GtoPdb"
        and _text(evidence["provider_target_id"])
        and evidence["provider_target_id"] == row.get("iuphar_target_id")
    )


def _matches_row_scope(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    fields = (
        ("target_id", "target_id"),
        ("taxonomy_id", "taxon"),
        ("target_type", "entity"),
        ("target_class_profile_sha256", "profile_sha256"),
    )
    return all(
        _scope_value_matches(_scope_value(row, field), evidence[key])
        for field, key in fields
    )


def _scope_value(row: Mapping[str, object], field: str) -> object:
    value = row.get(field)
    return row.get(f"chembl.target.{field}") if _missing(value) else value


def _scope_value_matches(value: object, expected: object) -> bool:
    if _missing(value) or expected is None:
        return True
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value) == expected


def valid_subclass_decision(row: Mapping[str, object]) -> bool:
    """Check official vocabulary, nullable groups and evidence as a single decision."""
    try:
        return _validate_fields(row, _official_labels(row))
    except (TypeError, ValueError):
        return False


_FIELDS = (*_TEXT_FIELDS, "target_subclass_evidence")


def _is_canonical_field(name: str, value: object) -> bool:
    return _missing(value) or normalize_subclass_value(name, value) == value


def _validate_fields(row: Mapping[str, object], labels: list[str]) -> bool:
    if not all(_is_canonical_field(name, row.get(name)) for name in _FIELDS):
        return False
    return _validate_assignment(row, labels)


def _validate_assignment(row: Mapping[str, object], labels: list[str]) -> bool:
    status = row.get("target_subclass_status")
    raw = row.get("target_subclass_evidence")
    if _missing(status) or _missing(raw):
        return all(_missing(row.get(name)) for name in _FIELDS)
    evidence = json.loads(str(raw))
    return _matches_row_scope(row, evidence) and _consistent_assignment(
        row, evidence, labels
    )
