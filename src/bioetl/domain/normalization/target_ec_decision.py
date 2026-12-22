"""Validate the independent, source-scoped EC axis at the storage boundary."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import TypeGuard

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.reference_ids import (
    normalize_target_taxon_id,
    target_scope_taxon_id,
)
from bioetl.domain.normalization.target_ec_tokens import raw_tokens, supports_level

EC_STATUSES = frozenset(
    {
        "single_group",
        "multiple_groups",
        "conflicting_sources",
        "conflicting_activity_name",
        "insufficient_evidence",
        "unassigned",
        "out_of_scope",
    }
)
_SCOPE = ("target_id", "taxon", "accession", "component_id", "entity")
_ROW_SCOPE = (
    ("target_id", "target_id"),
    ("primary_component_id", "component_id"),
    ("target_type", "entity"),
)


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _ident(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return _float_ident(value)
    if isinstance(value, (int, str)):
        return _text_ident(value)
    return None


def _float_ident(value: float) -> str | None:
    return str(int(value)) if value.is_integer() else None


def _text_ident(value: int | str) -> str | None:
    return str(value).strip() or None


def _groups(value: object) -> TypeGuard[list[int]]:
    return (
        isinstance(value, list)
        and all(type(group) is int and 1 <= group <= 7 for group in value)
        and value == sorted(set(value))
    )


def _scope_value_present(data: Mapping[str, object], key: str) -> bool:
    return key in data and (data[key] is None or isinstance(data[key], str))


def _evidence_header(data: Mapping[str, object]) -> bool:
    return data.get("version") == "1.0.0" and data.get("status") in EC_STATUSES


def _evidence(value: object) -> bool:
    return (
        isinstance(value, dict)
        and _evidence_header(value)
        and all(_scope_value_present(value, key) for key in _SCOPE)
        and _evidence_collections(value)
    )


def _evidence_collections(data: Mapping[str, object]) -> bool:
    return isinstance(data.get("sources"), list) and _groups(
        data.get("reported_groups")
    )


def normalize_ec_value(field_name: str, value: object) -> str | None:
    """Preserve canonical null, empty assessment and positive observations."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("EC storage values require text")
    return _normalize_ec_text(field_name, value)


def _normalize_ec_text(field_name: str, value: str) -> str:
    if field_name == "ec_assignment_status" and value in EC_STATUSES:
        return value
    validator = {"ec_top_level_categories": _groups, "ec_evidence": _evidence}.get(
        field_name
    )
    if validator is not None:
        data = json.loads(value)
        if validator(data):
            return serialize_json_canonical(data)
    raise ValueError("invalid EC classification field")


def _source_groups(
    source: Mapping[str, object], evidence: Mapping[str, object]
) -> set[int]:
    groups = source.get("groups")
    if source.get("provider") not in {"chembl", "uniprot"} or not _groups(groups):
        raise ValueError("invalid EC provider observation")
    group_values = set(groups)
    if not group_values:
        return set()
    _validate_source_scope(source, evidence)
    if _parsed_source_groups(source) != group_values:
        raise ValueError("EC groups differ from confirmed levels")
    return group_values


def _validate_source_scope(
    source: Mapping[str, object], evidence: Mapping[str, object]
) -> None:
    if (
        source.get("component_bound") is not True
        or source.get("accession") != evidence["accession"]
    ):
        raise ValueError("positive EC observation lacks a bound accession")
    for key, field in (
        ("target_id", "target_id"),
        ("taxonomy_id", "taxon"),
        ("primary_component_id", "component_id"),
    ):
        if _ident(source.get(key)) != evidence[field]:
            raise ValueError("positive EC observation has a different target scope")


def _records(values: object) -> list[Mapping[str, object]]:
    if not isinstance(values, list):
        raise ValueError("EC evidence requires a list of observations")
    return [_observation(value) for value in values]


