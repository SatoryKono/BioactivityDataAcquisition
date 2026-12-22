"""The V4 name is a projection of evidence, never evidence itself."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import (
    CandidatePolicy,
    SubclassProposal,
    select_working_subclass,
)
from bioetl.domain.normalization.target_candidate_policy import valid_nuclear_membership
from iuphar_target_class.effective_policy import candidate_local_projection
from iuphar_target_class.reviewed_classes import ReviewedClass

pytestmark = pytest.mark.unit
ROOT = Path("configs/reference/iuphar")
V4 = ROOT / "candidate-v4"
LEGACY = "Receptor.Nuclear receptor"
LOCAL = "Receptor.Nuclear hormone receptor"
LABEL = "Nuclear hormone receptor"
WORKING = "Nuclear hormone receptors"


def test_reviewed_input_copy_is_lossless_and_only_renames_local_assertions():
    raw = (ROOT / "2026.3.1/reviewed-inputs.json").read_bytes().replace(b"\r\n", b"\n")
    doc = json.loads((V4 / "nuclear-local-v1.json").read_bytes())
    assert doc["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert doc["authority"] == "local-assertions-only"
    expected = []
    for entry in json.loads(raw)["local_classes"]:
        local = entry.pop("effective_class")
        if local == LEGACY:
            original = ReviewedClass(
                entry["target_chembl_id"],
                entry["taxon"],
                entry["primary_uniprot"],
                local,
                entry["origin"],
                entry["review_reference"],
            )
            assert original.effective_class == LEGACY
            expected.append({**entry, "local_class": LOCAL})
            assert original.candidate_record() == expected[-1]
    assert len(expected) == 87 and expected == doc["local_classes"]
    assert candidate_local_projection(LEGACY) == {"local_class": LOCAL}
    for untouched in (None, "Receptor", "Other Protein Target", LOCAL):
        assert candidate_local_projection(untouched) == {}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("effective_class", "Other Protein Target"),
        ("iuphar_class", None),
        ("target_working_subclass", LABEL),
        ("target_working_subclass", None),
        ("target_subclass_status", "local"),
        ("iuphar_match_status", "ambiguous"),
        ("local_class", LEGACY),
    ],
)
def test_singular_and_plural_require_matched_receptor(field, value):
    official = {
        "effective_class": "Receptor",
        "iuphar_class": "Receptor",
        "iuphar_match_status": "matched",
        "target_subclass_status": "official",
        "target_working_subclass": WORKING,
    }
    assert valid_nuclear_membership(official, [LABEL])
    assert not valid_nuclear_membership({**official, field: value}, [LABEL])
    for labels in (
        [],
        ["Nuclear receptor"],
        [WORKING],
        [LABEL, "Other protein targets"],
    ):
        assert not valid_nuclear_membership(official, labels)


def test_do_not_recreate_rejected_nuclear_votes():
    policy = CandidatePolicy((V4 / "admission-v1.json").read_bytes())
    for parent in ("Receptor", "Other Protein Target"):
        for label in ("Nuclear receptor", LABEL, WORKING):
            with pytest.raises(ValueError, match="nuclear|Nuclear"):
                select_working_subclass(
                    policy,
                    parent,
                    [SubclassProposal("cascade", label, "weak", "APPLY", 3)],
                    composite=True,
                )
    assert select_working_subclass(
        policy,
        "Receptor",
        [SubclassProposal("official", WORKING, "direct", "APPLY")],
        composite=True,
    ) == (WORKING, "official")


def _read(name):
    with (Path("reports/evidence") / name).open(encoding="utf-8", newline="") as stream:
        return {r["target_id"]: r for r in csv.DictReader(stream)}


def test_every_unconfirmed_assignment_is_accounted_for():
    audit = _read("15157/nuclear-review.csv")
    votes = _read("15051/assignments.csv")
    regression = _read("15101/regression.csv")
    assert audit.keys() == {
        k for k, v in votes.items() if v["subclass"] == "Nuclear receptor"
    }
    assert len(audit) == 42
    assert Counter(r["previous_class"] for r in audit.values()) == {
        "Receptor": 34,
        "Other Protein Target": 8,
    }
    assert Counter(r["reason"] for r in audit.values()) == {
        "official_other": 6,
        "no_direct_membership": 34,
        "unconfirmed_local_class": 2,
    }
    assert [k for k, r in audit.items() if r["owner_label"]] == ["CHEMBL3616359"]
    for key, record in audit.items():
        assert record["baseline_write"] == "HOLD"
        assert (
            record["evidence_sha256"]
            == hashlib.sha256(
                json.dumps(votes[key], sort_keys=True).encode()
            ).hexdigest()
        )
        assert regression[key]["subclass_after"] == "Nuclear receptor"
        assert record["accession"] and record["taxon"] and record["component_id"]
        if record["reason"] == "official_other":
            assert record["candidate_class"] == "Other Protein Target"
            assert (
                json.loads(record["candidate_subclasses"])
                == [record["working"]]
                == ["Other protein targets"]
            )
        else:
            assert not record["working"] and record["candidate_subclasses"] == "[]"
