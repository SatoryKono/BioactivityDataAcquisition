"""Verify the RF-103 research readback. No RF-115 answers are required."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
)
from bioetl.infrastructure.adapters.iuphar.reviewed_subclass_registry import L2C
from iuphar_target_class.addressed_profile import (
    GOLD_FIELDS,
    fingerprint,
    load_addressed_profile,
)
from tests.unit.infrastructure.adapters.iuphar import test_v37_l2a, test_v37_l2b
from tests.unit.iuphar_target_class import test_rf103_eligibility as eligibility

pytestmark = pytest.mark.unit
bundle = eligibility.bundle
historical = eligibility.historical
_ROOT = Path(__file__).resolve().parents[3]
_OUT = _ROOT / "reports/evidence/14813"


@pytest.fixture(scope="module")
def profile():
    return load_addressed_profile(_ROOT)


def test_readback_scope(profile):
    with (_OUT / "readback.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    summary = json.loads((_OUT.parent / "14812/summary.json").read_bytes())
    assert len(rows) == len(profile.entries) == 979
    assert Counter(r["reason"] for r in rows) == summary["counts"]["primary_reasons"]
    assert {key for key, v in profile.entries.items() if v.historical} == L2C
    assert all(r["l2d_admission"] == "DENIED" and r["writes"] == "0" for r in rows)
    assert all(
        (r["drift"] == "1") == (r["prior"] != r["observed_replay"]) for r in rows
    )
    assert Counter(r["observed_replay"] for r in rows if r["drift"] == "1") == {
        '["SLC"]': 20,
        '["V-type ATPases"]': 1,
        '["Voltage-gated ion channels"]': 4,
    }
    with pytest.raises(TypeError):
        profile.entries["forged"] = None


def test_gold_controls_and_mutations(profile):
    controls = json.loads((_OUT / "controls.json").read_bytes())
    assert {r["target_id"] for r in controls} == {"CHEMBL2490", "CHEMBL6067237"}
    for row in controls:
        key = row["target_id"]
        original = profile.project(key, row)
        assert original.identity == "MATCHED"
        assert original.l2d_admission == "DENIED"
        assert original.effective_subclasses == row["effective_subclasses"]
        assert original.target_subclass_evidence == row["target_subclass_evidence"]
        assert original.projection_changed == (key == "CHEMBL6067237")
        assert (
            profile.project(
                key, dict(row, **{"chembl.target.taxonomy_id": row["taxonomy_id"]})
            )
            == original
        )
        for field in GOLD_FIELDS:
            missing = row.copy()
            del missing[field]
            assert profile.project(key, missing).identity == "INSUFFICIENT_EVIDENCE"
            for name in (field, "chembl.target." + field):
                rejected = profile.project(key, {**row, name: "forged"})
                assert rejected.identity == "MISMATCHED"
                assert (
                    rejected.effective_subclasses
                    is rejected.target_subclass_evidence
                    is None
                )
        for name in (
            "uniprot.protein.accession",
            "chembl.target_component.accession",
            "admitted",
            "decision_id",
        ):
            assert (
                profile.project(key, {**row, name: "forged"}).identity == "MISMATCHED"
            )
        assert profile.project(key, row) == original
    with pytest.raises(ValueError, match="incomplete"):
        profile.replay(controls)
    with pytest.raises(ValueError, match="duplicate"):
        profile.replay(controls + controls)


@pytest.mark.parametrize("target", sorted(L2C))
def test_historical_controls(profile, historical, target):
    source = (
        test_v37_l2a._input()
        if target == "CHEMBL4105913"
        else test_v37_l2b._input(target)[0]
    )

    def replay():
        return dict(
            historical.classify_record(
                source.copy(),
                input_row_id=target,
                run_id="rf103",
                run_started_at="2026-12-20T00:00:00Z",
            ).projection
        )

    original = {**source, **replay()}
    accepted = replay()
    assert (
        profile.historical_subclasses(target, original, accepted=accepted)
        == original["effective_subclasses"]
    )
    assert profile.project(target, original).effective_subclasses is None
    for field, value in {**eligibility._IDENTITY, **eligibility._EXTRA}.items():
        changed = original.copy()
        if field.endswith("_absent"):
            del changed[field.removesuffix("_absent")]
        else:
            changed[field] = value
        with pytest.raises(ValueError, match="unverified"):
            profile.historical_subclasses(target, changed, accepted=accepted)
    with pytest.raises(ValueError, match="unverified"):
        profile.historical_subclasses(target, original, accepted={})
    forged = {**accepted, "target_subclass_evidence": "{}"}
    with pytest.raises(ValueError, match="unverified"):
        profile.historical_subclasses(target, {**source, **forged}, accepted=forged)


@pytest.mark.parametrize(
    "name",
    [
        "summary.json",
        "eligibility.csv",
        "manifest.json",
        "readback.csv",
        "historical.json",
    ],
)
def test_corrupted_input(monkeypatch, name):
    read = Path.read_bytes

    def changed(path):
        data = read(path)
        return data + b" " if path.name == name else data

    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(ValueError, match="checksum"):
        load_addressed_profile(_ROOT)


def test_full_prior_when_available(profile):
    if not (source := os.environ.get("RF103_SOURCES")):
        pytest.skip("requires the physical Delta v13 input")
    from deltalake import DeltaTable

    meta = json.loads((_OUT.parent / "14812/summary.json").read_bytes())["delta"]
    table = DeltaTable(
        str(
            Path(source)
            / "reports/local/gold13-0025-a58d6f14/a2/full/data/output/gold/chembl/target"
        ),
        version=13,
    )
    assert table.metadata().id == meta["id"]
    assert [
        sha256(Path(p).read_bytes()).hexdigest() for p in table.file_uris()
    ] == meta["active_files_sha256"]
    raw = table.to_pyarrow_table(columns=list(GOLD_FIELDS)).to_pylist()
    rows = [r for r in raw if r["target_id"] in profile.entries]
    assert len(raw) == 9142 and len(rows) == 979
    result = profile.replay(rows)
    assert result == profile.replay(reversed(rows))
    assert all(r.identity == "MATCHED" and r.l2d_admission == "DENIED" for r in result)
    with (_OUT / "readback.csv").open(encoding="utf-8", newline="") as stream:
        records = list(csv.DictReader(stream))
    for row, r, item in zip(
        sorted(rows, key=lambda x: x["target_id"]), result, records, strict=True
    ):
        assert item["target_id"] == row["target_id"]
        assert (
            r.decision_id == item["decision_id"]
            and r.bound_sha256 == item["bound_decision_sha256"]
        )
        assert r.effective_subclasses == item["prior"] == row["effective_subclasses"]
        assert r.target_subclass_evidence == row["target_subclass_evidence"]
        assert r.projection_changed == (item["drift"] == "1")
        assert item["prior_sha256"] == fingerprint(row)
        replay = project_effective_subclass(row)
        assert (
            replay.get("effective_subclasses", item["prior"]) == item["observed_replay"]
        )
        assert item["replay_sha256"] == fingerprint(replay)
        for name in (
            "chembl.target.taxonomy_id",
            "primary_component_id",
            "component_accessions",
            "component_descriptions",
            "effective_subclasses",
            "target_class_profile_sha256",
            "target_subclass_evidence",
            "ec_evidence",
            "decision_status",
        ):
            assert (
                profile.project(row["target_id"], {**row, name: "forged"}).identity
                == "MISMATCHED"
            )
