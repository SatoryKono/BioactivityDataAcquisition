"""Offline RF-214 controls for scoped reaction evidence and EC history."""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest
from iuphar_target_class.ec_carryover_audit import HISTORY_VERSION, transition_table
from iuphar_target_class.enzyme_activity_audit import compare_publication_scope
from iuphar_target_class.protein_activity import (
    ActivityScope,
    Assay,
    ec_labels,
    evaluate_activity,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
COHORT = ROOT / "reports/evidence/14827"
HERE = ROOT / "reports/evidence/14854"
META = json.loads((HERE / "manifest.json").read_bytes())


def _read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _bytes(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def test_replay_preserves_original_inputs():
    # Public checksum of the offline receipt.
    digest = "a60f75be6e4265ed8adc46b6ad463d8872f1a52653e5aab33194e159eb554f0a"  # pragma: allowlist secret
    assert sha256(_bytes(HERE / "manifest.json")).hexdigest() == digest
    for path, expected in META["inputs"].items():
        assert sha256(_bytes(ROOT / path)).hexdigest() == expected
    assert sha256(_bytes(HERE / "activity.csv")).hexdigest() == META["rows_sha256"]
    recorded = _bytes(COHORT / "manifest.json")
    before = META["original_14827"]
    assert sha256(recorded).hexdigest() == before["manifest_sha256"]
    assert json.loads(recorded)["gold"] == META["gold"]
    assert (
        json.loads(recorded)["source_sha256_lf"][
            "src/iuphar_target_class/enzyme_activity_audit.py"
        ]
        == before["audit_sha256"]
    )
    assert not META["accepted_for_14661"] and not META["production_admitted"]


def test_replay_every_source_and_history_entry():
    members = {r["target_id"]: r for f in COHORT.glob("batch-*.csv") for r in _read(f)}
    sources = {
        r["target_id"]: r
        for r in _read(COHORT / "observations.csv")
        if r["provider"] == "chembl"
    }
    rows = _read(HERE / "activity.csv")
    scope = {k for k, r in sources.items() if r["availability"] == "present"}
    controls = {k for k, m in members.items() if m["scope"] == "chain_transfer_control"}
    assert len(members) == len(sources) == 977
    assert len(scope) == 137 and controls == {"CHEMBL3708161"}
    assert len(rows) == 138 and {r["target_id"] for r in rows} == scope | controls
    assert len(members.keys() - (scope | controls)) == 839
    kinds = Counter()
    transferred = set()
    totals = Counter()
    for r in rows:
        key = r["target_id"]
        m = members[key]
        for field in (
            "component_id",
            "accession",
            "taxon",
            "description_sha256",
            "gold_ec",
            "reason",
        ):
            assert r[field] == m[field]
        assert sha256(m["form"].encode()).hexdigest() == r["description_sha256"]
        assert sources[key]["reaction_scope"] == "unspecified"
        assert r["raw"] == sources[key]["raw"]
        assert r["decision"] == m["disposition"] == "HOLD" and r["status"] == "unknown"
        labels = ec_labels(r["raw"])
        assert not labels.invalid
        assert labels == ec_labels("|".join(reversed(r["raw"].split("|"))))
        for kind in ("complete", "partial", "transferred"):
            codes = getattr(labels, kind)
            assert r[kind] == "|".join(codes)
            totals[kind] += len(codes)
        transferred.update((key, code) for code in labels.transferred)
        kinds[r["gold_ec"]] += 1
    assert (
        totals == META["tokens"] == {"complete": 71, "partial": 19, "transferred": 64}
    )
    assert kinds == {
        "single_group": 74,
        "multiple_groups": 3,
        "conflicting_activity_name": 60,
        "unassigned": 1,
    }
    known = {(r["target_id"], r["original"]) for r in _read(COHORT / "history.csv")}
    assert len(known) == 61 and known <= transferred
    extra = transferred - known
    assert extra == {(key, "3.6.4.10") for key in META["additional_transfers"]}
    assert len(extra) == 3 and HISTORY_VERSION == META["history"]
    rules = {r["original"]: r for r in transition_table()}
    assert all(rules[c]["selected_successor"] is None for _, c in transferred)


# Entirely synthetic controls. No observations are admitted to a profile.
SCOPE = ActivityScope("CHEMBL1", "12", "P00001", "9606", "test chain")
POS = Assay(
    SCOPE, "1.14.14.19", "reaction-A", "assay-1", "test-v1", "subunit", "active"
)


def _evaluate(*assays, **kwargs):
    return evaluate_activity(
        SCOPE, ec=POS.ec, reaction=POS.reaction, assays=assays, **kwargs
    )


def test_status_is_reaction_specific_and_retains_provenance():
    second = replace(POS, ec="1.14.14.32", reaction="reaction-B", primary_id="assay-2")
    duplicate = replace(POS, source_version="derived-v2")
    first = [POS, second, duplicate, POS]
    assert _evaluate(*first) == _evaluate(*reversed(first))
    a = _evaluate(*first)
    assert a.status == "active" and a.primary_ids == ("assay-1",)
    assert set(a.observations) == {POS, duplicate}
    b = evaluate_activity(SCOPE, ec=second.ec, reaction=second.reaction, assays=first)
    assert b.status == "active" and b.primary_ids == ("assay-2",)
    assert ec_labels(f"{second.ec}|{POS.ec}|{POS.ec}").complete == (POS.ec, second.ec)
    negative = replace(POS, outcome="inactive", primary_id="assay-3")
    assert _evaluate(negative).status == "inactive"
    assert _evaluate(negative, *first).status == "conflict"
    assert _evaluate().status == "unknown"
    assert _evaluate(applicable=False).status == "not_applicable"


@pytest.mark.parametrize(
    "change",
    [
        {"measured_object": t}
        for t in (
            "complex",
            "domain",
            "family",
            "regulator",
            "pseudoenzyme",
            "unspecified",
        )
    ]
    + [
        {"primary_id": ""},
        {"source_version": ""},
        {"source_version": "unspecified"},
        {"primary_id": "unknown"},
        {"outcome": "predicted"},
        {"reaction": "reaction-B"},
    ],
)
def test_no_catalysis_by_association(change):
    assert _evaluate(replace(POS, **change)).status == "unknown"


@pytest.mark.parametrize(
    "value", ["", "unknown", "invalid", "3.6.4.10", "3.5.1.-", "1.1.1.1|1.1.1.2"]
)
def test_absence_ambiguity_and_retired_numbers_are_not_inactivity(value):
    evidence = evaluate_activity(
        SCOPE, ec=value, reaction=POS.reaction, assays=[replace(POS, ec=value)]
    )
    assert evidence.status == "unknown" and not evidence.primary_ids


@pytest.mark.parametrize(
    "key", ["accession", "target_id", "taxon", "component_id", "component_form"]
)
def test_publication_requires_complete_identity_and_explicit_subunit(key):
    identity = asdict(SCOPE)
    source = {
        "provider": "chembl",
        "primary_component_id": SCOPE.component_id,
        "taxonomy_id": SCOPE.taxon,
        "accession": SCOPE.accession,
        "target_id": SCOPE.target_id,
        "reaction_scope": "subunit",
        "component_bound": True,
    }

    def proves(row, reference):
        return compare_publication_scope(row, identity, reference)[
            "proves_subunit_catalysis"
        ]

    assert proves(source, identity)
    missing_form = identity | {"component_form": "unknown"}
    assert not compare_publication_scope(source, missing_form, missing_form)[
        "proves_subunit_catalysis"
    ]
    assert not proves(source, {})
    assert not proves(source, {k: v for k, v in identity.items() if k != key})
    assert not proves(source, identity | {key: "different"})
    assert not proves(source | {"reaction_scope": "complex"}, identity)
    assert not proves(
        {k: v for k, v in source.items() if k != "reaction_scope"}, identity
    )
    other = replace(SCOPE, **{key: "different"})
    assert _evaluate(replace(POS, scope=other)).status == "unknown"
    with pytest.raises(ValueError, match="scope"):
        replace(SCOPE, **{key: ""})
