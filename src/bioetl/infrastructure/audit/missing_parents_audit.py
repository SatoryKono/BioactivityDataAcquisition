"""Read-only RF-003c review. No identity or role result authorizes a fill."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from iuphar_target_class.primary_component import (
    primary_component_form,
    project_primary_component,
)

Row = Mapping[str, Any]
_BALANCE = {
    "NO_ELIGIBLE_SUBCLASS": 32,
    "PRIOR_HYPOTHESIS_HELD": 6,
    "CONDITIONAL_ONLY": 5,
}


def _index(rows: Iterable[Row]) -> dict[str, Row]:
    result: dict[str, Row] = {}
    for row in rows:
        key = row["target_id"]
        if not key or key in result:
            raise ValueError(f"missing or duplicate target_id: {key}")
        result[key] = row
    return result


def _identity(review: Row, target: Row) -> dict[str, Any]:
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


def _case(item: Row, review: Row, gold: Row | None) -> dict[str, Any]:
    if item["decision"] != review["decision"] or review["gold_class"] != "":
        raise ValueError("review decision or missing parent mismatch")
    flags = json.loads(review["gold_flags"])
    if not isinstance(flags, list) or not all(isinstance(v, str) for v in flags):
        raise ValueError("invalid gold_flags")
    conflict = "conflicting_activity_name" in flags
    if item["gold_conflict"] != str(int(conflict)) or (
        conflict and item["decision"] != "NO_ELIGIBLE_SUBCLASS"
    ):
        raise ValueError("conflict mismatch")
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
    if gold is not None and set(json.loads(gold["conflict_codes"])) != set(flags):
        raise ValueError("Gold conflict drift")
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


def verify_missing_parents(
    remaining: Iterable[Row],
    reviews: Iterable[Row],
    *,
    current_gold: Iterable[Row] | None = None,
) -> dict[str, Any]:
    """Check both directions before joining. Supply only current Gold rows."""
    all_rows = _index(remaining)
    missing = {k: r for k, r in all_rows.items() if r["parent"] == "NULL"}
    review = _index(reviews)
    if missing.keys() != review.keys() or any(
        (r["packet"] == "rf003c") != (k in missing) for k, r in all_rows.items()
    ):
        raise ValueError("RF-003c key mismatch")
    gold = _index(current_gold) if current_gold is not None else None
    if (
        gold is not None
        and {k for k, r in gold.items() if not r["effective_class"]} != missing.keys()
    ):
        raise ValueError("current missing parent cohort changed")
    cases = [
        _case(missing[k], review[k], gold[k] if gold is not None else None)
        for k in sorted(missing)
    ]
    balance = Counter(row["decision"] for row in cases)
    conflicts = [row["target_id"] for row in cases if row["activity_conflict"]]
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
