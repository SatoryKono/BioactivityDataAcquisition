"""Audit ChEMBL37 candidate hierarchy and terminal RF005 baseline cohorts."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import zstandard
from deltalake import DeltaTable

from bioetl.domain.normalization.target_candidate_policy import (
    BASELINES,
    CandidatePolicy,
)
from iuphar_target_class.candidate_protein_class import ProteinClassCatalog
from iuphar_target_class.cascade_fallback import component_scope

_CONFIG = Path("configs/reference/iuphar/candidate-v4")
_EVIDENCE = Path("reports/evidence")


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _rows(output, layer, passport):
    table = DeltaTable(str(output / layer / "chembl/target"), version=0)
    pin = passport["tables"]["target_" + layer]
    assert table.metadata().id == BASELINES["target_" + layer] == pin["delta_id"]
    records = table.to_pyarrow_table().to_pylist()
    rows = {r["target_id"]: r for r in records}
    assert len(rows) == len(records) == pin["rows"]
    assert (
        _digest("".join(k + "\n" for k in sorted(rows)).encode())
        == passport["source_" + layer]["sorted_ids_lf"]
    )
    return rows


def _relations(bronze, manifest):
    entries = [
        r
        for r in csv.DictReader(manifest.open(encoding="utf8"))
        if r["relative_path"].startswith("chembl/target_protein_classification/")
    ]
    assert len(entries) == 22
    result = defaultdict(list)
    for entry in entries:
        blob = (bronze / entry["relative_path"]).read_bytes()
        assert _digest(blob) == entry["sha256"]
        with zstandard.ZstdDecompressor().stream_reader(blob) as stream:
            data = stream.read()
        assert _digest(data) == entry["jsonl_sha256"]
        lines = data.splitlines()
        assert len(lines) == int(entry["rows"])
        for line in lines:
            row = json.loads(line)
            assert row["chembl_release"] == "ChEMBL_37"
            result[row["target_id"]].append(row)
    assert sum(map(len, result.values())) == 10885
    return result


def _lookup(row, relations, catalog):
    key = row["target_id"]
    evidence = relations.get(key, [])
    scope = component_scope(row)
    body = json.dumps(
        sorted(evidence, key=lambda item: json.dumps(item, sort_keys=True)),
        sort_keys=True,
        separators=(",", ":"),
    )
    payload = {
        "release": "ChEMBL_37",
        "target_id": key,
        "source_hash": _digest(body.encode()),
        "classifications": evidence,
    }
    return (
        catalog.resolve({**row, "candidate_protein_classifications": payload}, scope)
        if scope
        else None
    ), len(evidence)


def _step7(gold, relations, catalog, owner):
    with (_EVIDENCE / "15051/assignments.csv").open(encoding="utf8") as stream:
        prior = {r["target_id"]: r for r in csv.DictReader(stream) if r["step"] == "7"}
    assert len(prior) == 1694
    for key, before in sorted(prior.items()):
        hit, count = _lookup(gold[key], relations, catalog)
        yield {
            "target_id": key,
            "parent": before["parent"],
            "old_mode": before["subclass"],
            "owner_hold": key in owner,
            "relation_rows": count,
            "mapped_label": hit.label if hit else "",
            "mapped_class": hit.parent if hit else "",
            "anchor_id": hit.class_id if hit else "",
            "level": hit.level if hit else "",
            "disposition": "OWNER_HOLD"
            if key in owner
            else "MAPPED_CANDIDATE"
            if hit
            else "NO_BOUND_MAPPING",
        }


def _terminal(rows, relations, catalog, owner, *, cohort):
    for key, row in sorted(rows.items()):
        hit, count = _lookup(row, relations, catalog)
        no_component = component_scope(row) is None
        if no_component:
            disposition = "INCOMPLETE_IDENTITY_KEY"
        elif key in owner:
            disposition = "OWNER_HOLD"
        elif row["target_working_subclass"]:
            disposition = "PRESERVE_WORKING_SUBCLASS"
        elif hit:
            disposition = "MAPPED_CANDIDATE"
        elif row["effective_class"] is None:
            disposition = "UNKNOWN_PARENT"
        else:
            disposition = "NO_ADMITTED_SUBCLASS_EVIDENCE"
        yield {
            "cohort": cohort,
            "target_id": key,
            "pref_name": row["pref_name"],
            "taxonomy_id": row["taxonomy_id"],
            "component_id": row["primary_component_id"],
            "component_accessions": row["component_accessions"],
            "effective_class": row["effective_class"],
            "target_working_subclass": row["target_working_subclass"],
            "decision_status": row["decision_status"],
            "component_missing": no_component,
            "relation_rows": count,
            "mapped_class": hit.parent if hit else "",
            "mapped_label": hit.label if hit else "",
            "disposition": disposition,
        }


def _write(path, rows):
    with path.open("x", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(
        path.name, _digest(path.read_bytes()), Counter(r["disposition"] for r in rows)
    )


def run(output, bronze, manifest, new_dir):
    policy = CandidatePolicy((_CONFIG / "admission-v1.json").read_bytes())
    catalog = ProteinClassCatalog.load(
        (_CONFIG / "chembl-protein-class-v1.json").read_bytes()
    )
    raw = (_EVIDENCE / "15101/passport.json").read_bytes()
    assert _digest(raw.replace(b"\r\n", b"\n")) == policy.baseline_sha256
    passport = json.loads(raw)
    gold, silver = (_rows(output, layer, passport) for layer in ("gold", "silver"))
    gold_remaining = {k: gold[k] for k in passport["remaining_ids"]}
    assert len(gold_remaining) == 21 and all(
        not row["effective_class"] and not row["target_working_subclass"]
        for row in gold_remaining.values()
    )
    extra = {k: r for k, r in silver.items() if k not in gold}
    assert len(extra) == 1572
    assert sum(not row["target_working_subclass"] for row in extra.values()) == 431
    assert (
        sum(
            not row["effective_class"] and not row["target_working_subclass"]
            for row in extra.values()
        )
        == 401
    )
    assert {k for k, r in extra.items() if r["primary_component_id"] is None} == {
        "CHEMBL5500294",
        "CHEMBL5500295",
    }
    owner = {
        r["request"]["target_id"]
        for r in map(
            json.loads,
            (_CONFIG / "owner-decisions-v1.jsonl")
            .read_text(encoding="utf8")
            .splitlines(),
        )
    }
    assert len(owner) == 979
    rel = _relations(bronze, manifest)
    new_dir.mkdir(exist_ok=False, parents=True)
    _write(new_dir / "step7-1694.csv", list(_step7(gold, rel, catalog, owner)))
    _write(
        new_dir / "gold-remaining-21.csv",
        list(_terminal(gold_remaining, rel, catalog, owner, cohort="gold_remaining")),
    )
    _write(
        new_dir / "silver-only-1572.csv",
        list(_terminal(extra, rel, catalog, owner, cohort="silver_only")),
    )


if __name__ == "__main__":
    run(*(Path(arg) for arg in sys.argv[1:]))
