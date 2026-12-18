"""Issue #14680. Compare the frozen enzyme screen with a conditional replay only."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import NotRequired, TypedDict

from iuphar_target_class.bioetl_input import reconciled_target_ec
from iuphar_target_class.enzyme_subclasses import enzyme_working_subclass


# IUBMB transfers for EC 3.6.4. A split requires direction evidence.
def _ec(group: int, subgroup: int, subsubgroup: int, serial: int) -> str:
    return ".".join(map(str, (group, subgroup, subsubgroup, serial)))


_HISTORY = {
    _ec(3, 6, 4, 10): (2025, (_ec(5, 6, 1, 10),)),
    _ec(3, 6, 4, 12): (2021, (_ec(5, 6, 2, 3), _ec(5, 6, 2, 4))),
    _ec(3, 6, 4, 13): (2024, (_ec(5, 6, 2, 5), _ec(5, 6, 2, 6))),
}
_COLUMNS = {"chembl": "component_ec", "uniprot": "reaction_ec"}
Row = Mapping[str, str]


class _Transfer(TypedDict):
    original: str
    year: int
    candidates: list[str]
    url: str
    direction_required: bool


class _Case(TypedDict):
    input: dict[str, str]
    conditional: dict[str, object]
    conditional_label: str | None
    valid_codes: dict[str, list[str]]
    reporting_sources: int
    history: list[_Transfer]
    write_allowed: bool
    actual: NotRequired[dict[str, object]]


class _Report(TypedDict):
    status: str
    ec: int
    tokens: dict[str, int]
    single_group: int
    dual_source_single_group: int
    one_source: list[str]
    conflicts: list[str]
    cases: dict[str, _Case]


def _history(codes: set[str]) -> list[_Transfer]:
    return [
        {
            "original": code,
            "year": year,
            "candidates": list(candidates),
            "url": f"https://iubmb.qmul.ac.uk/enzyme/EC3/6/4/{code.split('.')[-1]}.html",
            "direction_required": len(candidates) > 1,
        }
        for code, (year, candidates) in _HISTORY.items()
        if code in codes
    ]


def _replay(row: Row) -> _Case:
    """Model binding explicitly. These are not the actual provider bindings."""
    acc = row["accession"]
    if not all(
        row[k].strip() for k in ("accession", "component_id", "taxon", "target_id")
    ):
        raise ValueError("missing identity")
    sources = {
        provider: {
            "raw": row[column],
            "accession": acc,
            "bound": True,
            "column": column,
            "target_id": row["target_id"],
            "primary_component_id": row["component_id"],
            "taxonomy_id": row["taxon"],
        }
        for provider, column in _COLUMNS.items()
    }
    pair = {"component_accessions": [acc], "target_ec_sources_v1": sources}
    _, evidence = reconciled_target_ec(pair)
    sources_used = evidence["sources"]
    status, groups = evidence["status"], evidence["groups"]
    if (
        not isinstance(sources_used, list)
        or not isinstance(status, str)
        or not isinstance(groups, list)
    ):
        raise ValueError("unexpected EC evidence schema")
    valid = {
        s["provider"]: [t["raw"] for t in s["parsed"] if t["valid"]]
        for s in sources_used
    }
    codes = {
        token
        for column in _COLUMNS.values()
        for token in row[column].split("|")
        if token
    }
    return {
        "input": dict(row),
        "conditional": evidence,
        "conditional_label": enzyme_working_subclass("Enzyme", status, groups, pair),
        "valid_codes": valid,
        "reporting_sources": sum(bool(v) for v in valid.values()),
        "history": _history(codes),
        "write_allowed": False,
    }


def _screen_cases(screen: Iterable[Row]) -> dict[str, Row]:
    records = list(screen)
    cases = {
        row["target_id"]: row
        for row in records
        if row["disposition"] == "transferred_ec"
    }
    selected = [r for r in records if r["independent_screen"] == "EC_TRANSFERRED"]
    if (
        len(records) != 2057
        or len(cases) != 58
        or len({r["target_id"] for r in records}) != len(records)
    ):
        raise ValueError("enzyme screen count or uniqueness drift")
    if {r["target_id"] for r in selected} != cases.keys() or any(
        r["label"] != "Hydrolase" for r in selected
    ):
        raise ValueError("independent screen mismatch")
    return cases


def _verify_remaining(remaining: Iterable[Row], cases: dict[str, Row]) -> None:
    gaps = [r["target_id"] for r in remaining]
    if len(set(gaps)) != 3617 or len(gaps) != 3617 or cases.keys() & set(gaps):
        raise ValueError("remaining cohort mismatch")


def _transfer_counts(results: dict[str, _Case]) -> Counter[str]:
    counts = Counter(
        entry["original"] for r in results.values() for entry in r["history"]
    )
    if (
        counts != {_ec(3, 6, 4, 10): 5, _ec(3, 6, 4, 12): 15, _ec(3, 6, 4, 13): 41}
        or sum(len(r["history"]) == 2 for r in results.values()) != 3
    ):
        raise ValueError("historical EC drift")
    return counts


def _check_providers(results: dict[str, _Case]) -> tuple[set[str], set[str], set[str]]:
    conflicts = {
        k
        for k, r in results.items()
        if r["conditional"]["status"] == "conflicting_sources"
    }
    single = {
        k for k, r in results.items() if r["conditional"]["status"] == "single_group"
    }
    one_source = {k for k in single if results[k]["reporting_sources"] == 1}
    if (
        len(single) != 56
        or conflicts != {"CHEMBL4523236", "CHEMBL6066487"}
        or one_source != {"CHEMBL4879474"}
    ):
        raise ValueError("provider reconciliation drift")
    return single, one_source, conflicts


def verify_ec_carryover(
    screen: Iterable[Row],
    remaining: Iterable[Row],
    *,
    gold: Iterable[Mapping[str, object]] | None = None,
) -> _Report:
    """Reject drift including swapped, duplicated and already missing assignments."""
    cases = _screen_cases(screen)
    _verify_remaining(remaining, cases)
    results = {k: _replay(cases[k]) for k in sorted(cases)}
    counts = _transfer_counts(results)
    single, one_source, conflicts = _check_providers(results)
    if gold is not None:
        _attach_snapshot(results, gold)
    return {
        "status": "HOLD" if gold is not None else "BLOCKED",
        "ec": len(results),
        "tokens": dict(counts),
        "single_group": len(single),
        "dual_source_single_group": len(single - one_source),
        "one_source": sorted(one_source),
        "conflicts": sorted(conflicts),
        "cases": results,
    }


def _attach_snapshot(
    results: dict[str, _Case], gold: Iterable[Mapping[str, object]]
) -> None:
    for row in gold:
        key = row["target_id"]
        if not isinstance(key, str) or key not in results:
            continue
        case = results[key]
        expected = case["input"]
        if (
            "actual" in case
            or row["primary_component_id"] != int(expected["component_id"])
            or row["taxonomy_id"] != int(expected["taxon"])
        ):
            raise ValueError(f"unbound or duplicate Gold row {key}")
        if (
            json.loads(str(row["component_accessions"])) != [expected["accession"]]
            or row["effective_class"] != "Enzyme"
        ):
            raise ValueError("Gold accession or parent mismatch")
        case["actual"] = {
            field: row[field]
            for field in (
                "effective_class",
                "effective_subclasses",
                "ec_assignment_status",
                "target_working_subclass",
                "ec_evidence",
                "component_accessions",
            )
        }
    if any("actual" not in case for case in results.values()):
        raise ValueError("incomplete Gold comparison")
