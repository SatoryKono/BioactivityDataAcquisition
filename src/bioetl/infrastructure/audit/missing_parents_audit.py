"""Read-only RF-003c review. No identity or role result authorizes a fill."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import TypedDict

from iuphar_target_class.primary_component import (
    primary_component_form,
    project_primary_component,
)

Row = Mapping[str, str]
Gold = Mapping[str, object]


class _Report(TypedDict):
    status: str
    missing: int
    balance: dict[str, int]
    conflict_ids: list[str]
    cases: list[dict[str, object]]
    new_assignments: int


_BALANCE = {
    "NO_ELIGIBLE_SUBCLASS": 32,
    "PRIOR_HYPOTHESIS_HELD": 6,
    "CONDITIONAL_ONLY": 5,
}


def _index[Record: Gold](rows: Iterable[Record]) -> dict[str, Record]:
    result: dict[str, Record] = {}
    for row in rows:
        key = row["target_id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f"missing or duplicate target_id: {key}")
        result[key] = row
    return result


def _identity(review: Row, target: Gold) -> dict[str, object]:
    if (
        target.get("effective_class") not in ("", None)
        or "effective_class" not in target
    ):
        raise ValueError(f"reconcile parent before review: {review['target_id']}")
    taxon = review["taxonomy_id"]
    if not taxon.isdecimal() or target.get("taxonomy_id") != int(taxon):
        raise ValueError("target taxon mismatch")
    bare = project_primary_component(target, taxon=taxon, include_annotations=False)
    annotated = project_primary_component(target, taxon=taxon)
    form = primary_component_form(target)
    expected = (review["component_id"], review["accession"], taxon)
    for attempt in (bare, annotated):
        item = attempt.features
        if item and (item.component_id, item.accession, item.taxon) != expected:
            raise ValueError(f"component identity mismatch: {review['target_id']}")
    return {
        "identity_bound": bool(bare.features and form),
        "form": form,
        "identity_error": bare.reason,
        "annotation_error": annotated.reason,
        "annotation_bound": bool(annotated.features),
    }


def _require_case_decision(item: Row, review: Row) -> None:
    if item["decision"] != review["decision"] or review["gold_class"] != "":
        raise ValueError("review decision or missing parent mismatch")


def _case_flags(review: Row) -> list[str]:
    flags = json.loads(review["gold_flags"])
    if not isinstance(flags, list) or not all(isinstance(v, str) for v in flags):
        raise ValueError("invalid gold_flags")
    return flags


def _require_conflict_match(item: Row, *, conflict: bool) -> None:
    if item["gold_conflict"] != str(int(conflict)) or (
        conflict and item["decision"] != "NO_ELIGIBLE_SUBCLASS"
    ):
        raise ValueError("conflict mismatch")


def _require_complete_case(review: Row) -> None:
    if not all(
        review[k].strip()
        for k in (
            "reopen_condition",
            "accession",
            "component_id",
            "taxonomy_id",
            "parent_decision",
        )
    ):
        raise ValueError("incomplete case")


def _require_gold_conflict_codes(gold: Gold | None, flags: list[str]) -> None:
    if gold is not None and set(json.loads(str(gold["conflict_codes"]))) != set(flags):
        raise ValueError("Gold conflict drift")


def _case(item: Row, review: Row, gold: Gold | None) -> dict[str, object]:
    _require_case_decision(item, review)
    flags = _case_flags(review)
    conflict = "conflicting_activity_name" in flags
    _require_conflict_match(item, conflict=conflict)
    _require_complete_case(review)
    _require_gold_conflict_codes(gold, flags)
    return {
        **review,
        "reason_id": item["reason_id"],
        "flags": sorted(flags),
        "activity_conflict": conflict,
        "source_unavailable": "source_unavailable" in flags,
        "projection": _identity(review, gold) if gold is not None else None,
        "review_state": "HOLD",
        "write_allowed": False,
    }


def _review_cohort(
    remaining: Iterable[Row], reviews: Iterable[Row]
) -> tuple[dict[str, Row], dict[str, Row]]:
    all_rows = _index(remaining)
    missing = {k: r for k, r in all_rows.items() if r["parent"] == "NULL"}
    review = _index(reviews)
    if missing.keys() != review.keys() or any(
        (r["packet"] == "rf003c") != (k in missing) for k, r in all_rows.items()
    ):
        raise ValueError("RF-003c key mismatch")
    return missing, review


def _gold_cohort(
    current_gold: Iterable[Gold] | None, missing: Mapping[str, Row]
) -> dict[str, Gold] | None:
    gold = _index(current_gold) if current_gold is not None else None
    if (
        gold is not None
        and {k for k, r in gold.items() if not r["effective_class"]} != missing.keys()
    ):
        raise ValueError("current missing parent cohort changed")
    return gold


def verify_missing_parents(
    remaining: Iterable[Row],
    reviews: Iterable[Row],
    *,
    current_gold: Iterable[Gold] | None = None,
) -> _Report:
    """Check both directions before joining. Supply only current Gold rows."""
    missing, review = _review_cohort(remaining, reviews)
    gold = _gold_cohort(current_gold, missing)
    cases = [
        _case(missing[k], review[k], gold[k] if gold is not None else None)
        for k in sorted(missing)
    ]
    balance = Counter(row["decision"] for row in review.values())
    conflicts = [str(row["target_id"]) for row in cases if row["activity_conflict"]]
    if balance != _BALANCE or len(conflicts) != 5:
        raise ValueError("RF-003c cohort drift")
    return {
        "status": "BLOCKED" if gold is None else "HOLD",
        "missing": len(cases),
        "balance": dict(balance),
        "conflict_ids": conflicts,
        "cases": cases,
        "new_assignments": 0,
    }
