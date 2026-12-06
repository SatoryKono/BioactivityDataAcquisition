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
ISSUE = "13799"
FOLDER = ROOT / ISSUE


def _rows(file: str) -> dict[str, dict]:
    return {
        r["target_id"]: r
        for line in (FOLDER / file).read_bytes().splitlines()
        if (r := json.loads(line))
    }


def test_rebuilds_ribosome_translation_and_rna_decisions() -> None:
    assert main(["--root", str(ROOT), "--issue", ISSUE]) == 0
    decisions = _rows("decisions.jsonl")
    assert len(decisions) == 166
    assert sum(r["status"] == "qualified" for r in decisions.values()) == 164
    assert all(
        r["reference"] and r["input_sha256"]
        for r in decisions.values()
        if r["status"] == "qualified"
    )


def test_ribosome_initiation_and_rna_counterexamples() -> None:
    rows = _rows("controls.jsonl")
    cases = [
        "CHEMBL6066939",
        "CHEMBL4295776",
        "CHEMBL4105852",
        "CHEMBL2062352",
        "CHEMBL5725120",
        "CHEMBL4295961",
        "CHEMBL6067353",
        "CHEMBL5724779",
    ]
    for rid in cases:
        assert rows[rid]["checked_rule"] not in rows[rid]["matched_rules"]
    decisions = _rows("decisions.jsonl")
    assert decisions["CHEMBL6066916"]["reason"] == "ambiguous_component_gene_symbol"
    assert decisions["CHEMBL4296007"]["reason"] == "independent_class_conflict"
    assert decisions["CHEMBL6066175"]["status"] == "qualified"


def test_general_rna_binding_or_complex_catalysis_cannot_assign_class() -> None:
    rows = _rows("observations.jsonl")
    policy = json.loads((FOLDER / "policy.json").read_bytes())
    row = deepcopy(rows["CHEMBL1229013"])
    row["pref_name"] = "Generic RNA binding partner"
    assert _decision(row, policy)["status"] == "hold"
    for rule in ("GO:Ribo", "GO:Init", "GO:RNA"):
        row = deepcopy(
            next(r for r in rows.values() if r["rule_id"] == rule and r["features"])
        )
        row["intrinsic_reactions"] = [
            "independently assigned reaction for this subunit"
        ]
        assert _decision(row, policy)["status"] == "hold"
