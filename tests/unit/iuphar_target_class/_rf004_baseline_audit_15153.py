"""Reconstruct the exact 309 RF-004 residual from the frozen #15101 tables."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

from deltalake import DeltaTable

from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CandidatePolicy,
)
from iuphar_target_class.cascade_catalog import Catalog
from tests.unit.iuphar_target_class._step7_guarded_replay_15153 import _sha

_EVIDENCE = Path("reports/evidence")
_CONFIG = Path("configs/reference/iuphar/candidate-v4")
_OWNER_SHA = "2af71ed6a4c0eee0921660d4ef927ac1d2bf48021c15aee90bc26409305098e4"  # pragma: allowlist secret
_FIELDS = (
    "target_id",
    "effective_class",
    "target_working_subclass",
    "effective_subclasses",
    "target_subclass_status",
    "ec_assignment_status",
)


def _source(output, layer, passport):
    pin = passport["tables"]["target_" + layer]
    table = DeltaTable(str(output / layer / "chembl/target"), version=0)
    assert table.metadata().id == pin["delta_id"] == BASELINES["target_" + layer]
    rows = table.to_pyarrow_table(columns=list(_FIELDS)).to_pylist()
    result = {r["target_id"]: r for r in rows}
    assert len(rows) == len(result) == pin["rows"]
    assert (
        _sha("".join(k + "\n" for k in sorted(result)).encode())
        == passport["source_" + layer]["sorted_ids_lf"]
    )
    return result


def _nuclear(row, labels):
    return (row["effective_class"], row["target_working_subclass"], labels) == (
        "Receptor",
        "Nuclear hormone receptors",
        ["Nuclear receptor"],
    )


def records(output):
    policy = CandidatePolicy((_CONFIG / "admission-v1.json").read_bytes())
    catalog = Catalog.load((_CONFIG / "cascade-v1.jsonl").read_bytes(), policy)
    raw_passport = (_EVIDENCE / "15101/passport.json").read_bytes()
    assert _sha(raw_passport) == policy.baseline_sha256
    passport = json.loads(raw_passport)
    owner_raw = (_EVIDENCE / "14782/decisions-979.csv").read_bytes()
    assert _sha(owner_raw) == _OWNER_SHA
    owner = {r["target_id"] for r in csv.DictReader(owner_raw.decode().splitlines())}
    assert len(owner) == 979
    gold = _source(output, "gold", passport)
    silver = _source(output, "silver", passport)
    assert gold.keys() <= silver.keys()
    for key in gold:
        assert gold[key] == silver[key]
    for layer, rows in (("gold", gold), ("silver", silver)):
        for key, row in sorted(rows.items()):
            working = row["target_working_subclass"]
            labels = json.loads(row["effective_subclasses"] or "[]")
            if not working or working in labels:
                continue
            nuclear = _nuclear(row, labels)
            assert not (nuclear and key in owner)
            route = (
                "RF003_OWNER_REVIEW"
                if key in owner
                else "RF001_NUCLEAR_EQUIVALENCE"
                if nuclear
                else "RF004_RESIDUAL"
            )
            if key not in gold:
                route = "SILVER_ONLY_ADDITIONAL"
            relationship = (
                "RF001_EQUIVALENCE"
                if nuclear
                else catalog.nonliteral_relationship(
                    row["effective_class"],
                    working,
                    labels,
                    ec_status=row["ec_assignment_status"],
                )
            )
            yield {"layer": layer, **row, "route": route, "relationship": relationship}


if __name__ == "__main__":
    result = list(records(Path(sys.argv[1])))
    counts = Counter(
        (r["layer"], r["route"], r["target_subclass_status"]) for r in result
    )
    assert counts["gold", "RF004_RESIDUAL", "official"] == 305
    assert counts["gold", "RF004_RESIDUAL", "local"] == 4
    assert sum(v for k, v in counts.items() if k[0] == "gold") == 471
    assert sum(v for k, v in counts.items() if k[0] == "silver") == 552
    with Path(sys.argv[2]).open("x", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(result[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
    print(counts)
