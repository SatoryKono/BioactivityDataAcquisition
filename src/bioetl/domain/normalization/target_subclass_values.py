"""Canonical nullable working-subclass values and persisted field admission."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical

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


def normalize_subclass_value(field_name: str, value: object) -> str | None:
    """Validate a nullable field and return deterministic text for storage."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("target subclass fields require text")
    if field_name == "target_subclass_evidence":
        return _normalize_evidence(value)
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


def _persisted_fields_canonical(row: Mapping[str, object]) -> bool:
    for name in (*_TEXT_FIELDS, "target_subclass_evidence"):
        value = row.get(name)
        if not _missing(value) and normalize_subclass_value(name, value) != value:
            return False
    return True


def _all_persisted_fields_missing(row: Mapping[str, object]) -> bool:
    fields = (*_TEXT_FIELDS, "target_subclass_evidence")
    return all(_missing(row.get(name)) for name in fields)
