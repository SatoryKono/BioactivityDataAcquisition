"""RF-102. Join historical evidence without treating AI review as admission."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

Row = Mapping[str, str]
EVIDENCE = Path("reports/evidence/target-gold-v13")
OWNER_SHA = "9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f"  # pragma: allowlist secret
FLAGS_SHA = "ea412675049d2344bfe2490a8cdeb4905a3a83c39d641f5d47acb78601717532"  # pragma: allowlist secret
_REVIEW = {"OWNER_CONFLICT", "REVIEW_DISAGREEMENT", "REQUIRES_HUMAN_REVIEW"}
_CRITICAL = {"old_parent_hold", "requires_review76", "prior_reviews34"}


def _read(path: Path, sha: str | None = None) -> list[dict[str, str]]:
    raw = path.read_bytes()
    if sha and hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("input SHA mismatch")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))


def _index(rows: Iterable[Row], size: int) -> dict[str, Row]:
    result: dict[str, Row] = {}
    for item in rows:
        key = item["target_id"]
        if not key or key in result:
            raise ValueError("duplicate or empty target")
        result[key] = item
    if len(result) != size:
        raise ValueError("incomplete cohort")
    return result


def _history(item: Row, parent: Row | None) -> set[str]:
    result = set()
    if parent:
        for field, source in (
            ("component_id", "component_id"),
            ("accession", "uniprot_accession"),
            ("taxonomy_id", "taxon"),
            ("gold_parent", "parent"),
            ("gold_decision", "decision_status_gold_v13"),
        ):
            if not item[source] or item[source] != parent[field]:
                raise ValueError(
                    f"identity or parent drift: {item['target_id']} {field}"
                )
        if parent["verdict"] == "HOLD":
            result.add("old_parent_hold")
    if item["decision_status_gold_v13"] == "requires_review":
        result.add("requires_review76")
    if item["review_conflict"] == "1":
        result.add("prior_reviews34")
    decision = item["review_decision"]
    if decision.endswith("_HOLD") or decision in _REVIEW:
        result.add("history_" + decision)
    return result


def _flags(rows: Iterable[Row], owners: dict[str, Row]) -> dict[str, set[str]]:
    by_key: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        key, flag = row["target_id"], row["flag"]
        if key not in owners or not flag or flag in by_key[key]:
            raise ValueError("unmatched or duplicate flag")
        by_key[key].add(flag)
    payload = "".join(
        f"{k}\t{flag}\n" for k in sorted(by_key) for flag in sorted(by_key[k])
    )
    if hashlib.sha256(payload.encode()).hexdigest() != FLAGS_SHA:
        raise ValueError("RF-102 flag fingerprint mismatch")
    return by_key


def verify_parent_matrix(
    owner_csv: Path | None = None,
    flags_csv: Path | None = None,
    *,
    evidence: Path = EVIDENCE,
) -> dict[str, Any]:
    """Account for every parent and approved ID. Historical warnings stay unresolved."""
    parents = _index(_read(evidence / "rf005a-independent.csv"), 685)
    verdicts = Counter(p["verdict"] for p in parents.values())
    decisions = Counter(p["gold_decision"] for p in parents.values())
    if (
        verdicts != {"SUPPORTED": 223, "HOLD": 461, "CONFLICT": 1}
        or decisions["requires_review"] != 72
    ):
        raise ValueError("parent review drift")
    summary: dict[str, Any] = {
        "status": "BLOCKED",
        "added": len(parents),
        "verdicts": dict(verdicts),
        "historical_parents": {k: dict(parents[k]) for k in sorted(parents)},
        "new_assignments": 0,
    }
    if (
        not owner_csv
        or not flags_csv
        or not owner_csv.is_file()
        or not flags_csv.is_file()
    ):
        return summary
    owners = _index(_read(owner_csv, OWNER_SHA), 979)
    flags = _flags(_read(flags_csv), owners)
    overlap = owners.keys() & parents.keys()
    cross = Counter(parents[k]["verdict"] for k in overlap)
    if cross != {"SUPPORTED": 105, "HOLD": 123}:
        raise ValueError("parent overlap mismatch")
    result = {}
    risk, history = set(), set()
    for key, owner in sorted(owners.items()):
        prior = _history(owner, parents.get(key))
        actual = flags.get(key, set())
        if prior != {f for f in actual if f.startswith("history_") or f in _CRITICAL}:
            raise ValueError(f"historical flags differ for {key}")
        if prior & _CRITICAL:
            risk.add(key)
        if prior - _CRITICAL:
            history.add(key)
        result[key] = {
            "historical_parent": parents[key]["verdict"] if key in parents else None,
            "flags": sorted(actual),
            "in_l2c": owner["in_l2c"] == "1",
            "review_state": "HOLD" if actual else "PENDING_INDEPENDENT_REVIEW",
            "write_allowed": False,
        }
    sizes = (
        len(risk),
        len(history),
        len(history | risk),
        len(flags),
        sum(map(len, flags.values())),
    )
    if sizes != (187, 373, 477, 479, 792):
        raise ValueError("risk union drift")
    return {
        **summary,
        "status": "PENDING_REVIEW",
        "overlap": dict(cross),
        "risk": len(risk),
        "history": len(history),
        "review_union": len(history | risk),
        "flagged": len(flags),
        "flag_count": sizes[-1],
        "cases": result,
    }


def build_report(owner_csv: Path, flags_csv: Path, output: Path) -> Path:
    """Write only to a fresh local audit file."""
    report = verify_parent_matrix(owner_csv, flags_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, sort_keys=True, ensure_ascii=False, indent=2)
    return output
