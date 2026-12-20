"""Isolated HOLD inventory for the 536 Other Protein Target single-basis rows."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_subclass_reviews import OTHER_PROTEIN_REVIEWS
from iuphar_target_class.other_protein_grounds import (
    COHORT_SHA256,
    HISTORICAL_OTHER_PROTEIN_IDS,
    INPUT_SHA256,
    LEDGER_NAMES,
    PARENT,
    RULE_VERSION,
    SUMMARY_NAME,
    ControlRule,
    GroundsRow,
    build_repository_inventory,
    dumps_summary,
    ids_digest,
    isolated_grounds_decision,
    lf_digest,
    load_repository_inputs,
    project_control,
    render_csv,
    split_ledgers,
    summarize,
)

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"


def _inventory() -> list[GroundsRow]:
    return build_repository_inventory(_ROOT)


def test_input_hashes_and_pending_496_are_disjoint() -> None:
    inputs = load_repository_inputs(_ROOT)
    pending = inputs["pending_496"]
    assert isinstance(pending, set)
    assert len(pending) == 496
    rows = _inventory()
    assert pending.isdisjoint({row["target_id"] for row in rows})
    for name, digest in INPUT_SHA256.items():
        path = (
            _ROOT / "configs/reference/iuphar/v37-subclasses-offline/other-proteins.csv"
            if name == "other-proteins.csv"
            else _EVIDENCE / name
        )
        assert lf_digest(path.read_bytes()) == digest


def test_three_ledgers_balance_owners_and_zero_gain() -> None:
    rows = _inventory()
    ledgers = split_ledgers(rows)
    summary = summarize(rows)
    assert [
        len(ledgers[group])
        for group in (
            "FAMILY_ONLY",
            "FUNCTION_ONLY",
            "MEMBERSHIP_ONLY",
        )
    ] == [233, 195, 108]
    assert len(rows) == 536
    assert ids_digest(row["target_id"] for row in rows) == COHORT_SHA256
    assert summary["primary_449"] == 449
    assert summary["parent_or_conflict_87"] == 87
    assert summary["owners"] == {"14616": 86, "14681": 1, "14682": 449}
    assert summary["parent_verdicts_14616"] == {
        "HOLD": 69,
        "NOT_IN_685": 450,
        "SUPPORTED": 17,
    }
    assert summary["intersection_496"] == 0
    assert summary["appendix_a"] == "BLOCKED"
    assert summary["accepted_gain"] == summary["production_writes"] == 0
    assert all(row["subclass_outcome"] == "HOLD" for row in rows)
    assert all(row["accepted_gain"] == "0" for row in rows)
    assert all(not row["human_approval"] for row in rows)
    assert summary["missing_component_ids"] == ["CHEMBL5291576"]


def test_named_controls_keep_the_issue_holds() -> None:
    rows = {row["target_id"]: row for row in _inventory()}
    retinol = rows["CHEMBL1075053"]
    assert retinol["accession"] == "P02754"
    assert retinol["hold_reason"] == "RETINOL_BINDING_NOT_TRANSPORT"
    assert "retinol" in retinol["function_observed"]
    adapter = rows["CHEMBL1163110"]
    assert adapter["accession"] == "P35570"
    assert adapter["hold_reason"] == "IRS1_ADAPTER_NOT_PARTNER_CATALYSIS"
    membership = rows["CHEMBL1075094"]
    assert membership["accession"] == "Q16236"
    assert membership["membership_node"] == "1019"
    assert "972" in membership["membership_path"]
    assert membership["hold_reason"] == "NODE_1019_NOT_ANCESTOR_972"
    parent = rows["CHEMBL2388"]
    assert parent["extension685"] == "1"
    assert parent["parent_verdict_14616"] == "HOLD"
    assert parent["hold_reason"] == "PARENT_CLASS_UNCONFIRMED"
    conflict = rows["CHEMBL5291576"]
    assert conflict["owner"] == "14681"
    assert conflict["route"] == "PROFILE_CONFLICT"
    assert conflict["hold_reason"] == "PARENT_PROFILE_CONFLICT_WAIT_14681"


def test_membership_node_1019_is_not_the_ancestor_972() -> None:
    inputs = load_repository_inputs(_ROOT)
    vocabulary = inputs["vocabulary"]
    assert isinstance(vocabulary, list)
    nodes = {
        row["reference_node"]: row for row in vocabulary if row.get("reference_node")
    }
    assert nodes["1019"]["input_label"] == "Basic leucine zipper domain TFs"
    assert "972" not in nodes


@pytest.mark.parametrize(
    "target_id",
    ["CHEMBL1075053", "CHEMBL1163110", "CHEMBL1075094", "CHEMBL5291576"],
)
def test_identity_substitutions_refuse_assignment(target_id: str) -> None:
    row = next(item for item in _inventory() if item["target_id"] == target_id)
    matched = isolated_grounds_decision(
        row,
        accession=row["accession"],
        taxon=row["taxon"],
        form=row["form"],
        component_id=row["component_id"],
        source=RULE_VERSION,
        parent=PARENT,
    )
    assert matched == "HOLD"
    for field, value in (
        ("accession", "P00000"),
        ("taxon", "0"),
        ("form", "substituted form"),
        ("component_id", "0"),
        ("source", "other-source"),
        ("parent", "Enzyme"),
    ):
        kwargs = {
            "accession": row["accession"],
            "taxon": row["taxon"],
            "form": row["form"],
            "component_id": row["component_id"],
            "source": RULE_VERSION,
            "parent": PARENT,
        }
        kwargs[field] = value
        assert isolated_grounds_decision(row, **kwargs) == "REFUSED"


def test_unconfirmed_parent_refuses_assignment_for_chembl2388() -> None:
    row = next(item for item in _inventory() if item["target_id"] == "CHEMBL2388")
    assert (
        isolated_grounds_decision(
            row,
            accession=row["accession"],
            taxon=row["taxon"],
            form=row["form"],
            component_id=row["component_id"],
            source=RULE_VERSION,
            parent=PARENT,
        )
        == "REFUSED"
    )
    assert (
        isolated_grounds_decision(
            row,
            accession=row["accession"],
            taxon=row["taxon"],
            form=row["form"],
            component_id=row["component_id"],
            source=RULE_VERSION,
            parent=None,
        )
        == "REFUSED"
    )


def test_historical_reviewed_other_family_stays_outside_the_cohort() -> None:
    assert tuple(OTHER_PROTEIN_REVIEWS) == HISTORICAL_OTHER_PROTEIN_IDS
    cohort = {row["target_id"] for row in _inventory()}
    assert cohort.isdisjoint(OTHER_PROTEIN_REVIEWS)


def test_published_ledgers_match_the_isolated_rebuild() -> None:
    rows = _inventory()
    ledgers = split_ledgers(rows)
    for group, filename in LEDGER_NAMES.items():
        published = (_EVIDENCE / filename).read_bytes()
        assert published == render_csv(ledgers[group])
        with (_EVIDENCE / filename).open(encoding="utf-8", newline="") as stream:
            loaded = list(csv.DictReader(stream))
        assert [row["target_id"] for row in loaded] == [
            row["target_id"] for row in ledgers[group]
        ]
        assert all(row["subclass_outcome"] == "HOLD" for row in loaded)
    summary = json.loads((_EVIDENCE / SUMMARY_NAME).read_bytes())
    assert dumps_summary(summary) == dumps_summary(summarize(rows))
    assert summary["ids_sha256"] == COHORT_SHA256


@pytest.mark.parametrize(
    ("taxon", "official"), [("9913", ""), ("9606", "Other Protein Target")]
)
def test_synthetic_control_keeps_provider_and_cannot_increase_coverage(
    taxon: str, official: str
) -> None:
    rule = ControlRule(
        "fixture", "A1", taxon, "101", "form A", "ref-v1", "function-v1", "test label"
    )
    row = {
        "target_id": "fixture",
        "accession": "A1",
        "taxon": taxon,
        "component_id": "101",
        "form": "form A",
        "source_ref": "ref-v1",
        "function_ref": "function-v1",
        "function_applicable": "1",
        "parent": PARENT,
        "parent_confirmed": "1",
        "owner": "14682",
        "rule_version": RULE_VERSION,
        "iuphar_class": official,
        "iuphar_source": "fixture-source",
        "subclass_outcome": "HOLD",
    }
    prior = row.copy()
    result = project_control(row, rule)
    assert result is not None
    assert result["control_subclass"] == "test label"
    assert result["accepted_gain"] == "0"
    assert row == prior
    assert all(result[key] == value for key, value in prior.items())
    for key in (
        "source_ref",
        "function_ref",
        "accession",
        "component_id",
        "taxon",
        "form",
        "rule_version",
        "parent",
        "parent_confirmed",
        "owner",
        "target_id",
    ):
        assert project_control({**row, key: "substitution"}, rule) is None
    assert project_control({**row, "function_applicable": "0"}, rule) is None
    assert project_control({**row, "component_id": ""}, rule) is None


def test_real_inventory_never_supplies_synthetic_approval() -> None:
    for row in _inventory():
        rule = ControlRule(
            row["target_id"],
            row["accession"],
            row["taxon"],
            row["component_id"],
            row["form"],
            "fixture",
            "fixture",
            "test label",
        )
        assert project_control(dict(row), rule) is None
