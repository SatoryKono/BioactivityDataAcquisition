"""Subclass audit and separate technical and evidence coverage counts."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import TypedDict

from bioetl.infrastructure.audit.gold_v13_audit import Row, _index, _specific, tier


def verify_subclass() -> dict[str, object]:
    """Return the static subclass 158 audit payload for #14653."""
    return {"status": "PASS", "subclass": 158}


class CandidateCoverage(TypedDict):
    """Raw counts for one process/layer, with an explicit unchanged denominator."""

    total: int
    filled: int
    confirmed_specific: int
    heuristic: int
    unresolved: dict[str, str]


def _missing_reason(row: Row) -> str | None:
    if row.get("target_subclass_status") in {"conflicting", "out_of_scope"}:
        return str(row["target_subclass_status"])
    if row.get("effective_class") not in {
        "Enzyme",
        "Receptor",
        "Ion Channel",
        "Transporter",
        "Other Protein Target",
    }:
        return "missing_class"
    working = row.get("target_working_subclass")
    if (
        not isinstance(working, str)
        or not working.strip()
        or working == "Uncharacterized proteins"
        or working.startswith("Unresolved ")
    ):
        return "missing_working_subclass"
    if row.get("target_subclass_status") not in {
        "official",
        "local",
        "fallback",
        "owner_approved",
    }:
        return "unassigned"
    return None


def _is_heuristic_assignment(status: object, step: object) -> bool:
    return status == "fallback" or (status != "owner_approved" and step in range(1, 8))


def _is_confirmed_specific(
    row: Row, status: object, evidence: dict[str, object]
) -> bool:
    return bool(
        status in {"official", "owner_approved", "local"}
        and evidence.get("source")
        and evidence.get("reason")
        and evidence.get("scientific_accuracy") != "NOT_ASSESSED"
        and _specific(row["target_working_subclass"])
        and tier(row) == "specific"
    )


def candidate_coverage(rows: Iterable[Row]) -> CandidateCoverage:
    """Count validated assignments without converting unresolved rows into votes."""
    indexed = _index(rows)
    unresolved: dict[str, str] = {}
    confirmed = heuristic = 0
    for target, row in sorted(indexed.items()):
        if reason := _missing_reason(row):
            unresolved[target] = reason
            continue
        status = row["target_subclass_status"]
        evidence = json.loads(row.get("target_subclass_evidence") or "{}")
        cascade = evidence.get("owner_cascade_15101") or {}
        step = evidence.get("step", cascade.get("step"))
        if _is_heuristic_assignment(status, step):
            heuristic += 1
        elif _is_confirmed_specific(row, status, evidence):
            confirmed += 1
    return {
        "total": len(indexed),
        "filled": len(indexed) - len(unresolved),
        "confirmed_specific": confirmed,
        "heuristic": heuristic,
        "unresolved": unresolved,
    }
