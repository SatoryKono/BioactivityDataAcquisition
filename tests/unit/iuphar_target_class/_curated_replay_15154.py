"""Rebuild the RF-002 cohort from the 9,142 Gold keys of #15101."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from collections import Counter

from tests.unit.iuphar_target_class._nuclear_replay_15157 import (
    _classify,
    _load,
    _source,
)


def cohort(output: Path):
    keys = set(_load("15101/regression.csv"))
    owners = _load("14782/decisions-979.csv")
    gold = _source(output, "gold", keys)
    silver = _source(output, "silver", keys)
    baseline = _classify(silver, "3.7.0")
    candidates = {
        k
        for k, row in baseline.items()
        if row["local_class"] == "Receptor.Nuclear receptor"
        and row["effective_class"] is None
    }
    assert not candidates.intersection(_load("14818/decisions.csv"))
    assert len(candidates) == 140 and len(candidates.intersection(owners)) == 71
    assert (
        hashlib.sha256(
            ("".join(k + "\n" for k in sorted(candidates))).encode()
        ).hexdigest()
        == "cebfca0c9f2c124c4f8ce7ba12ef7f36eaf33717b6d53fff192727c2f5c5d7e4"
    )
    fresh = _classify({k: silver[k] for k in sorted(candidates)}, "4.0.0")
    assert Counter(gold[k]["effective_class"] for k in candidates) == {
        "Other Protein Target": 138,
        "Enzyme": 1,
        None: 1,
    }
    assert all(gold[k]["target_working_subclass"] is None for k in candidates)
    for key in sorted(candidates):
        source = gold[key]
        before = baseline[key]
        after = fresh[key]
        assert before["decision_status"] == after["decision_status"]
        assert all(after[f] == v for f, v in before.items() if f.startswith("iuphar_"))
        assert before["target_working_subclass"] is None
        yield {
            "target_id": key,
            "component_id": int(source["primary_component_id"]),
            "taxon": source["taxonomy_id"],
            "accessions": source["component_accessions"],
            "pref_name": source["pref_name"],
            "standard_class": before["effective_class"],
            "standard_working": before["target_working_subclass"],
            "baseline_class": source["effective_class"],
            "baseline_working": source["target_working_subclass"],
            "baseline_labels": source["effective_subclasses"],
            "candidate_class": after["effective_class"],
            "candidate_working": after["target_working_subclass"],
            "decision_status": after["decision_status"],
            "route": "owner_15158" if key in owners else "remainder_15156",
            "owner_label": owners.get(key, {}).get("approved_label"),
            "review": _review(key, after),
        }


def _review(key, projection):
    if key == "CHEMBL5291557":
        return "hold_baseline_enzyme_no_direct_ec"
    if key == "CHEMBL2010625":
        return "missing_class_no_direct_membership"
    if key == "CHEMBL4977":
        return "exact_jun_component"
    if key in ("CHEMBL3616359", "CHEMBL4630818"):
        return "exclude_unconfirmed_nuclear_vote"
    return "hold_" + json.loads(projection["target_subclass_evidence"])["reason"]


if __name__ == "__main__":
    import sys

    records = list(cohort(Path(sys.argv[1])))
    with Path(sys.argv[2]).open("x", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(records[0]), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(records)
