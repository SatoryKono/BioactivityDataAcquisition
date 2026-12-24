"""TC-RF-201. Read and compare immutable snapshots without mutating Delta."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, TypedDict

from deltalake import DeltaTable

Row = Mapping[str, Any]  # Any: Delta row values are heterogeneous
EXPECTED_SHA_9142 = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"  # pragma: allowlist secret
EXPECTED_SHA_149 = "0d198d974226ef901412635c0da1e4ee07751603d93ddd490b1c26c379e07d5a"  # pragma: allowlist secret
_GOLD = "1ae0e175-045e-418f-b537-e6623be4aabb"
_SILVER = "74b18345-f598-419c-8141-e64b8d434076"
_PINNED = {
    "active": "76f136bd179436027d8f262d9c2bd4ea015f1fbf297dbd1a2e818c2ba86bc8a3",  # pragma: allowlist secret
    "control": "68baf9dc6ea5ca744fe644494d290a9fc5e21bf88927136d6560754f15a60e59",  # pragma: allowlist secret
    "l2c": "86dd889f065ec41cce212406b9be83b0290bee094b5d69e284cb6c6aa3ad1618",  # pragma: allowlist secret
}
_FIELDS = (
    "target_id",
    "effective_class",
    "effective_subclasses",
    "conflict_codes",
    "target_class_profile_sha256",
)
_CODES = {"conflicting_activity_name", "direct_class_conflict", "direct_local_conflict"}


DiffReport = TypedDict(
    "DiffReport",
    {
        "from": str,
        "to": str,
        "removed": list[str],
        "added": list[str],
        "prior_raw": str,
        "new_raw": str,
    },
)


class ConflictReport(TypedDict):
    """Conflict membership totals and per-target codes."""

    conflicts: int
    concrete: int
    remaining: int
    concrete_sha256: str
    by_id: dict[str, list[str]]


class MatrixRow(TypedDict):
    """One Gold target row in the audit matrix."""

    identity: dict[str, object]
    evidence: dict[str, object]
    before: DiffReport
    after: DiffReport
    tier: str
    conflicts: list[str]
    remaining: Row | None
    status: object
    review: str


class BaselineReport(TypedDict):
    """Verified Gold v13 snapshot audit."""

    status: str
    sha9142: str
    parents: int
    specific: int
    silver: int
    gold: int
    conflicts: ConflictReport
    parent_fills: int
    parent_changes: int
    gold_losses: list[str]
    matrix: dict[str, MatrixRow]
    silver_losses: list[str]
    parent_additions: dict[str, int]


def _digest(keys: Iterable[str]) -> str:
    return hashlib.sha256("".join(f"{k}\n" for k in sorted(keys)).encode()).hexdigest()


def _index(rows: Iterable[Row], *, entities: bool = False) -> dict[str, Row]:
    result: dict[str, Row] = {}
    seen = set()
    for pos, row in enumerate(rows):
        key = row["target_id"]
        if not key or key in result:
            raise ValueError(f"duplicate or absent target at row {pos}: {key}")
        if entities:
            entity = row["entity_id"]
            if not entity or entity in seen or entity != "chembl:" + key:
                raise ValueError(f"invalid entity at row {pos}: {key}")
            seen.add(entity)
        result[key] = row
    return result


def _labels(raw: str) -> set[str]:
    labels = json.loads(raw)
    if not isinstance(labels, list) or any(
        not isinstance(s, str) or not s.strip() for s in labels
    ):
        raise ValueError("invalid label array")
    return set(labels)


def _specific(label: str) -> bool:
    return label not in {
        "Other protein targets",
        "Uncharacterized proteins",
    } and not label.startswith("Unresolved ")


def tier(row: Row) -> str:
    """Classify the effective array independently of scalar coverage."""
    raw = row["effective_subclasses"]
    labels = set() if raw is None else _labels(raw)
    if not labels:
        return "empty"
    if any(_specific(label) for label in labels):
        return "specific"
    return "generic" if labels == {"Other protein targets"} else "unresolved"


RF005_DENOMINATORS = {
    "control_silver": 1000,
    "control_gold": 922,
    "full_silver": 10714,
    "full_gold": 9142,
}


def _rf005_filled(value: object) -> bool:
    return value is not None and value != "" and value != "[]"


def rf005_slice_metrics(rows: Iterable[Row]) -> dict[str, object]:
    """Count field coverage and the four tier groups for one physical slice."""
    materialised = list(rows)
    both = class_only = working_only = both_null = 0
    tiers: Counter[str] = Counter()
    for row in materialised:
        has_class = _rf005_filled(row.get("effective_class"))
        has_working = _rf005_filled(row.get("target_working_subclass"))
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


def rf005_four_denominator_metrics(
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
    for name, expected in RF005_DENOMINATORS.items():
        if len(slices[name]) != expected:
            raise ValueError(f"{name} denominator {len(slices[name])} != {expected}")
    return {name: rf005_slice_metrics(rows) for name, rows in slices.items()}


def _projection(rows: dict[str, Row], profile: str) -> None:
    if _digest(rows) != EXPECTED_SHA_9142:
        raise ValueError("cohort drift")
    data = [{k: rows[key][k] for k in _FIELDS} for key in sorted(rows)]
    payload = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    if hashlib.sha256(payload.encode()).hexdigest() != _PINNED[profile]:
        raise ValueError(f"decision drift in {profile}")


def _require_conflict_membership(
    rest: set[str], filled: set[str], expected: set[str]
) -> None:
    if (
        rest != expected
        or len(rest) != 98
        or len(filled) != 149
        or _digest(filled) != EXPECTED_SHA_149
    ):
        raise ValueError("unexpected conflict membership")


def _require_filled_conflict_parents(source: dict[str, Row], filled: set[str]) -> None:
    groups = Counter(source[k]["effective_class"] for k in filled)
    if groups != {"Receptor": 142, "Transporter": 5, "Ion Channel": 2}:
        raise ValueError("unexpected filled conflict parents")


def verify_conflicts(
    rows: Iterable[Row], remaining: Iterable[Row], predicates: Iterable[str]
) -> ConflictReport:
    """Match a union of codes once per target, independently of review conflicts."""
    if set(predicates) != _CODES:
        raise ValueError("unexpected conflict filter")
    source = _index(rows)
    gaps = _index(remaining)
    matches = {
        k: sorted(_labels(r["conflict_codes"]) & _CODES) for k, r in source.items()
    }
    conflicts = {k: v for k, v in matches.items() if v}
    filled = {k for k in conflicts if tier(source[k]) == "specific"}
    rest = set(conflicts) - filled
    expected = {k for k, r in gaps.items() if r["gold_conflict"] == "1"}
    _require_conflict_membership(rest, filled, expected)
    _require_filled_conflict_parents(source, filled)
    return {
        "conflicts": len(conflicts),
        "concrete": len(filled),
        "remaining": len(rest),
        "concrete_sha256": _digest(filled),
        "by_id": conflicts,
    }


def _snapshot(path: Path, version: int, table_id: str) -> dict[str, Row]:
    table = DeltaTable(str(path), version=version)
    if table.version() != version or str(table.metadata().id) != table_id:
        raise ValueError("unexpected Delta snapshot")
    data = table.to_pyarrow_table(
        filters=[("_is_current", "=", True)] if table_id == _GOLD else None
    )
    return _index(data.to_pylist(), entities=True)


def _diff(before: Row, after: Row) -> DiffReport:
    old = _labels(before["effective_subclasses"])
    new = _labels(after["effective_subclasses"])
    return {
        "from": before["effective_class"],
        "to": after["effective_class"],
        "removed": sorted(old - new),
        "added": sorted(new - old),
        "prior_raw": before["effective_subclasses"],
        "new_raw": after["effective_subclasses"],
    }


def _silver_losses(silver: dict[str, Row], active: dict[str, Row]) -> list[str]:
    if silver.keys() != active.keys():
        raise ValueError("silver cohort drift")
    data = [{k: active[key][k] for k in _FIELDS} for key in sorted(active)]
    payload = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    expected = "9c2fe55f5bff50ff79e7a1c1f203b0d392f5aacf01ac1422a340d85eae61b308"  # pragma: allowlist secret
    if hashlib.sha256(payload.encode()).hexdigest() != expected:
        raise ValueError("silver active drift")
    losses = sorted(
        k
        for k in silver
        if tier(active[k]) == "specific" and tier(silver[k]) != "specific"
    )
    if len(losses) != 16:
        raise ValueError("silver loss drift")
    return losses


def _historical_additions(path: Path, gold: dict[str, Row]) -> dict[str, int]:
    original = _snapshot(path, 11, _GOLD)
    middle = _snapshot(path, 12, _GOLD)
    if original.keys() != gold.keys() or middle.keys() != gold.keys():
        raise ValueError("historical cohort drift")
    added = {
        k: 12 if middle[k]["effective_class"] else 13
        for k in sorted(gold)
        if not original[k]["effective_class"] and gold[k]["effective_class"]
    }
    if Counter(added.values()) != {12: 644, 13: 41}:
        raise ValueError("historical parent drift")
    return added


def _checked_snapshots(
    gold_path: Path,
    silver_path: Path,
    *,
    silver_active: Iterable[Row],
    control: Iterable[Row],
    active: Iterable[Row],
    l2c: Iterable[Row],
    remaining: Iterable[Row],
) -> tuple[
    dict[str, Row],
    dict[str, Row],
    dict[str, Row],
    dict[str, Row],
    dict[str, Row],
    dict[str, Row],
    list[str],
    dict[str, int],
]:
    gold = _snapshot(gold_path, 13, _GOLD)
    silver = _snapshot(silver_path, 24, _SILVER)
    if len(silver) != 10714 or not gold.keys() <= silver.keys():
        raise ValueError("Silver key drift")
    silver_losses = _silver_losses(silver, _index(silver_active))
    additions = _historical_additions(gold_path, gold)
    old, baseline, next_profile = _index(active), _index(control), _index(l2c)
    for records, tag in (
        (gold, "control"),
        (baseline, "control"),
        (old, "active"),
        (next_profile, "l2c"),
    ):
        _projection(records, tag)
    gaps = _index(remaining)
    actual = {k: tier(r) for k, r in gold.items() if tier(r) != "specific"}
    if actual != {k: r["gold_tier"] for k, r in gaps.items()}:
        raise ValueError("remaining membership or tier drift")
    return gold, silver, old, baseline, next_profile, gaps, silver_losses, additions


def _matrix_row(
    key: str,
    gold: dict[str, Row],
    old: dict[str, Row],
    next_profile: dict[str, Row],
    gaps: dict[str, Row],
    conflicts: ConflictReport,
) -> MatrixRow:
    return {
        "identity": {
            field: gold[key][field]
            for field in (
                "entity_id",
                "target_type",
                "primary_component_id",
                "component_accessions",
                "taxonomy_id",
                "component_descriptions",
            )
        },
        "evidence": {
            field: gold[key][field]
            for field in (
                "iuphar_class",
                "iuphar_subclasses",
                "local_class",
                "local_subclasses",
                "decision_status",
                "classification_evidence_refs",
                "effective_source",
                "target_class_profile_sha256",
            )
        },
        "before": _diff(old[key], gold[key]),
        "after": _diff(gold[key], next_profile[key]),
        "tier": tier(gold[key]),
        "conflicts": conflicts["by_id"].get(key, []),
        "remaining": gaps.get(key),
        "status": gold[key]["target_subclass_status"],
        "review": "PENDING" if key in conflicts["by_id"] else "INVENTORIED",
    }


def _audit_matrix(
    gold: dict[str, Row],
    old: dict[str, Row],
    next_profile: dict[str, Row],
    gaps: dict[str, Row],
    conflicts: ConflictReport,
) -> tuple[dict[str, MatrixRow], dict[str, DiffReport], list[str]]:
    changes = {
        k: _diff(old[k], r)
        for k, r in gold.items()
        if old[k]["effective_class"] != r["effective_class"]
    }
    actual = {k for k, r in gold.items() if tier(r) != "specific"}
    losses = sorted(k for k in actual if tier(old[k]) == "specific")
    matrix: dict[str, MatrixRow] = {
        k: _matrix_row(k, gold, old, next_profile, gaps, conflicts)
        for k in sorted(gold)
    }
    return matrix, changes, losses


def verify_gold_baseline(
    gold_path: Path,
    silver_path: Path,
    *,
    silver_active: Iterable[Row],
    control: Iterable[Row],
    active: Iterable[Row],
    l2c: Iterable[Row],
    remaining: Iterable[Row],
    predicates: Iterable[str],
) -> BaselineReport:
    """Check actual Gold and Silver, then replay the three pinned Gold decisions."""
    (
        gold,
        silver,
        old,
        baseline,
        next_profile,
        gaps,
        silver_losses,
        additions,
    ) = _checked_snapshots(
        gold_path,
        silver_path,
        silver_active=silver_active,
        control=control,
        active=active,
        l2c=l2c,
        remaining=remaining,
    )
    conflicts = verify_conflicts(gold.values(), gaps.values(), predicates)
    if conflicts != verify_conflicts(baseline.values(), gaps.values(), predicates):
        raise ValueError("control conflict drift")
    matrix, changes, losses = _audit_matrix(gold, old, next_profile, gaps, conflicts)
    actual = sum(1 for row in gold.values() if tier(row) != "specific")
    return {
        "status": "SNAPSHOTS_VERIFIED",
        "sha9142": _digest(gold),
        "parents": sum(bool(r["effective_class"]) for r in gold.values()),
        "specific": len(gold) - actual,
        "silver": len(silver),
        "gold": len(gold),
        "conflicts": conflicts,
        "parent_fills": sum(not v["from"] for v in changes.values()),
        "parent_changes": sum(bool(v["from"]) for v in changes.values()),
        "gold_losses": losses,
        "matrix": matrix,
        "silver_losses": silver_losses,
        "parent_additions": additions,
    }


def detect_swap_unchanged_count(
    original: dict[str, str], swapped: dict[str, str]
) -> bool:
    """Differentiate label permutations from changed cohorts or counts."""
    return (
        original.keys() == swapped.keys()
        and original != swapped
        and Counter(original.values()) == Counter(swapped.values())
    )
