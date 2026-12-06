"""Offline regression checks for SLC, TRP and intrinsic Rho hydrolysis."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from iuphar_target_class.gold_subject_qualification import _decision, main

from iuphar_target_class.primary_component import project_primary_component

pytestmark = pytest.mark.unit

ROOT = (
    Path(__file__).resolve().parents[3] / "data/iuphar_target_class/gold-qualification"
)
FOLDER = ROOT / "13798"


def rows(name: str) -> list[dict]:
    return [json.loads(line) for line in (FOLDER / name).read_bytes().splitlines()]


def test_replay_counts_and_sources() -> None:
    assert main(["--root", str(ROOT), "--issue", "13798"]) == 0
    candidates = rows("decisions.jsonl")
    assert len(candidates) == 10
    assert [
        (r["accession"], r["reason"]) for r in candidates if r["status"] == "hold"
    ] == [("A0A1D5QMT1", "experimental_sequence_not_bound")]
    controls = rows("controls.jsonl")
    direct = [
        r
        for r in controls
        if r["effective_source"] == "iuphar_normalized"
        and r["control_kind"] == "existing_assignment"
    ]
    assert (
        sum(
            r["checked_rule"] == "TRP" and r["effective_class"] == "Ion Channel"
            for r in direct
        )
        == 26
    )
    assert (
        sum(
            r["checked_rule"] == "SLC" and r["effective_class"] == "Transporter"
            for r in direct
        )
        == 43
    )
    assert (
        next(r for r in controls if r["target_id"] == "CHEMBL3879868")[
            "effective_source"
        ]
        == "keyword_rule"
    )


def test_family_rejects_partner_mismatched_gene_and_missing_go() -> None:
    policy = json.loads((FOLDER / "policy.json").read_bytes())
    examples = rows("observations.jsonl")
    for rule, mutate in (
        (
            "TRP",
            lambda row: row.update(pref_name=row["pref_name"] + " binding partner"),
        ),
        ("SLC", lambda row: row["features"].update(gene_symbol="SLC99A99")),
        ("Rho", lambda row: row["features"].update(go_terms=[])),
    ):
        row = deepcopy(
            next(
                r
                for r in examples
                if r["rule_id"] == rule and r["review"]["accession"] != "A0A1D5QMT1"
            )
        )
        mutate(row)
        assert _decision(row, policy)["status"] == "hold"
    for rid in ("CHEMBL4295918", "CHEMBL4879499"):
        control = next(r for r in rows("controls.jsonl") if r["target_id"] == rid)
        assert "Rho" not in control["matched_rules"]


def test_approval_uses_the_same_ec_as_the_runtime_adapter() -> None:
    policy = json.loads((FOLDER / "policy.json").read_bytes())
    row = next(r for r in rows("observations.jsonl") if r["rule_id"] == "Rho")
    assert row["source_ec_numbers"] == "unknown"
    assert row["target_ec_numbers"] is None
    expected = _decision(row, policy)["input_sha256"]
    assert (
        _decision(dict(row, source_ec_numbers=""), policy)["input_sha256"] == expected
    )
    assert (
        _decision(dict(row, source_ec_numbers=None), policy)["input_sha256"] == expected
    )
    with pytest.raises(ValueError, match="runtime field projection"):
        _decision(dict(row, target_ec_numbers="unknown"), policy)
    ec_row = dict(
        row, target_ec_numbers="3.6.5.2|3.6.1.1", source_ec_numbers="3.6.5.2;3.6.1.1"
    )
    assert _decision(ec_row, policy)["input_sha256"] != expected


def test_multiple_gene_synonyms_fail_closed() -> None:
    raw = {
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "primary_component_id": 42,
        "component_accessions": ["P12345"],
        "target_components": {
            "component_type": "PROTEIN",
            "relationship": "SINGLE PROTEIN",
            "component_id": 42,
            "accession": "P12345",
            "target_component_synonyms": [
                {"syn_type": "GENE_SYMBOL", "component_synonym": s}
                for s in ("SLC15A1", "SLC15A2")
            ],
        },
    }
    assert (
        project_primary_component(raw, taxon="9606").reason
        == "ambiguous_component_gene_symbol"
    )
