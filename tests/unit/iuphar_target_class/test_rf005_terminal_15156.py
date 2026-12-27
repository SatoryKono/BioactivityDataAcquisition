"""RF-005 admitted rules, Variant B step 8 and separate fallback metrics."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_ACCOUNTING_STEP,
    CASCADE_TERMINAL_STEP,
    STEP8_UNCHARACTERIZED,
)
from bioetl.domain.normalization.target_cascade_validation import valid_step8_variant_b
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from bioetl.infrastructure.audit.gold_v13_audit import tier
from bioetl.infrastructure.audit.rf005_metrics import (
    DENOMINATORS,
    four_denominator_metrics,
    slice_metrics,
)
from iuphar_target_class.cascade_catalog import Catalog, Hit
from iuphar_target_class.cascade_fallback import Protein, Resolver
from iuphar_target_class.rf005_admitted_rules import (
    rf005_domain,
    rf005_family,
    rf005_function,
    rf005_name,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile
from tests.unit.iuphar_target_class.test_candidate_cascade_runtime import (
    _input,
    _regulatory_relation,
)

pytestmark = pytest.mark.unit
_ROOT = Path("configs/reference/iuphar/candidate-v4")
_EVIDENCE = Path("reports/evidence/15156")
_RF112 = (
    "CHEMBL1641353",
    "CHEMBL1667666",
    "CHEMBL2364674",
    "CHEMBL2364679",
    "CHEMBL4295929",
    "CHEMBL4739666",
    "CHEMBL4888438",
    "CHEMBL5280",
    "CHEMBL5635",
    "CHEMBL6066827",
)


@pytest.fixture(scope="module")
def resolver() -> Resolver:
    policy = CandidatePolicy((_ROOT / "admission-v1.json").read_bytes())
    catalog = Catalog.load((_ROOT / "cascade-v1.jsonl").read_bytes(), policy)
    return Resolver(catalog, policy)


@pytest.fixture(scope="module")
def candidate():
    return load_candidate_cascade(
        Path("configs/reference/iuphar"), load_review_profile()
    )


def _row(target_id: str, parent: str | None, **extra: object) -> dict[str, object]:
    row: dict[str, object] = {
        "target_id": target_id,
        "primary_component_id": 1,
        "taxonomy_id": 9606,
        "target_type": "SINGLE PROTEIN",
        "component_accessions": ["P33302"],
        "effective_class": parent,
        "target_subclass_status": "unassigned",
        "target_working_subclass": None,
    }
    row.update(extra)
    return row


def test_accounting_step_follows_frozen_mode() -> None:
    assert CASCADE_TERMINAL_STEP == 7
    assert CASCADE_ACCOUNTING_STEP == 8


def test_admitted_rules_require_matching_parent() -> None:
    assert rf005_name("Transporter", ("Pleiotropic ABC efflux transporter",)) == Hit(
        "ABC", 1, "name|abc efflux"
    )
    assert rf005_name("Transporter", ("V-type ATP synthase subunit",)) is None
    assert rf005_function("Transporter", ("GO:0008559",)) == Hit(
        "ABC", 3, "GO:0008559|rf005"
    )
    assert rf005_function("Enzyme", ("GO:0008559",)) is None
    assert rf005_family("Transporter", ("ABC transporter superfamily",)) == Hit(
        "ABC", 4, "family|abc transporter"
    )
    assert rf005_domain("Transporter", ("PF01061",)) == Hit("ABC", 6, "PF01061")
    assert rf005_domain("Transporter", ("PF00006",)) == Hit(
        "F-type ATPases", 6, "PF00006"
    )
    assert rf005_function("Transporter", ("GO:0046933",)) == Hit(
        "F-type ATPases", 3, "GO:0046933|rf005"
    )


def test_abc_evidence_beats_transporter_mode(resolver: Resolver) -> None:
    named = _row(
        "CHEMBL1697658",
        "Transporter",
        pref_name="Pleiotropic ABC efflux transporter of multiple drugs",
    )
    assert resolver.resolve(named, composite=False) == Hit("ABC", 1, "name|abc efflux")
    go_row = _row(
        "CHEMBL1697658",
        "Transporter",
        target_xref_go_function="GO:0008559",
    )
    assert resolver.resolve(go_row, composite=False) == Hit(
        "ABC", 3, "GO:0008559|rf005"
    )
    protein = Protein(
        "P33302",
        (),
        (),
        (),
        frozenset(),
        frozenset({"PF00005"}),
    )
    composite = _row("CHEMBL1697658", "Transporter")
    assert resolver.resolve(composite, composite=True, protein=protein) == Hit(
        "ABC", 6, "PF00005"
    )


def test_unknown_parent_gets_variant_b(candidate) -> None:
    row = {**_input(candidate), "target_id": "CHEMBL1795093", "effective_class": None}
    before = dict(row)
    projected = candidate.project(row, composite=False)
    evidence = json.loads(projected["target_subclass_evidence"])
    after = {**row, **projected}
    assert row == before
    assert projected["effective_class"] == "Other Protein Target"
    assert projected["target_working_subclass"] == STEP8_UNCHARACTERIZED
    assert projected["target_subclass_status"] == "fallback"
    assert json.loads(projected["effective_subclasses"]) == [STEP8_UNCHARACTERIZED]
    assert evidence["candidate_step8"] == {
        "reason": "UNKNOWN_PARENT",
        "decision": "variant_b_fallback",
        "step": 8,
    }
    assert row["decision_status"] == "unresolved"
    assert row["iuphar_class"] is None
    assert valid_step8_variant_b(after, evidence)
    assert valid_effective_subclasses(after, projection_version="1.2.0")
    assert tier({"effective_subclasses": projected["effective_subclasses"]}) == (
        "unresolved"
    )
    composite = candidate.project(row, composite=True)
    composite_evidence = json.loads(composite["target_subclass_evidence"])
    assert composite["effective_class"] == "Other Protein Target"
    assert composite_evidence["candidate_step8"]["decision"] == "variant_b_fallback"


def test_protein_class_requires_complete_identity_and_no_official_conflict(
    candidate,
) -> None:
    row = {
        **_input(candidate),
        "candidate_protein_classifications": _regulatory_relation(),
        "decision_status": "requires_review",
    }
    supported = candidate.project(row, composite=True)
    assert supported["effective_class"] == "Enzyme"
    assert supported["target_working_subclass"] == "Regulatory enzyme subunit"
    assert "decision_status" not in supported and "iuphar_class" not in supported

    for change, reason in (
        ({"taxonomy_id": None}, "INCOMPLETE_IDENTITY_KEY"),
        ({"component_accessions": ["Q8AWE3", "Q12345"]}, "INCOMPLETE_IDENTITY_KEY"),
        ({"iuphar_class": "Receptor"}, "PARENT_REVIEW_REQUIRED"),
    ):
        projection = candidate.project({**row, **change}, composite=True)
        assert set(projection) == {"target_subclass_evidence"}
        evidence = json.loads(projection["target_subclass_evidence"])
        assert evidence["candidate_step8"] == {
            "reason": reason,
            "decision": "preserve_nullable",
        }


def test_incomplete_identity_controls_are_explicit(candidate) -> None:
    for key, taxon in (("CHEMBL5500294", 1717), ("CHEMBL5500295", 1513)):
        row = {
            **_input(candidate),
            "target_id": key,
            "primary_component_id": None,
            "component_accessions": [],
            "taxonomy_id": taxon,
        }
        projected = candidate.project(row, composite=True)
        evidence = json.loads(projected["target_subclass_evidence"])
        assert evidence["candidate_step8"]["reason"] == "INCOMPLETE_IDENTITY_KEY"
        assert evidence["candidate_step8"]["decision"] == "preserve_nullable"


@pytest.mark.parametrize("key", _RF112)
def test_rf112_hold_is_not_replaced_by_step8(candidate, key: str) -> None:
    review = candidate.reviews[key]
    row = {
        **_input(candidate),
        "target_id": key,
        "effective_class": review.request.previous_class,
    }
    projected = candidate.project(row, composite=False)
    evidence = json.loads(projected["target_subclass_evidence"])
    assert evidence["owner_review_hold"]["reason"] == review.reason
    assert evidence["candidate_step8"]["decision"] == "preserve_nullable"
    assert "target_working_subclass" not in projected


def test_uncharacterized_is_not_specific() -> None:
    assert tier({"effective_subclasses": '["Uncharacterized proteins"]'}) == (
        "unresolved"
    )
    metrics = slice_metrics(
        [
            {
                "effective_class": "Other Protein Target",
                "target_working_subclass": "Uncharacterized proteins",
                "effective_subclasses": '["Uncharacterized proteins"]',
            }
        ]
    )
    assert metrics["tiers"]["specific"] == 0
    assert metrics["tiers"]["unresolved"] == 1
    assert DENOMINATORS == {
        "control_silver": 1000,
        "control_gold": 922,
        "full_silver": 10714,
        "full_gold": 9142,
    }
    with pytest.raises(ValueError, match="control_silver"):
        four_denominator_metrics(
            control_silver=[],
            control_gold=[],
            full_silver=[],
            full_gold=[],
        )


def test_named_gold_and_silver_ledgers_cover_pinned_cohorts() -> None:
    gold = list(
        csv.DictReader(
            (_EVIDENCE / "rf005-gold-43-disposition.csv").open(encoding="utf8")
        )
    )
    silver = list(
        csv.DictReader(
            (_EVIDENCE / "rf005-silver-1572-disposition.csv").open(encoding="utf8")
        )
    )
    remaining = {
        row["target_id"]
        for row in csv.DictReader(
            (_EVIDENCE / "gold-remaining-21.csv").open(encoding="utf8")
        )
    }
    assert len(gold) == 43
    assert {
        row["target_id"] for row in gold if row["cohort"] == "gold_remaining_21"
    } == (remaining)
    assert "CHEMBL6067278" in remaining
    assert len(silver) == 1572
    controls = {
        row["target_id"]: row
        for row in silver
        if row["target_id"] in {"CHEMBL5500294", "CHEMBL5500295", "CHEMBL3390824"}
    }
    assert set(controls) == {"CHEMBL5500294", "CHEMBL5500295", "CHEMBL3390824"}
    for row in controls.values():
        assert row["disposition"] == "INCOMPLETE_IDENTITY_KEY"
        assert row["nullable_reason"] == "INCOMPLETE_IDENTITY_KEY"
    remaining_rows = [row for row in gold if row["cohort"] == "gold_remaining_21"]
    assert {
        row["target_id"]
        for row in remaining_rows
        if row["disposition"] == "VARIANT_B_FALLBACK"
    } == remaining - {"CHEMBL2669"}
    assert all(row["disposition"] != "UNKNOWN_PARENT" for row in gold + silver)