def _observation(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("invalid EC observation")
    return value


def _parsed_source_groups(source: Mapping[str, object]) -> set[int]:
    tokens = raw_tokens(source.get("raw"))
    return {
        supports_level(
            item,
            tokens,
            preliminary_allowed=source.get("preliminary_allowed") is True,
        )
        for item in _records(source["parsed"])
        if item.get("valid") is True
    }


def _has_positive_uniprot(evidence: Mapping[str, object]) -> bool:
    return any(
        source.get("provider") == "uniprot" and source.get("groups")
        for source in _records(evidence["sources"])
    )


def _accessions_match(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> bool:
    keys: tuple[str, ...] = (
        "component_accessions",
        "chembl.target.component_accessions",
    )
    if _has_positive_uniprot(evidence):
        keys += ("uniprot_accession", "uniprot.protein.accession")
    for key in keys:
        value = row.get(key)
        if not _missing(value) and raw_tokens(value) != {evidence["accession"]}:
            return False
    return True


def _scope_matches(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    for key, field in _ROW_SCOPE:
        value = _ident(row.get(key)) or _ident(row.get("chembl.target." + key))
        if value is not None and value != evidence[field]:
            return False
    taxon = target_scope_taxon_id(row)
    return taxon in (None, normalize_target_taxon_id(evidence["taxon"]))


def _row_matches(row: Mapping[str, object], evidence: Mapping[str, object]) -> bool:
    if evidence["status"] in {
        "single_group",
        "multiple_groups",
    } and not _accessions_match(row, evidence):
        return False
    return _scope_matches(row, evidence)


def _canonical_fields(fields: tuple[str, ...], values: list[object]) -> bool:
    return all(
        normalize_ec_value(key, value) == value
        for key, value in zip(fields, values, strict=True)
    )


def _source_disagrees(observations: list[set[int]]) -> bool:
    accepted = [item for item in observations if item]
    return len(accepted) > 1 and any(item != accepted[0] for item in accepted[1:])


def _positive_assignment_matches(
    groups: list[int],
    reported: list[int],
    evidence: Mapping[str, object],
    *,
    disagreement: bool,
) -> bool:
    if (
        disagreement
        or groups != reported
        or not all(evidence[field] for field in _SCOPE)
    ):
        return False
    return _positive_assignment_cardinality(groups, evidence)


def _positive_assignment_cardinality(
    groups: list[int], evidence: Mapping[str, object]
) -> bool:
    return evidence["entity"] == "SINGLE PROTEIN" and (
        len(groups) == 1 if evidence["status"] == "single_group" else len(groups) > 1
    )


def _source_observations(evidence: Mapping[str, object]) -> list[set[int]]:
    return [
        _source_groups(source, evidence) for source in _records(evidence["sources"])
    ]


def _decision_matches(groups: list[int], evidence: Mapping[str, object]) -> bool:
    observations = _source_observations(evidence)
    reported = sorted(set().union(*observations))
    if reported != evidence["reported_groups"]:
        return False
    disagreement = _source_disagrees(observations)
    if evidence["status"] == "conflicting_sources":
        return not groups and disagreement
    if evidence["status"] not in {"single_group", "multiple_groups"}:
        return not groups
    return _positive_assignment_matches(
        groups, reported, evidence, disagreement=disagreement
    )


def _validate_decision(
    row: Mapping[str, object], fields: tuple[str, ...], values: list[object]
) -> bool:
    if not _canonical_fields(fields, values):
        return False
    groups = json.loads(str(values[0]))
    evidence = json.loads(str(values[2]))
    if values[1] != evidence["status"] or not _row_matches(row, evidence):
        return False
    return _decision_matches(groups, evidence)


def _any_missing(values: list[object]) -> bool:
    return any(_missing(value) for value in values)


def _all_missing(values: list[object]) -> bool:
    return all(_missing(value) for value in values)


def valid_ec_decision(
    row: Mapping[str, object], *, source_projection: Mapping[str, str] | None = None
) -> bool:
    """Validate field agreement, confirmed levels, owner and scoped provenance."""
    fields = ("ec_top_level_categories", "ec_assignment_status", "ec_evidence")
    values = [row.get(key) for key in fields]
    # The adapter builds this projection from independently pinned provider bytes.
    # A bound check may never fall back to the historical all-null convention.
    if source_projection is not None and not _source_projection_matches(
        fields, values, source_projection
    ):
        return False
    return _validate_stored_ec_values(row, fields, values)


def _source_projection_matches(
    fields: tuple[str, ...], values: list[object], source_projection: Mapping[str, str]
) -> bool:
    return all(
        isinstance(value, str) and source_projection.get(key) == value
        for key, value in zip(fields, values, strict=True)
    )


def _validate_stored_ec_values(
    row: Mapping[str, object], fields: tuple[str, ...], values: list[object]
) -> bool:
    if _any_missing(values):
        return _all_missing(values)
    try:
        return _validate_decision(row, fields, values)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return False
