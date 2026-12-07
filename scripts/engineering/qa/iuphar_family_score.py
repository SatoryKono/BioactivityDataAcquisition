"""Recompute the preregistered family metrics from the two blind reviews."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from math import sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "reports/evidence/13858"


def read(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


def exact(row):
    return row["status"], tuple(sorted(map(str, row["family_ids"])))


def wilson(correct, assigned):
    if not assigned:
        return None
    z = 1.959963984540054
    proportion = correct / assigned
    divisor = 1 + z * z / assigned
    center = (proportion + z * z / (2 * assigned)) / divisor
    margin = (
        z
        * sqrt(proportion * (1 - proportion) / assigned + z * z / (4 * assigned**2))
        / divisor
    )
    return [round(max(center - margin, 0), 7), round(min(center + margin, 1), 7)]


def summarize_strata(counts):
    strata = {}
    for name, count in sorted(counts.items()):
        n, assigned, correct = count["n"], count["assigned"], count["correct"]
        interval = wilson(correct, assigned)
        official = count["reference_official"]
        direct_coverage = count["official_correct"] / official if official else None
        allow = (
            assigned >= 35
            and not count["wrong"]
            and interval[0] >= 0.90
            and (
                name != "direct_accession"
                or (direct_coverage is not None and direct_coverage >= 0.90)
            )
        )
        strata[name] = {
            **count,
            "precision": correct / assigned if assigned else None,
            "wilson95": interval,
            "assignment_coverage": assigned / n,
            "direct_coverage": direct_coverage,
            "decision": "PASS" if allow else "No-Go",
        }
        if name == "supplemental_protein_complex":
            strata[name]["decision"] = "OUT_OF_SCOPE"
    return strata


def calculate():
    registry = {r["case"]: r for r in read("cohort-registry")}
    for r in read("supplemental-blind-source"):
        registry[r["case"]] = {
            "target_id": r["subject"]["target_id"],
            "stratum": "supplemental_protein_complex",
        }
    first = {r["case"]: r for r in read("review-A")["rows"]}
    second = {r["case"]: r for r in read("review-B")}
    adjudicated = {r["case"]: r for r in read("adjudication")}
    predicted = read("sealed-candidate-output")
    assert set(registry) == set(first) == set(second) == set(predicted)
    assert set(adjudicated) == {
        k for k in registry if exact(first[k]) != exact(second[k])
    }
    counts = defaultdict(Counter)
    details = []
    positives = {"official", "local", "ancestor"}
    for k, record in sorted(registry.items()):
        reference = adjudicated.get(k, first[k])
        observed = predicted[k]
        expected_status, expected_families = exact(reference)
        status, families = exact(observed)
        status = {"unassigned": "abstain"}.get(status, status)
        assert status not in positives or families, (k, status)
        assigned = status in positives
        correct = (
            assigned and status == expected_status and families == expected_families
        )
        count = counts[record["stratum"]]
        count.update(
            {
                "n": 1,
                "assigned": int(assigned),
                "correct": int(correct),
                "wrong": int(assigned and not correct),
                "abstained": int(status == "abstain"),
                "conflicts": int(status == "conflicting"),
                "out_of_scope": int(status == "out_of_scope"),
                "reference_official": int(expected_status == "official"),
                "reference_local": int(expected_status == "local"),
                "reference_ancestor": int(expected_status == "ancestor"),
                "reference_abstain": int(expected_status == "abstain"),
                "reference_out_of_scope": int(expected_status == "out_of_scope"),
                "reference_conflict": int(expected_status == "conflicting"),
                "official_correct": int(correct and expected_status == "official"),
                "reviewer_disagreements": int(k in adjudicated),
                "candidate_differences": int(
                    (status, families) != (expected_status, expected_families)
                ),
            }
        )
        details.append(
            {
                "case": k,
                "target_id": record["target_id"],
                "stratum": record["stratum"],
                "candidate": status,
                "candidate_family_ids": families,
                "reference": expected_status,
                "reference_family_ids": expected_families,
                "adjudicated": k in adjudicated,
                "exact_assignment": correct,
                "candidate_reason": observed["reason"],
                "reference_reason": reference["reason"],
            }
        )
    strata = summarize_strata(counts)
    return {
        "decision": "FAIL"
        if any(x["wrong"] or x["decision"] == "No-Go" for x in strata.values())
        else "PASS",
        "strata": strata,
        "cases": details,
    }


def main() -> int:
    """Recompute independent IUPHAR family metrics."""
    print(json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
