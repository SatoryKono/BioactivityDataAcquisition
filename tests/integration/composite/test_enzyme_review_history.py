"""RF-106 historical passport (#14817). Check preserved evidence, not L2D grants.

Profile 005, Target 3.7.0 Silver v24 / Gold v13, Composite Gold 1.7.0.
Use RF215_SILVER and RF215_GOLD for the source tables, RF106_ARCHIVES for reports. Only the caller's
pytest temporary directory receives the isolated ChEMBL-only projection.
The per-target input and output index is reports/evidence/14816/connection.json.
All 366 retained unresolved subclasses with DENIED admission and no new assignments.
The full replay reads 10,714 Silver rows and 9,113 of 9,142 Gold projections.
The 29 strict writer rejections and 3 replay failures in #14832 are disjoint
from this cohort. These checks qualify only historical preservation.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from iuphar_target_class.csv_io import read_csv_records
from hashlib import sha256

import pytest
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from iuphar_target_class.addressed_profile import GOLD_FIELDS
from iuphar_target_class.reviewed_profile import load_enzyme_profile
from tests.integration.composite import test_component_role_history as history

pytestmark = [pytest.mark.integration, pytest.mark.no_api]

_REPORTS = history.ROOT / "reports/evidence"
_DECISIONS = _REPORTS / "14816/connection.json"
_SOURCE_SHA = "0bc0b86247590590e0afcc226eb9998763ef498f9547cb0191d0a063756d19e4"  # pragma: allowlist secret
_IDS_SHA = "0ad854d3e7d5d258ff9ee1ecc597c5796aee81426d58670744501dddee87dd52"  # pragma: allowlist secret
_SCOPE = set(GOLD_FIELDS) | set(target_classification_fields_for_version("3.7.0"))
_GOLD = resolve_composite_target_gold_schema("1.7.0").to_schema()
_VISIBLE = _SCOPE.intersection(_GOLD.columns)
_PRIOR = '["Unresolved enzyme subclass"]'


def _ids_digest(ids):
    return sha256("".join(k + "\n" for k in sorted(ids)).encode()).hexdigest()


def _verified():
    assert history._sha(_DECISIONS) == _SOURCE_SHA
    receipt = json.loads(_DECISIONS.read_bytes())
    assert receipt["profile"] == "RF-103/1"
    for name, digest in receipt["inputs"].items():
        assert history._sha(history.ROOT / name) == digest
    expected = receipt["decisions"]
    profile = load_enzyme_profile(history.ROOT)
    assert expected.keys() == profile.reviews.keys()
    assert len(expected) == 366 and _ids_digest(expected) == _IDS_SHA
    assert "CHEMBL4105913" not in expected
    return profile, receipt


def _same_decision(target, composite):
    if any(target[field] != composite[field] for field in _VISIBLE):
        raise ValueError("changed Composite projection")
    if not valid_projected_effective_subclasses(composite):
        raise ValueError("invalid Composite evidence")


def test_historical_enzyme_passport():
    profile, receipt = _verified()
    decisions = receipt["decisions"]
    full = json.loads(history.OUTPUT.read_bytes())
    assert full["inputs"]["gold"]["file_sha256"] == receipt["gold"]
    assert len(_SCOPE) == 45 and len(_VISIBLE) == 28
    rejected = {k for group in full["gold_rejections"].values() for k in group}
    assert len(rejected) == 29 and not rejected.intersection(decisions)
    assert not set(full["candidate_replay_rejections"]).intersection(decisions)
    assert Counter(v["reason"] for v in decisions.values()) == {
        "RF102_FLAGS": 304,
        "RF102_PARENT_HOLD": 35,
        "RF115_NOT_FROZEN": 27,
    }
    for target, record in decisions.items():
        evidence = profile.reviews[target]
        assert record["prior"] == evidence.previous_labels == _PRIOR
        assert record["evidence_sha256"] == evidence.record["gold_evidence_sha256"]
        assert record["admission"] == "DENIED"
    for target, example in receipt["examples"].items():
        assert profile.project(target, example).readback.effective_subclasses == _PRIOR
        proposal = profile.reviews[target].record["approved_label"]
        with pytest.raises(ValueError, match="unverified"):
            profile.project(
                target, {**example, "effective_subclasses": json.dumps([proposal])}
            )


def _compare_source(targets, silver, profile):
    originals = []
    for key in sorted(profile.reviews):
        target, source = targets[key], silver[key]
        assert all(target[k] == source[k] for k in _SCOPE - {"_is_current"})
        originals.append({k: target[k] for k in GOLD_FIELDS})
    evidence = profile.replay(originals)
    assert evidence == profile.replay(reversed(originals))
    return evidence


def _check_copy(target, observed, review):
    _same_decision(target, observed)
    assert (
        observed["effective_subclasses"]
        == review.readback.effective_subclasses
        == _PRIOR
    )
    assert (
        observed["target_subclass_evidence"] == review.readback.target_subclass_evidence
    )
    assert review.readback.l2d_admission == "DENIED"
    new = json.dumps([review.assessment.record["approved_label"]])
    for field, bad in (
        ("effective_subclasses", new),
        ("target_subclass_evidence", "{}"),
        ("ec_evidence", "{}"),
        ("target_class_profile_sha256", None),
        ("taxonomy_id", -1),
        ("target_id", "CHEMBL4105913"),
    ):
        with pytest.raises(ValueError, match="changed Composite"):
            _same_decision(target, {**observed, field: bad})
    assert not valid_projected_effective_subclasses(
        {**observed, "effective_subclasses": new}
    )


@pytest.mark.asyncio
async def test_physical_enzyme_history(tmp_path):
    if not os.getenv("RF106_ARCHIVES"):
        pytest.skip("requires historical Target Silver v24 and Gold v13")
    profile, _ = _verified()
    full = json.loads(history.OUTPUT.read_bytes())
    silver = history._snapshot("silver")
    gold = history._snapshot("gold")
    columns = _SCOPE | set(history.SUBJECT)
    standalone = history._index(
        silver.to_pyarrow_table(columns=sorted(columns - {"_is_current"})).to_pylist()
    )
    assert len(standalone) == 10714
    joined = await history._silver(tmp_path, standalone.values())
    assert joined.keys() == standalone.keys()
    for key in profile.reviews:
        assert all(
            joined[key]["chembl.target." + field] == standalone[key][field]
            for field in columns - {"_is_current"}
        )
    del joined
    fields = (
        columns
        | {"target_ec_numbers"}
        | {f.name for f in gold.schema().fields if f.name in _GOLD.columns}
    )
    targets = history._index(gold.to_pyarrow_table(columns=sorted(fields)).to_pylist())
    assert len(targets) == 9142
    evidence = _compare_source(targets, standalone, profile)
    del standalone
    projected = history._project(targets.values(), _GOLD)
    actual, denied = await history._gold(tmp_path, projected, _GOLD)
    assert denied == full["gold_rejections"]
    assert len(actual) == 9113 and _ids_digest(actual) == full["read_ids_sha256"]
    assert len(actual.keys() & profile.reviews.keys()) == 366
    for key, review in zip(sorted(profile.reviews), evidence, strict=True):
        assert review.assessment.record["target_id"] == key
        _check_copy(targets[key], actual[key], review)
    _historical_inputs(profile, targets, actual)


def _comparison(entry, row):
    given = set(entry["ec_candidate"].split(";"))
    existing = set((row["target_ec_numbers"] or "unknown").split("|")) - {"unknown"}
    if not existing:
        return "empty"
    if given == existing:
        return "same"
    if given < existing:
        return "subset"
    return "overlap" if given & existing else "disjoint"


def _historical_inputs(profile, targets, actual):
    base = Path(os.environ["RF106_ARCHIVES"])
    revision = (
        base
        / "audit-runs/l2-14615-14636-20261218T1051Z/iuphar-classification-extension/revision-02"
    )
    source = (
        base
        / "audit-runs/l2-14538/outputs/rf005c-e5216daa/approval-20261218-ec/rf005c-user-ec-343.csv"
    )
    # The three public digests identify the submitted candidate file and control specifications.
    assert (
        history._sha(source)
        == "5557d21b1862e291b2dc5d82cc8979003a64a2a64a30cac17d4af0d7cc65519f"
    )
    outside = revision / "outside-controls-v2.csv"
    synthetic = revision / "synthetic-spec-v2.csv"
    assert (
        history._sha(outside)
        == "727b12648ad5e4a013ec0ff2832f4d78d57cd8749f74b781cc31950c6e344e9d"
    )
    assert (
        history._sha(synthetic)
        == "6f4c4808c73cf9c63056b1d7f592f14beabc093f4cc232a46987ed380f259427"
    )
    ec = history._index(read_csv_records(source.read_bytes())[1])
    assert len(ec) == 343
    assert ec.keys() == {
        target for target, a in profile.reviews.items() if a.record["batch"] == "EC_343"
    }
    for target, entry in ec.items():
        review = profile.reviews[target].record
        assert entry["accession"] == review["accession"]
        assert entry["taxonomy_id"] == review["taxon"]
    assert Counter(_comparison(row, targets[k]) for k, row in ec.items()) == {
        "same": 83,
        "subset": 118,
        "overlap": 11,
        "disjoint": 17,
        "empty": 114,
    }
    groups = Counter()
    for entry in ec.values():
        proposal = entry["ec_candidate"]
        mixed = len({code.partition(".")[0] for code in proposal.split(";")}) > 1
        groups[("-" in proposal, mixed)] += 1
    assert groups == {
        (False, False): 238,
        (False, True): 32,
        (True, False): 56,
        (True, True): 17,
    }
    _outside(profile, targets, actual, read_csv_records(outside.read_bytes())[1])
    _partial(profile, targets, read_csv_records(synthetic.read_bytes())[1])


def _outside(profile, targets, actual, controls):
    group = [c for c in controls if c["anchor_parent"] == "Enzyme"]
    assert len({c["target_id"] for c in group}) == len(group) == 18
    for case in group:
        key = case["target_id"]
        assert key not in profile.reviews
        assert actual[key]["effective_subclasses"] == case["existing_subclasses"]
        _same_decision(targets[key], actual[key])
        control = {f: targets[key][f] for f in GOLD_FIELDS}
        with pytest.raises(ValueError, match="unverified"):
            profile.project(case["anchor_id"], control)


def _partial(profile, targets, cases):
    # Historical tamper test only. No unreviewed activity is granted.
    probes = [x for x in cases if x["mutation"] == "partial_ec_only"]
    assert len({x["scenario_id"] for x in probes}) == len(probes) == 9
    for probe in probes:
        key = probe["anchor_id"]
        source = {f: targets[key][f] for f in GOLD_FIELDS}
        source.update(
            ec_evidence=json.dumps({"component_codes": ["2.3.1.-"]}),
            target_working_subclass=None,
            target_subclass_evidence="{}",
            effective_subclasses=json.dumps([probe["family"]]),
        )
        with pytest.raises(ValueError, match="unverified"):
            profile.project(key, source)
