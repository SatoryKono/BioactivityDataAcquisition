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
ISSUE = "13800"
FOLDER = ROOT / ISSUE


def _rows(file: str) -> dict[str, dict]:
    return {
        r["target_id"]: r
        for line in (FOLDER / file).read_bytes().splitlines()
        if (r := json.loads(line))
    }


def test_rebuilds_ligand_and_regulator_decisions() -> None:
    assert main(["--root", str(ROOT), "--issue", ISSUE]) == 0
    decisions = _rows("decisions.jsonl")
    assert len(decisions) == 97
    assert sum(r["status"] == "qualified" for r in decisions.values()) == 97
    assert all(
        r["reference"] and r["input_sha256"]
        for r in decisions.values()
        if r["status"] == "qualified"
    )


def test_ligand_receptor_cyclin_kinase_and_gef_gtpase_pairs() -> None:
    decisions = _rows("decisions.jsonl")
    assert decisions["CHEMBL1649052"]["rule_id"] == "GO:Ligand"
    assert decisions["CHEMBL4295918"]["rule_id"] == "GEF"
    for rid, label in (
        ("CHEMBL4015", "GO:Ligand"),
        ("CHEMBL3898", "GO:Ligand"),
        ("CHEMBL4739699", "GO:Ligand"),
        ("CHEMBL301", "Cyclin"),
        ("CHEMBL1795102", "GEF"),
    ):
        assert label not in _rows("controls.jsonl")[rid]["matched_rules"]


def test_transcription_factor_member_and_gef_function_must_match() -> None:
    cases = _rows("observations.jsonl")
    policy = json.loads((FOLDER / "policy.json").read_bytes())
    row = deepcopy(next(r for r in cases.values() if r["rule_id"] == "TF"))
    row["features"]["gene_symbol"] = "FOXH9"
    assert _decision(row, policy)["reason"] == "name_gene_or_specific_complex_mismatch"
    row = deepcopy(cases["CHEMBL4295918"])
    row["review"]["positive_go"] = [{"id": "GO:0005515"}]
    assert _decision(row, policy)["reason"] == "missing_qualified_review_go"
    assert all(r["proposed_class"] == "Other Protein Target" for r in cases.values())
