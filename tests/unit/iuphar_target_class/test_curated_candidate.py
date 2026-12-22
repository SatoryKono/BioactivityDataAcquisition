"""Target 4.0 applies only the nine bound RF-002 rules and reviewed memberships."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from collections import Counter

import pytest

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_curated_membership import curated_projection
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.adapter import (
    IupharTargetClassificationAdapter,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit
_FIXTURE = Path("tests/fixtures/iuphar/target-classification-rf002/curated-v4.json")
_EXPECT = {
    "CHEMBL227": ("Receptor", "G protein-coupled receptors"),
    "CHEMBL263": ("Receptor", "G protein-coupled receptors"),
    "CHEMBL2111": ("Enzyme", "Translocase"),
    "CHEMBL2112": ("Enzyme", "Translocase"),
    "CHEMBL3039": ("Enzyme", "Translocase"),
    "CHEMBL2365": ("Ion Channel", "Other ion channels"),
    "CHEMBL4745": ("Ion Channel", "Other ion channels"),
    "CHEMBL4977": ("Other Protein Target", "Transcription factors"),
    "CHEMBL2065": ("Enzyme", "Hydrolase"),
}


@pytest.fixture(scope="module")
def samples():
    inputs = json.loads(_FIXTURE.read_bytes())["records"]

    def run(version):
        adapter = IupharTargetClassificationAdapter(
            load_review_profile(), table_contract=version
        )
        result = adapter.classify_batch(
            tuple(TargetClassificationInput(k, v) for k, v in inputs.items()),
            run_id="rf002",
            run_started_at="2026-12-22T00:00:00+00:00",
        )
        return {v.input_row_id: dict(v.projection) for v in result.results}

    return inputs, run("3.7.0"), run("4.0.0")


@pytest.mark.parametrize("key", list(_EXPECT))
def test_exact_components_preserve_iuphar_and_scientific_status(samples, key):
    inputs, legacy, candidate = samples
    row = candidate[key]
    before = legacy[key]
    parent, label = _EXPECT[key]
    assert before["target_working_subclass"] is None
    assert all(
        row[k] == v
        for k, v in before.items()
        if k.startswith("iuphar_") or k in ("decision_status", "ec_evidence")
    )
    assert row["effective_class"] == parent
    assert json.loads(row["effective_subclasses"]) == [label]
    assert (
        row["target_working_subclass"] == label
        and row["target_subclass_status"] == "local"
    )
    assert row["target_subgroup"] is None
    facts = json.loads(row["target_subclass_evidence"])
    assert facts["admission"] == "candidate" and facts["provider_target_id"] is None
    if label == "Translocase":
        assert "EC:1.6.5.3->7.1.1.2" in facts["references"]
    if parent == "Receptor":
        assert "GtoPdb:34:excluded" in facts["references"]
    record = {**inputs[key], **row}
    assert valid_effective_subclasses(record, projection_version="1.2.0")
    assert valid_effective_subclasses(record, projection_version="1.2.0", accepted=row)
    compact_fields = set(composite_classification_fields_for_version("2.0.0"))
    compact_fields.update(("target_id", "entity_id", "taxonomy_id"))
    compact = {k: v for k, v in record.items() if k in compact_fields}
    assert valid_projected_effective_subclasses(compact, projection_version="1.2.0")
    assert not valid_projected_effective_subclasses(
        {**compact, "target_id": "CHEMBL1"}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(record)
    assert not curated_projection(record)


def test_existing_reviews_enabled_only_in_candidate(samples):
    inputs, legacy, candidate = samples
    for key, label in (
        ("CHEMBL3041", "G protein-coupled receptors"),
        ("CHEMBL4271", "SLC"),
    ):
        assert legacy[key]["target_working_subclass"] is None
        assert candidate[key]["target_working_subclass"] == label
        assert valid_effective_subclasses(
            {**inputs[key], **candidate[key]}, projection_version="1.2.0"
        )
    assert candidate["CHEMBL3255"]["target_working_subclass"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("effective_class", "Receptor"),
        ("target_working_subclass", "Lyase"),
        ("target_subclass_status", "official"),
        ("target_subgroup", "GPCR"),
        ("taxonomy_id", 1),
        ("primary_component_id", 1),
        ("target_components", "{}"),
        ("target_class_profile_sha256", "x"),
        ("target_id", "CHEMBL1"),
        ("component_accessions", '["Q12345"]'),
        ("iuphar_target_id", "34"),
        ("decision_status", "resolved"),
        ("ec_evidence", "{}"),
        ("effective_subclasses", '["Lyase"]'),
        ("effective_subclass_projection_version", "1.1.0"),
    ],
)
def test_tampering_cannot_replay_review(samples, field, value):
    inputs, _, candidate = samples
    key = "CHEMBL2065"
    row = {**inputs[key], **candidate[key]}
    assert not valid_effective_subclasses(
        {**row, field: value}, projection_version="1.2.0"
    )


def test_a_similar_name_cannot_supply_identity_or_override_ec(samples):
    inputs, legacy, candidate = samples
    key = "CHEMBL2111"
    row = {**inputs[key], **legacy[key]}
    for name in (
        "effective_subclass_projection_version",
        "target_subclass_family_catalog_sha256",
    ):
        row[name] = candidate[key][name]
    assert curated_projection(row)["effective_class"] == "Enzyme"
    for patch in [
        {"target_components": "invalid"},
        {"target_components": None},
        {"target_components": '{"accession":"P03886"}'},
        {"effective_subclasses": '["Multifunctional"]'},
        {"effective_class": "Other Protein Target"},
        {"ec_assignment_status": "multiple_groups"},
        {"target_id": "CHEMBL2112"},
        {"target_working_subclass": "Multifunctional"},
        {"target_type": "PROTEIN FAMILY"},
        {"ec_evidence": "[]"},
    ]:
        assert curated_projection({**row, **patch}) == {}


def test_candidate_cohort_preserves_priority_and_exceptions():
    with Path("reports/evidence/15154/cohort-140.csv").open(
        encoding="utf8", newline=""
    ) as src:
        records = list(csv.DictReader(src))
    cohort = {r["target_id"]: r for r in records}
    assert len(records) == len(cohort) == 140
    with Path("reports/evidence/14782/decisions-979.csv").open(
        encoding="utf8", newline=""
    ) as src:
        owners = {r["target_id"] for r in csv.DictReader(src)}
    assert cohort.keys() & owners == {
        k for k, r in cohort.items() if r["route"] == "owner_15158"
    }
    assert len(cohort.keys() & owners) == 71
    assert all(
        not r["standard_class"]
        and not r["standard_working"]
        and not r["baseline_working"]
        for r in records
    )
    assert Counter(r["baseline_class"] for r in records) == {
        "Other Protein Target": 138,
        "Enzyme": 1,
        "": 1,
    }
    assert cohort["CHEMBL5291557"]["baseline_class"] == "Enzyme"
    assert cohort["CHEMBL2010625"]["baseline_class"] == ""
    assert cohort["CHEMBL4977"]["candidate_working"] == "Transcription factors"
    assert cohort["CHEMBL3255"]["owner_label"] == "Basic leucine zipper domain TFs"


def test_physical_workflow_evidence_has_all_rf002_memberships() -> None:
    root = Path("reports/evidence/15154")
    raw = (root / "physical-workflow-1-rf002.json").read_bytes().replace(b"\r\n", b"\n")
    receipt = json.loads((root / "physical-workflow-1-provenance.json").read_bytes())
    assert hashlib.sha256(raw).hexdigest() == receipt["physical_report_sha256"]
    assert receipt["scope"] == "PHYSICAL_STANDALONE_WORKFLOW_ONLY"
    assert receipt["workflow_exit_code"] == 0
    assert receipt["independent_science_or_production_admission"] == "PENDING"
    assert receipt["physical_tables"]["silver"]["rows"] == 10714
    assert receipt["physical_tables"]["gold"]["rows"] == 9142
    assert all(
        table["keys_match_15101"] and table["keys_match_legacy"]
        for table in receipt["physical_tables"].values()
    )
    report = json.loads(raw)
    assert report["status"] == "PASS" and report["failures"] == []
    assert len(report["entries"]) == 23
    for layer in ("silver", "gold"):
        entries = {
            row["target_id"]: row for row in report["entries"] if row["layer"] == layer
        }
        expected = set(_EXPECT) - ({"CHEMBL2065"} if layer == "gold" else set())
        assert set(entries) == expected | {"CHEMBL3041", "CHEMBL4271", "CHEMBL3255"}
        for key in expected:
            row = entries[key]
            assert (row["candidate_class"], row["candidate_working"]) == _EXPECT[key]
            assert (
                row["source"] == "BioETL RF-002 component review"
                and row["capture_before_cascade"]
            )
        assert entries["CHEMBL3255"]["candidate_working"] is None
        assert entries["CHEMBL3255"]["owner_review_hold"]
        assert all(
            row["passed"] and not row["official_or_decision_changes"]
            for row in entries.values()
        )
