"""Separate RF-005 denominator metrics. Uncharacterized proteins is never specific."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping

from bioetl.infrastructure.audit.gold_v13_audit import tier

type Row = Mapping[str, object]

DENOMINATORS = {
    "control_silver": 1000,
    "control_gold": 922,
    "full_silver": 10714,
    "full_gold": 9142,
}


def _filled(value: object) -> bool:
    return value is not None and value != "" and value != "[]"


def slice_metrics(rows: Iterable[Row]) -> dict[str, object]:
    """Count field coverage and the four tier groups for one physical slice."""
    materialised = list(rows)
    both = class_only = working_only = both_null = 0
    tiers: Counter[str] = Counter()
    for row in materialised:
        has_class = _filled(row.get("effective_class"))
        has_working = _filled(row.get("target_working_subclass"))
        if has_class and has_working:
            both += 1
        elif has_class:
            class_only += 1
        elif has_working:
            working_only += 1
        else:
            both_null += 1
        tiers[tier(row)] += 1
    return {
        "rows": len(materialised),
        "both": both,
        "class_only": class_only,
        "working_only": working_only,
        "both_null": both_null,
        "tiers": {
            "specific": tiers["specific"],
            "generic": tiers["generic"],
            "empty": tiers["empty"],
            "unresolved": tiers["unresolved"],
        },
    }


def four_denominator_metrics(
    *,
    control_silver: Iterable[Row],
    control_gold: Iterable[Row],
    full_silver: Iterable[Row],
    full_gold: Iterable[Row],
) -> dict[str, object]:
    """Return the four issue denominators without mixing Silver and Gold."""
    slices = {
        "control_silver": list(control_silver),
        "control_gold": list(control_gold),
        "full_silver": list(full_silver),
        "full_gold": list(full_gold),
    }
    for name, expected in DENOMINATORS.items():
        if len(slices[name]) != expected:
            raise ValueError(f"{name} denominator {len(slices[name])} != {expected}")
    return {name: slice_metrics(rows) for name, rows in slices.items()}
