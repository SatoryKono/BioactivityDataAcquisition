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
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return _nonempty_text(value)
    return None


def _nonempty_text(value: int | str) -> str | None:
    return str(value).strip() or None


def _groups(value: object) -> bool:
    return (
        isinstance(value, list)
        and all(type(group) is int and 1 <= group <= 7 for group in value)
        and value == sorted(set(value))
    )


def _valid_scope(value: dict) -> bool:
    return all(
        k in value and (value[k] is None or isinstance(value[k], str)) for k in _SCOPE
    )


def _evidence(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return all(
        (
            value.get("version") == "1.0.0",
            value.get("status") in EC_STATUSES,
            _valid_scope(value),
            isinstance(value.get("sources"), list),
            _groups(value.get("reported_groups")),
        )
    )


def normalize_ec_value(field_name: str, value: object) -> str | None:
    """Preserve canonical null, empty assessment and positive observations."""
    if _missing(value):
        return None
    if not isinstance(value, str):
        raise ValueError("EC storage values require text")
    if field_name == "ec_assignment_status":
        return _normalize_status(value)
    return _normalize_json_field(field_name, value)


def _normalize_status(value: str) -> str:
    if value not in EC_STATUSES:
        raise ValueError("invalid EC classification field")
    return value


def _normalize_json_field(field_name: str, value: str) -> str:
    validator = {"ec_top_level_categories": _groups, "ec_evidence": _evidence}.get(
        field_name
    )
    if validator is not None:
        item = json.loads(value)
        if validator(item):
            return serialize_json_canonical(item)
    raise ValueError("invalid EC classification field")


def _raw_tokens(value: object) -> set[str]:
    if isinstance(value, list):
        return set().union(*map(_raw_tokens, value))
    if not isinstance(value, str):
        return set()
    return _text_tokens(value)


def _text_tokens(value: str) -> set[str]:
    if value.lstrip().startswith("["):
        return _raw_tokens(json.loads(value))
    return set(filter(None, map(str.strip, re.split(r"[|;,]", value))))


def _valid_depth(depth: object, levels: object, parts: list[str]) -> bool:
    return (
        type(depth) is int
        and 1 <= depth <= len(parts) <= 4
        and isinstance(levels, list)
    )


def _ok_suffix(suffix: list[str], *, allow_preliminary: bool) -> bool:
    if (
        allow_preliminary
        and len(suffix) == 1
        and re.fullmatch(r"[nN][1-9]\d*", suffix[0], re.ASCII) is not None
    ):
        return True
    return all(part == "-" for part in suffix)


def _is_ascii_digit(value: str) -> bool:
    return value.isascii() and value.isdigit()


def _verify_levels(
    parts: list[str], levels: list, depth: int, *, allow_preliminary: bool
) -> None:
    numeric = all(map(_is_ascii_digit, parts[:depth]))
    if not numeric or not _ok_suffix(
        parts[depth:], allow_preliminary=allow_preliminary
    ):
        raise ValueError("EC depth must match the original numeric prefix")
    if levels != [".".join(parts[:index]) for index in range(1, depth + 1)]:
        raise ValueError("confirmed EC levels differ from the original token")


def _supports_level(item: dict, raw: set[str], *, preliminary_allowed: bool) -> int:
    token = item["raw"]
    if token not in raw:
        raise ValueError("parsed EC absent from the original source")
    levels = item["confirmed_levels"]
    depth = item["depth"]
    parts = token.split(".")
    if not _valid_depth(depth, levels, parts):
        raise ValueError("invalid EC depth")
    _verify_levels(
        parts, levels, depth, allow_preliminary=preliminary_allowed and depth == 3
    )
    return int(levels[0])


def _component_scope_matches(source: dict, evidence: dict) -> bool:
    return all(
        _ident(source.get(key)) == evidence[field] for key, field in _ROW_SCOPE[:3]
    )


def _validate_source_scope(source: dict, evidence: dict) -> None:
    if (
        source.get("component_bound") is not True
        or source.get("accession") != evidence["accession"]
    ):
        raise ValueError("positive EC observation lacks a bound accession")
    if not _component_scope_matches(source, evidence):
        raise ValueError("positive EC observation has a different target scope")


def _source_confirmed_groups(source: dict) -> set[int]:
    raw_tokens = _raw_tokens(source.get("raw"))
    preliminary_allowed = source.get("preliminary_allowed") is True
    return {
        _supports_level(item, raw_tokens, preliminary_allowed=preliminary_allowed)
        for item in source["parsed"]
        if item.get("valid") is True
    }


def _source_groups(source: dict, evidence: dict) -> set[int]:
    if source.get("provider") not in {"chembl", "uniprot"} or not _groups(
        source.get("groups")
    ):
        raise ValueError("invalid EC provider observation")
    groups = set(source["groups"])
    if groups:
        _validate_source_scope(source, evidence)
        if _source_confirmed_groups(source) != groups:
            raise ValueError("EC groups differ from confirmed levels")
    return groups


def _has_uniprot_groups(source: dict) -> bool:
    return source.get("provider") == "uniprot" and bool(source.get("groups"))


def _accessions_match(row: Mapping[str, object], evidence: dict) -> bool:
    keys = ("component_accessions", "chembl.target.component_accessions")
    if any(map(_has_uniprot_groups, evidence["sources"])):
        keys += ("uniprot_accession", "uniprot.protein.accession")
    expected = {evidence["accession"]}
    return all(
        _missing(row.get(key)) or _raw_tokens(row.get(key)) == expected for key in keys
    )


def _row_field_matches(row: Mapping[str, object], field: str, expected: object) -> bool:
    value = _ident(row.get(field)) or _ident(row.get("chembl.target." + field))
    return value is None or value == expected


def _row_matches(row: Mapping[str, object], evidence: dict) -> bool:
    if evidence["status"] in {
        "single_group",
        "multiple_groups",
    } and not _accessions_match(row, evidence):
        return False
    return all(
        _row_field_matches(row, key, evidence[field]) for key, field in _ROW_SCOPE
    )


def _accepted_groups_match(
    groups: list[int], status: str, reported: list[int], evidence: dict
) -> bool:
    count_matches = len(groups) == 1 if status == "single_group" else len(groups) > 1
    return all(
        (
            groups == reported,
            all(evidence[field] for field in _SCOPE),
            evidence["entity"] == "SINGLE PROTEIN",
            count_matches,
        )
    )


def _observations_agree(observations: list[set[int]]) -> bool:
    return len(set(map(frozenset, filter(None, observations)))) <= 1


def _groups_match_status(groups: list[int], status: str, evidence: dict) -> bool:
    observations = [_source_groups(source, evidence) for source in evidence["sources"]]
    reported = sorted(set().union(*observations))
    if reported != evidence["reported_groups"]:
        return False
    agreement = _observations_agree(observations)
    if status == "conflicting_sources":
        return not groups and not agreement
    return _consistent_groups(groups, status, reported, evidence, agreement)


def _consistent_groups(
    groups: list[int], status: str, reported: list[int], evidence: dict, agreement: bool
) -> bool:
    if status not in {"single_group", "multiple_groups"}:
        return not groups
    return agreement and _accepted_groups_match(groups, status, reported, evidence)


_EC_FIELDS = ("ec_top_level_categories", "ec_assignment_status", "ec_evidence")


def _validate_decision(row: Mapping[str, object], values: list[object]) -> bool:
    if any(
        normalize_ec_value(key, value) != value
        for key, value in zip(_EC_FIELDS, values, strict=True)
    ):
        return False
    groups, status, evidence = (
        json.loads(str(values[0])),
        values[1],
        json.loads(str(values[2])),
    )
    if status != evidence["status"] or not _row_matches(row, evidence):
        return False
    return _groups_match_status(groups, str(status), evidence)


def valid_ec_decision(row: Mapping[str, object]) -> bool:
    """Validate field agreement, confirmed levels, owner and scoped provenance."""
    values = [row.get(key) for key in _EC_FIELDS]
    if any(map(_missing, values)):
        return all(map(_missing, values))
    try:
        return _validate_decision(row, values)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return False
