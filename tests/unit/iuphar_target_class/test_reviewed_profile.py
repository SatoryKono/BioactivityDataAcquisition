"""Research-only cohort wiring. Exercise RF-103 with genuine Gold rows."""

from __future__ import annotations

import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.addressed_profile import GOLD_FIELDS, fingerprint
from iuphar_target_class.reviewed_profile import (
    ReviewedDecision,
    ReviewedProfile,
    load_gpcr_profile,
    load_other_protein_profile,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_EVIDENCE = _ROOT / "reports/evidence"
_LABEL = "G protein-coupled receptors"
_DISPUTE = "CHEMBL4892"


def _receipt(issue: int) -> dict[str, Any]:
    receipt = json.loads((_EVIDENCE / str(issue) / "connection.json").read_bytes())
    assert isinstance(receipt, dict)
    for path, digest in receipt["inputs"].items():
        assert sha256((_ROOT / path).read_bytes()).hexdigest() == digest, path
    return receipt


@pytest.fixture(scope="module")
def gpcr() -> ReviewedProfile:
    return load_gpcr_profile(_ROOT)


def test_both_batches_bind_all_assessments(gpcr: ReviewedProfile) -> None:
    receipt = _receipt(14834)
    reviews = gpcr.reviews
    assert len(reviews) == len(receipt["decisions"]) == 86
    assert Counter(x.record["raw"] for x in reviews.values()) == {
        _LABEL: 44,
        "GPCR": 42,
    }
    assert {r.record["canonical"] for r in reviews.values()} == {_LABEL}
    assert {r.position for r in reviews.values()} == set(range(1, 87))
    assert {r.record["target_id"] for r in reviews.values()} == set(
        receipt["decisions"]
    )
    assert reviews[_DISPUTE].record["review"] == "REVIEW_DISAGREEMENT"
    assert reviews[_DISPUTE].record["raw"] == "GPCR"
    assert reviews[_DISPUTE].record["accession"] == "P18130"
    for key, review in reviews.items():
        case = receipt["decisions"][key]
        assert case["review_sha256"] == fingerprint(review.record)
        assert case["position"] == review.position and case["source"] == review.source
        assert case["reason"] == review.record["reason"]
        assert case["prior"] == "[]" and case["admission"] == "DENIED"


def _evidence(result: ReviewedDecision) -> dict[str, object]:
    observed = result.readback
    prior = observed.target_subclass_evidence
    assert prior is not None
    return {
        "source": result.assessment.source,
        "position": result.assessment.position,
        "review_sha256": fingerprint(result.assessment.record),
        "decision": observed.decision_id,
        "binding": observed.bound_sha256,
        "reason": observed.reason,
        "admission": observed.l2d_admission,
        "prior": observed.effective_subclasses,
        "evidence_sha256": sha256(prior.encode()).hexdigest(),
    }


def test_gpcr_originals_and_external_controls(gpcr: ReviewedProfile) -> None:
    receipt = _receipt(14834)
    for key, row in receipt["examples"].items():
        assert _evidence(gpcr.project(key, row)) == receipt["decisions"][key]
    row = receipt["examples"][_DISPUTE]
    for target in ("CHEMBL4401", "CHEMBL3071"):
        with pytest.raises(KeyError):
            gpcr.project(target, row)
    with pytest.raises(ValueError, match="duplicate"):
        gpcr.replay([row, row])
    with pytest.raises(ValueError, match="incomplete"):
        gpcr.replay([row])
    with pytest.raises(ValueError, match="foreign"):
        gpcr.replay([{**row, "target_id": "CHEMBL4401"}])


@pytest.mark.parametrize(
    "change",
    [
        {"taxonomy_id": 9606},
        {"primary_component_id": None},
        {"component_descriptions": "other"},
        {"chembl.target.primary_component_id": 0},
        {"target_subclass_evidence": "{}"},
        {"effective_class": "Enzyme"},
        {"component_accessions": '["P35348"]'},
        {"iuphar_target_id": 22},
        {"l2d_admission": "APPROVED"},
        {"target_class_profile_sha256": "0" * 64},
        {"effective_subclasses": '["GPCR"]'},
        {"effective_subclasses": json.dumps([_LABEL])},
        {"effective_subclasses": '["Hydrolase"]'},
        {"effective_subclasses": '["Nuclear receptor"]'},
    ],
)
def test_denied_receptor_cannot_acquire_a_label(
    gpcr: ReviewedProfile, change: dict[str, object]
) -> None:
    row = _receipt(14834)["examples"][_DISPUTE]
    with pytest.raises(ValueError, match="unverified"):
        gpcr.project(_DISPUTE, {**row, **change})


def test_gpcr_wrong_address_or_missing_component(gpcr: ReviewedProfile) -> None:
    row = _receipt(14834)["examples"][_DISPUTE]
    with pytest.raises(ValueError, match="unverified"):
        gpcr.project("CHEMBL227", row)
    for field in ("target_subgroup", "primary_component_id", "effective_class"):
        with pytest.raises(ValueError, match="unverified"):
            gpcr.project(_DISPUTE, {k: v for k, v in row.items() if k != field})


def test_corrupt_scientific_review_stops_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_bytes = Path.read_bytes
    source = _EVIDENCE / "14833/review.csv"

    def altered(path: Path) -> bytes:
        data = read_bytes(path)
        return (
            data.replace(b"REVIEW_DISAGREEMENT", b"SUPPORTED")
            if path == source
            else data
        )

    monkeypatch.setattr(Path, "read_bytes", altered)
    with pytest.raises(ValueError, match="review checksum mismatch"):
        load_gpcr_profile(_ROOT)


@pytest.fixture(scope="module")
def original_gold() -> dict[str, dict[str, object]]:
    source = os.environ.get("RF103_SOURCES")
    if not source:
        pytest.skip("physical archive required for full cohort replay")
    from deltalake import DeltaTable

    pin = json.loads((_EVIDENCE / "14830/manifest.json").read_bytes())["inputs"]["gold"]
    root = (
        Path(source)
        / "reports/local/gold13-0025-a58d6f14/a2/full/data/output/gold/chembl/target"
    )
    table = DeltaTable(str(root), version=pin["version"])
    (part,) = table.file_uris()
    assert table.metadata().id == pin["delta_id"]
    assert sha256(Path(part).read_bytes()).hexdigest() == pin["file_sha256"]
    records = table.to_pyarrow_table(columns=list(GOLD_FIELDS)).to_pylist()
    indexed = {item["target_id"]: item for item in records}
    assert len(indexed) == len(records) == pin["rows"]
    return indexed


def _check_physical(
    profile: ReviewedProfile, issue: int, gold: dict[str, dict[str, object]]
) -> None:
    rows = [gold[key] for key in sorted(profile.reviews)]
    before = fingerprint({k: gold[k] for k in profile.reviews})
    receipt = _receipt(issue)
    outcomes = profile.replay(rows)
    assert outcomes == profile.replay(reversed(rows))
    for row, result in zip(rows, outcomes, strict=True):
        key = str(row["target_id"])
        assert _evidence(result) == receipt["decisions"][key]
        assert result.readback.effective_subclasses == row["effective_subclasses"]
        assert (
            result.readback.target_subclass_evidence == row["target_subclass_evidence"]
        )
        for field in (
            "primary_component_id",
            "component_descriptions",
            "target_subclass_evidence",
            "chembl.target.taxonomy_id",
        ):
            with pytest.raises(ValueError, match="unverified"):
                profile.project(key, {**row, field: "invalid"})
    assert fingerprint({k: gold[k] for k in profile.reviews}) == before


@pytest.fixture(scope="module")
def other_proteins() -> ReviewedProfile:
    return load_other_protein_profile(_ROOT)


def test_other_protein_binding(other_proteins: ReviewedProfile) -> None:
    receipt = _receipt(14825)
    decisions = receipt["decisions"]
    reviews = other_proteins.reviews
    assert reviews.keys() == decisions.keys()
    assert len(reviews) == 496
    assert len({v.record["approved_label"] for v in reviews.values()}) == 36
    assert Counter(v.source for v in reviews.values()) == {
        f"{14901 + n}/packet{n}-review.csv": 124 for n in range(1, 5)
    }
    assert Counter(v.record["reason"] for v in reviews.values()) == {
        "source_unavailable": 474,
        "direct_provider_family_type": 21,
        "parent_class_unconfirmed": 1,
    }
    assert Counter(v["reason"] for v in decisions.values()) == {
        "RF115_NOT_FROZEN": 402,
        "RF102_PARENT_HOLD": 84,
        "RF102_FLAGS": 10,
    }
    for target, assessment in reviews.items():
        row = assessment.record
        entry = other_proteins.addressed.entries[target]
        result = decisions[target]
        assert row["target_id"] == target
        assert row["verdict"] == "HOLD" and row["production_admitted"] == "0"
        assert result["admission"] == "DENIED"
        assert result["decision"] == entry.decision_id
        assert result["binding"] == entry.bound_sha256
        assert result["reason"] == entry.reason
        assert result["position"] == assessment.position == int(row["seq"])
        assert result["source"] == assessment.source
        assert result["review_sha256"] == fingerprint(row)
        assert result["evidence_sha256"] == row["gold_evidence_sha256"]
        official = row["reason"] == "direct_provider_family_type"
        assert result["prior"] == ('["Other protein targets"]' if official else "[]")


def test_other_protein_controls(other_proteins: ReviewedProfile) -> None:
    receipt = _receipt(14825)
    for key, row in receipt["examples"].items():
        result = other_proteins.project(key, row)
        assert _evidence(result) == receipt["decisions"][key]
        injected = json.dumps([result.assessment.record["approved_label"]])
        for field, value in (
            ("effective_subclasses", injected),
            ("iuphar_subclasses", injected),
            ("target_subclass_evidence", "{}"),
            ("component_descriptions", "changed form"),
            ("taxonomy_id", -1),
            ("primary_component_id", -1),
            ("component_accessions", "[]"),
        ):
            with pytest.raises(ValueError, match="unverified"):
                other_proteins.project(key, {**row, field: value})
    control = receipt["examples"]["CHEMBL3610"]
    assert (
        other_proteins.reviews["CHEMBL3610"].record["reason"]
        == "parent_class_unconfirmed"
    )
    for key in ("CHEMBL2108", "CHEMBL2120", "CHEMBL2139", "CHEMBL2157", "CHEMBL2165"):
        with pytest.raises(KeyError):
            other_proteins.project(key, control)
    with pytest.raises(ValueError, match="duplicate"):
        other_proteins.replay([control, control])
    with pytest.raises(ValueError, match="incomplete"):
        other_proteins.replay([control])


@pytest.mark.parametrize("packet", range(1, 5))
@pytest.mark.parametrize("manifest", [False, True])
def test_other_protein_replacement(
    monkeypatch: pytest.MonkeyPatch, packet: int, manifest: bool
) -> None:
    name = "manifest.json" if manifest else f"packet{packet}-review.csv"
    source = _EVIDENCE / str(14901 + packet) / name
    read = Path.read_bytes

    def altered(path: Path) -> bytes:
        data = read(path)
        return data + b" " if path == source else data

    monkeypatch.setattr(Path, "read_bytes", altered)
    with pytest.raises(ValueError, match="review checksum mismatch"):
        load_other_protein_profile(_ROOT)


def test_other_protein_physical_replay(
    other_proteins: ReviewedProfile, original_gold: dict[str, dict[str, object]]
) -> None:
    _check_physical(other_proteins, 14825, original_gold)
    for key, review in other_proteins.reviews.items():
        row = original_gold[key]
        assert row["effective_subclasses"] == row["iuphar_subclasses"]
        replacement = json.dumps([review.record["approved_label"]])
        changed = (
            "[]" if row["iuphar_subclasses"] != "[]" else '["Other protein targets"]'
        )
        for field, value in (
            ("effective_subclasses", replacement),
            ("iuphar_subclasses", changed),
        ):
            with pytest.raises(ValueError, match="unverified"):
                other_proteins.project(key, {**row, field: value})


def test_all_gpcr_physical_rows(
    gpcr: ReviewedProfile, original_gold: dict[str, dict[str, object]]
) -> None:
    _check_physical(gpcr, 14834, original_gold)
    for key in gpcr.reviews:
        for label in ("GPCR", _LABEL, "Hydrolase", "Nuclear receptor"):
            with pytest.raises(ValueError, match="unverified"):
                gpcr.project(
                    key,
                    {**original_gold[key], "effective_subclasses": json.dumps([label])},
                )
