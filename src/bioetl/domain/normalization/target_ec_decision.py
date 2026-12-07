"""Validate the independent, source-scoped EC axis at the storage boundary."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical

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
    ("taxonomy_id", "taxon"),
    ("primary_component_id", "component_id"),
    ("target_type", "entity"),
)


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def _ident(value: object) -> str | None:
    if _missing(value) or isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, str)):
        return str(value).strip() or None
    return None


def _groups(value: object) -> bool:
    return (
        isinstance(value, list)
        and all(type(group) is int and 1 <= group <= 7 for group in value)
        and value == sorted(set(value))
    )


def _evidence(value: object) -> bool:
    return (
        isinstance(value, dict)
        and value.get("version") == "1.0.0"
        and value.get("status") in EC_STATUSES
        and all(
            k in value and (value[k] is None or isinstance(value[k], str))
            for k in _SCOPE
        )
        and isinstance(value.get("sources"), list)
        and _groups(value.get("reported_groups"))
    )


def normalize_ec_value(field_name: str, value: object) -> str | None:
    """Preserve canonical null, empty assessment and positive observations."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("EC storage values require text")
    if field_name == "ec_assignment_status" and value in EC_STATUSES:
        return value
    if field_name == "ec_top_level_categories":
        groups = json.loads(value)
        if _groups(groups):
            return serialize_json_canonical(groups)
    if field_name == "ec_evidence":
        evidence = json.loads(value)
        if _evidence(evidence):
            return serialize_json_canonical(evidence)
    raise ValueError("invalid EC classification field")


def _raw_tokens(value: object) -> set[str]:
    if isinstance(value, list):
        return {token for item in value for token in _raw_tokens(item)}
    if not isinstance(value, str):
        return set()
    if value.lstrip().startswith("["):
        return _raw_tokens(json.loads(value))
    return {token.strip() for token in re.split(r"[|;,]", value) if token.strip()}


def _supports_level(item: dict, raw: set[str], *, preliminary_allowed: bool) -> int:
    token = item["raw"]
    if token not in raw:
        raise ValueError("parsed EC absent from the original source")
    levels = item["confirmed_levels"]
    depth = item["depth"]
    parts = token.split(".")
    if (
        type(depth) is not int
        or not 1 <= depth <= len(parts) <= 4
        or not isinstance(levels, list)
    ):
        raise ValueError("invalid EC depth")
    digits = parts[:depth]
    suffix = parts[depth:]
    preliminary = (
        preliminary_allowed
        and depth == 3
        and len(suffix) == 1
        and re.fullmatch(r"[nN][1-9]\d*", suffix[0], flags=re.ASCII) is not None
    )
    if any(not part.isascii() or not part.isdigit() for part in digits) or (
        not preliminary and any(part != "-" for part in suffix)
    ):
        raise ValueError("EC depth must match the original numeric prefix")
    if levels != [".".join(parts[:index]) for index in range(1, depth + 1)]:
        raise ValueError("confirmed EC levels differ from the original token")
    return int(levels[0])


def _source_groups(source: dict, evidence: dict) -> set[int]:
    if source.get("provider") not in {"chembl", "uniprot"} or not _groups(
        source.get("groups")
    ):
        raise ValueError("invalid EC provider observation")
    group_values = set(source["groups"])
    if not group_values:
        return set()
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
    raw_tokens = _raw_tokens(source.get("raw"))
    parsed = {
        _supports_level(
            item,
            raw_tokens,
            preliminary_allowed=source.get("preliminary_allowed") is True,
        )
        for item in source["parsed"]
        if item.get("valid") is True
    }
    if parsed != group_values:
        raise ValueError("EC groups differ from confirmed levels")
    return group_values


def _row_matches(row: Mapping[str, object], evidence: dict) -> bool:
    if evidence["status"] in {"single_group", "multiple_groups"}:
        keys = ("component_accessions", "chembl.target.component_accessions")
        if any(
            source.get("provider") == "uniprot" and source.get("groups")
            for source in evidence["sources"]
        ):
            keys += ("uniprot_accession", "uniprot.protein.accession")
        for key in keys:
            value = row.get(key)
            if not _missing(value) and _raw_tokens(value) != {evidence["accession"]}:
                return False
    for key, field in _ROW_SCOPE:
        value = _ident(row.get(key)) or _ident(row.get("chembl.target." + key))
        if value is not None and value != evidence[field]:
            return False
    return True


def valid_ec_decision(row: Mapping[str, object]) -> bool:
    """Validate field agreement, confirmed levels, owner and scoped provenance."""
    fields = ("ec_top_level_categories", "ec_assignment_status", "ec_evidence")
    values = [row.get(key) for key in fields]
    if any(_missing(value) for value in values):
        return all(_missing(value) for value in values)
    try:
        if any(
            normalize_ec_value(key, value) != value
            for key, value in zip(fields, values, strict=True)
        ):
            return False
        groups = json.loads(str(values[0]))
        status = values[1]
        evidence = json.loads(str(values[2]))
        if status != evidence["status"] or not _row_matches(row, evidence):
            return False
        observations = [
            _source_groups(source, evidence) for source in evidence["sources"]
        ]
        reported = sorted(set().union(*observations))
        if reported != evidence["reported_groups"]:
            return False
        accepted = [item for item in observations if item]
        disagreement = len(accepted) > 1 and any(
            item != accepted[0] for item in accepted[1:]
        )
        if status == "conflicting_sources":
            return not groups and disagreement
        if status not in {"single_group", "multiple_groups"}:
            return not groups
        if (
            disagreement
            or groups != reported
            or not all(evidence[field] for field in _SCOPE)
        ):
            return False
        return evidence["entity"] == "SINGLE PROTEIN" and (
            len(groups) == 1 if status == "single_group" else len(groups) > 1
        )
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return False
