"""Scoped macaque TRPA1 class evidence and legacy-release replay."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from iuphar_target_class.gold_subject_qualification import _decision
from iuphar_target_class.gold_trpa1_qualification import (
    SUBJECT,
    TARGET,
    class_evidence,
    release_files,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def observed():
    root = SUBJECT / "13798"
    row = next(
        r
        for r in map(
            json.loads, (root / "observations.jsonl").read_bytes().splitlines()
        )
        if r["target_id"] == TARGET
    )
    approval, evidence = class_evidence(SUBJECT / "trpa1/source-records.zip")
    return row, json.loads((root / "policy.json").read_bytes()), approval, evidence


def test_release_qualifies_only_the_class(observed):
    row, policy, approval, evidence = observed
    assert _decision(row, policy)["reason"] == "experimental_sequence_not_bound"
    decision = _decision(row, policy, class_evidence=approval)
    assert (decision["status"], decision["proposed_class"]) == (
        "qualified",
        "Ion Channel",
    )
    assert evidence["identical_channel_region"] == [745, 996]
    assert evidence["sequence_identity_to_experimental_construct_confirmed"] is False
    for path, payload in release_files().items():
        assert path.read_bytes() == payload


@pytest.mark.parametrize(
    "change", ["taxon", "paralog", "partner", "ambiguous", "digest", "accession"]
)
def test_class_evidence_refuses_other_inputs(observed, change):
    original, policy, approval, _ = observed
    row = deepcopy(original)
    if change == "taxon":
        row["features"]["taxon"] = "9606"
    elif change == "paralog":
        row["features"]["gene_symbol"] = "TRPV1"
    elif change == "partner":
        row["pref_name"] += " binding partner"
    elif change == "ambiguous":
        row.update(features=None, projection_reason="ambiguous_component_gene_symbol")
    elif change == "digest":
        row["features"]["go_terms"] = []
    else:
        row["features"]["accession"] = "O75762"
    assert _decision(row, policy, class_evidence=approval)["status"] == "hold"


def test_class_review_rejects_changed_source_bytes(tmp_path: Path):
    path = tmp_path / "source-records.zip"
    path.write_bytes(b"incomplete")
    with pytest.raises(ValueError, match="Changed evidence"):
        class_evidence(path)
