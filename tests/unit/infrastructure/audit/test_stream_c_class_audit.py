"""TC-RF-221 Stream C audit: reproduced balances and decision controls.

The tests read only tracked evidence and the committed Stream C registries.
They never require a local Delta snapshot, so CI proves the published
balances without a machine-local table.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_classification_correction import (
    CorrectionRequest,
    evaluate_correction,
    official_fields_unchanged,
)
from bioetl.domain.normalization.target_subclass_candidate import matches_candidate
from bioetl.infrastructure.audit import stream_c_class_audit as audit

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT / "reports/evidence/target-gold-v13"
REGISTRY = EVIDENCE / "rf006a-class-conflict-registry.json"
REGISTRY_CSV = EVIDENCE / "rf006a-class-conflict-registry.csv"

_L3A_ROLES = frozenset(
    {"owner", "scientific_reviewer", "independent_reviewer", "write_admission"}
)
_FIELDS = target_classification_fields_for_version("3.7.0")


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _rows(name: str) -> list[dict[str, str]]:
    with (EVIDENCE / name).open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _registry() -> dict[str, Any]:
    return dict(json.loads(REGISTRY.read_text(encoding="utf-8")))


def test_parent_switch_cohort_reproduces_the_four_groups() -> None:
    cohort = audit.parent_switch_cohort(_rows("rf005a-operational.csv"))
    assert cohort["total"] == 31
    assert cohort["groups"] == {
        "Receptor -> Ion Channel": 15,
        "Enzyme -> Other Protein Target": 8,
        "Receptor -> Other Protein Target": 5,
        "Ion Channel -> Other Protein Target": 3,
    }
    assert len(set(cohort["ids"])) == 31


def test_conflict_registry_reproduces_247_as_98_plus_149() -> None:
    payload = _registry()
    conflicts = payload["conflicts"]
    assert conflicts["total"] == 247
    assert conflicts["filled"] == 149
    assert conflicts["residual"] == 98
    assert conflicts["filled_ids_sha256"] == audit.EXPECTED_SHA_149
    assert conflicts["filled_parents"] == {
        "Receptor": 142,
        "Transporter": 5,
        "Ion Channel": 2,
    }


def test_filled_conflicts_do_not_overlap_parent_switches() -> None:
    payload = _registry()
    assert payload["parent_switch_intersection"] == []
    assert payload["parent_switches"]["total"] == 31


def test_registry_csv_keeps_the_filled_and_residual_membership() -> None:
    rows = _rows("rf006a-class-conflict-registry.csv")
    filled = {row["target_id"] for row in rows if row["group"] == "FILLED_CONFLICT"}
    residual = {row["target_id"] for row in rows if row["group"] == "RESIDUAL_CONFLICT"}
    assert len(filled) == 149
    assert len(residual) == 98
    assert not filled & residual
    assert audit.sorted_ids_sha256(filled) == audit.EXPECTED_SHA_149
    flagged = {
        row["target_id"]
        for row in _rows("rf005c-remaining.csv")
        if row["gold_conflict"] == "1"
    }
    assert residual == flagged


def test_other_protein_cohort_reproduces_three_disjoint_groups() -> None:
    cohort = audit.other_protein_subclass_cohort(_rows("rf005c-remaining.csv"))
    assert cohort["total"] == 536
    assert {name: len(ids) for name, ids in cohort["groups"].items()} == {
        "FAMILY_ONLY": 233,
        "FUNCTION_ONLY": 195,
        "MEMBERSHIP_ONLY": 108,
    }
    assert len(cohort["extension_685"]) == 86
    assert cohort["ids_sha256"] == audit.EXPECTED_SHA_536
    assert cohort["owner_parent_conflict"] == []
    assert cohort["proposed_only"] == []


def test_orthology_cohort_reproduces_donors_pairs_and_recipients() -> None:
    cohort = audit.orthology_cohort(
        _rows("rf003b-pairs.csv"), _rows("rf005c-remaining.csv")
    )
    assert cohort["pairs"] == 380
    assert cohort["donors"] == 251
    assert cohort["recipients"] == 150
    assert cohort["donor_sources"] == {"iuphar_normalized": 250, "ec_rule": 1}
    assert cohort["donor_subclass"] == {"official": 241, "local": 9}
    assert cohort["recipient_outcomes"] == {
        "HOLD": 133,
        "PROPOSAL_PENDING": 15,
        "HYPOTHESIS_REJECTED": 2,
    }
    assert cohort["transfer_allowed"] == 0


def test_orthology_rejects_duplicate_pairs_and_donor_drift() -> None:
    pairs = _rows("rf003b-pairs.csv")
    gaps = _rows("rf005c-remaining.csv")
    with pytest.raises(ValueError, match="duplicate"):
        audit.orthology_cohort([*pairs, pairs[0]], gaps)
    altered = [{**row, "donor_l1_source": "unknown"} for row in pairs]
    with pytest.raises(ValueError, match="donor source drift"):
        audit.orthology_cohort(altered, gaps)


def test_every_pair_keeps_the_original_refusal() -> None:
    rows = _rows("rf003b-pairs.csv")
    assert len(rows) == 380
    assert {row["transfer"] for row in rows} == {"NO"}
    ec_rule = [row for row in rows if row["donor_l1_source"] == "ec_rule"]
    assert {row["matched_id"] for row in ec_rule} == {"CHEMBL5303564"}
    assert {row["target_id"] for row in ec_rule} == {
        "CHEMBL3988612",
        "CHEMBL5303550",
        "CHEMBL5647",
    }
    assert {row["matched_status"] for row in ec_rule} == {"requires_review"}


def test_coverage_boundary_is_exact() -> None:
    labels = {f"CHEMBL{index}": ["Hydrolase"] for index in range(8228)}
    report = audit.concrete_coverage(labels, allowed={"Hydrolase"})
    assert report["concrete"] == 8228
    assert report["non_concrete"] == audit.DENOMINATOR - 8228
    assert report["met"] is True
    below = audit.concrete_coverage(
        {f"CHEMBL{index}": ["Hydrolase"] for index in range(8227)},
        allowed={"Hydrolase"},
    )
    assert below["met"] is False
    assert below["shortfall"] == 1
    assert below["max_non_concrete"] == 914


def _candidate_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "target_id": "CHEMBL999001",
        "target_type": "chembl:CHEMBL999001",
        "primary_component_id": 4242,
        "taxonomy_id": 9606,
        "component_accessions": json.dumps(["P12345"]),
        "target_components": json.dumps({"component_description": "Isoform 1"}),
        "iuphar_target_id": "9",
        "iuphar_class": "Ion Channel",
        "iuphar_match_status": "matched",
        "iuphar_annotation_status": "canonical",
        "local_class": None,
        "effective_class": "Ion Channel",
        "effective_source": "iuphar_normalized",
        "decision_status": "assigned",
        "target_class_profile_sha256": "profile-sha",
        "iuphar_type_raw": "Ion channel",
        "iuphar_source_completeness": "complete",
        "iuphar_family_ids": json.dumps(["1168"]),
        "iuphar_subclasses": json.dumps(["VGIC"]),
        "iuphar_family_paths": json.dumps([]),
        "local_status": None,
        "local_subclasses": json.dumps([]),
        "local_rule_ids": json.dumps([]),
        "effective_subclasses": json.dumps(["VGIC"]),
        "conflict_codes": json.dumps([]),
        "classification_evidence_refs": json.dumps([]),
        "iuphar_family_name": "Voltage-gated ion channels",
        "iuphar_family_id": "1168",
        "iuphar_type_name": "Ion channel",
        "iuphar_type_index": "173",
        "target_working_subclass": None,
        "target_subgroup": None,
        "target_subclass_status": "official",
        "ec_top_level_categories": None,
        "ec_assignment_status": None,
        "ec_evidence": None,
        "effective_subclass_projection_version": "3.7.0",
    }
    evidence = {
        "profile_sha256": "profile-sha",
        "provider_target_id": "9",
        "snapshot_id": "snapshot-1",
        "component_id": 4242,
        "accession": "P12345",
        "taxon": 9606,
        "target_id": "CHEMBL999001",
        "entity": "chembl:CHEMBL999001",
        "reason": "direct_provider_type",
        "rule_version": "target-subclass-1.0.0",
        "source": "GtoPdb",
        "scope": "target",
        "admission": "candidate",
    }
    row.update(overrides)
    row["target_subclass_evidence"] = json.dumps(evidence)
    return row


def _accepted(row: dict[str, object]) -> dict[str, str | None]:
    return {name: _text(row.get(name)) for name in _FIELDS}


def test_candidate_binding_rejects_component_and_taxon_substitution() -> None:
    control = _candidate_row()
    assert matches_candidate(control, _accepted(control))
    for override in (
        {"component_accessions": json.dumps(["P99999"])},
        {"primary_component_id": 9999},
        {"taxonomy_id": 10090},
        {"target_class_profile_sha256": "other-profile"},
    ):
        changed = _candidate_row(**override)
        assert not matches_candidate(changed, _accepted(changed))


def _request(**overrides: object) -> CorrectionRequest:
    base: dict[str, object] = {
        "decision_id": "dec-001",
        "profile": "L3A",
        "operation": "CORRECT_PARENT",
        "target_id": "CHEMBL1000",
        "component_id": "42",
        "taxon": "9606",
        "accession": "P12345",
        "entity": "SINGLE PROTEIN",
        "snapshot_version": "gold-v13",
        "previous_class": "Other Protein Target",
        "previous_subclasses": frozenset({"Other protein targets"}),
        "proposed_class": "Enzyme",
        "proposed_subclasses": frozenset({"Hydrolase"}),
        "supersedes": None,
        "rules_version": "tc-rf-203-correction-1.0.0",
        "evidence_hash": "a" * 64,
        "independent_conclusion": "independent-ok",
        "approvals": _L3A_ROLES,
        "iuphar_class": "Other Protein Target",
        "category": None,
        "review_status": None,
        "known_decision_ids": frozenset(),
        "supersession_edges": None,
        "mutate_official_fields": False,
        "form": "Isoform 1",
        "previous_form": "Isoform 1",
    }
    base.update(overrides)
    return CorrectionRequest(**base)  # type: ignore[arg-type]


def test_correction_refuses_form_substitution_and_missing_form() -> None:
    substituted = evaluate_correction(_request(form="Isoform 2"))
    assert not substituted.allowed
    assert substituted.reason == "FORM_SUBSTITUTION_REFUSED"
    for override in ({"form": None}, {"previous_form": None}, {"form": "  "}):
        verdict = evaluate_correction(_request(**override))
        assert not verdict.allowed
        assert verdict.reason == "INCOMPLETE_IDENTITY_KEY"


def test_correction_refuses_stale_state_and_repeated_operation() -> None:
    stale = evaluate_correction(
        _request(known_decision_ids=frozenset({"dec-001"}), supersedes=None)
    )
    assert stale.reason == "STALE_REPLAY_WITHOUT_SUPERSESSION"
    superseded = evaluate_correction(
        _request(
            decision_id="dec-002",
            supersedes="dec-001",
            known_decision_ids=frozenset({"dec-001"}),
            supersession_edges={"dec-001": None},
        )
    )
    assert superseded.allowed


def test_correction_never_mutates_official_fields() -> None:
    before = {
        "iuphar_class": "Other Protein Target",
        "iuphar_subclasses": '["Other protein targets"]',
        "iuphar_target_id": "1",
        "iuphar_match_status": "matched",
    }
    after = dict(before)
    after["iuphar_class"] = "Enzyme"
    assert not official_fields_unchanged(before, after)
    verdict = evaluate_correction(_request(mutate_official_fields=True))
    assert verdict.reason == "REFUSE_OFFICIAL_MUTATION"


def test_l2d_cannot_correct_an_assigned_parent() -> None:
    verdict = evaluate_correction(
        _request(
            profile="L2D",
            operation="CORRECT_PARENT",
            approvals=frozenset({"write_admission"}),
        )
    )
    assert not verdict.allowed
    assert verdict.reason == "REFUSE_L2D_NON_FILL"
