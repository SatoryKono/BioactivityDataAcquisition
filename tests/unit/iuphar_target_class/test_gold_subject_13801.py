"""Replay the subject packet and check class-significant controls."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from iuphar_target_class.gold_subject_qualification import _decision, main

pytestmark = pytest.mark.unit

ROOT = (
    Path(__file__).resolve().parents[3] / "data/iuphar_target_class/gold-qualification"
)
ISSUE = "13801"
FOLDER = ROOT / ISSUE


def _rows(file: str) -> dict[str, dict]:
    return {
        r["target_id"]: r
        for line in (FOLDER / file).read_bytes().splitlines()
        if (r := json.loads(line))
    }


def test_rebuilds_structural_and_complex_decisions() -> None:
    assert main(["--root", str(ROOT), "--issue", ISSUE]) == 0
    decisions = _rows("decisions.jsonl")
    assert len(decisions) == 56
    assert sum(r["status"] == "qualified" for r in decisions.values()) == 53
    assert all(
        r["reference"] and r["input_sha256"]
        for r in decisions.values()
        if r["status"] == "qualified"
    )


def test_individual_subunit_evidence_and_human_arp_holds() -> None:
    rows = _rows("decisions.jsonl")
    assert (
        rows["CHEMBL4105857"]["reason"]
        == rows["CHEMBL6090"]["reason"]
        == "subunit_function_unresolved"
    )
    assert rows["CHEMBL5724678"]["reason"] == "independent_class_conflict"
    controls = _rows("controls.jsonl")
    assert controls["CHEMBL4284"]["effective_source"] == "keyword_rule"
    assert controls["CHEMBL4703"]["effective_source"] == "iuphar_normalized"
    assert "GO:Cyto" not in controls["CHEMBL3308914"]["matched_rules"]


def test_escrt_membership_and_rpa_require_appropriate_component_and_gene() -> None:
    cases = _rows("observations.jsonl")
    policy = json.loads((FOLDER / "policy.json").read_bytes())
    row = deepcopy(cases["CHEMBL4879506"])
    row["features"]["go_terms"] = [
        t for t in row["features"]["go_terms"] if t["term"] != "ESCRT III complex"
    ]
    assert _decision(row, policy)["reason"] == "name_gene_or_specific_complex_mismatch"
    row = deepcopy(cases["CHEMBL1764940"])
    row["features"]["gene_symbol"] = "RPA3"
    assert _decision(row, policy)["reason"] == "name_gene_or_specific_complex_mismatch"
