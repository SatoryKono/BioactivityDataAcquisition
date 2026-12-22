"""Exercise the V40 runtime adapter's exact source-bound candidate layers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_cascade_contract import CASCADE_EVIDENCE_FIELD
from bioetl.domain.normalization.target_cascade_validation import (
    valid_cascade_projection,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.candidate_cascade import (
    load_candidate_cascade,
)
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def candidate():
    return load_candidate_cascade(
        Path("configs/reference/iuphar"), load_review_profile()
    )


def _input(candidate):
    profile = candidate.resolver.policy.profile_sha256
    prior = {
        "source": None,
        "release": "2026.3.1",
        "provider_target_id": None,
        "entity": "SINGLE PROTEIN",
        "scope": "target",
        "target_id": "CHEMBL99999",
        "component_id": "1005",
        "taxon": "9031",
        "accession": "Q8AWE3",
        "snapshot_id": "fixture",
        "profile_sha256": profile,
        "rule_version": "fixture",
        "reason": "source_unavailable",
    }
    return {
        "target_id": "CHEMBL99999",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9031,
        "primary_component_id": 1005,
        "component_accessions": ["Q8AWE3"],
        "target_class_profile_sha256": profile,
        "effective_class": None,
        "target_working_subclass": None,
        "target_subclass_status": "unassigned",
        "target_subgroup": None,
        "effective_subclasses": "[]",
        "decision_status": "unresolved",
        "iuphar_class": None,
        "iuphar_target_id": None,
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD: EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        "target_subclass_evidence": json.dumps(prior),
    }


def _regulatory_relation():
    return {
        "release": "ChEMBL_37",
        "target_id": "CHEMBL99999",
        "source_hash": "a" * 64,
        "classifications": [
            {
                "classification_status": "resolved",
                "component_id": 1005,
                "leaf_id": 154,
                "l1_id": 1,
                "l1_name": "Enzyme",
                "l2_id": 1030,
                "l2_name": "Phosphatase",
                "l3_id": 1103,
                "l3_name": "Protein Phosphatase",
                "l4_id": 154,
                "l4_name": "Protein phosphatase regulatory subunit",
            }
        ],
    }


def test_chEMBL_class_refines_scope_without_catalytic_overclaim(candidate):
    original = _input(candidate)
    row = {**original, "candidate_protein_classifications": _regulatory_relation()}
    after = {**row, **candidate.project(row, composite=True)}
    assert after["effective_class"] == "Enzyme"
    assert after["target_working_subclass"] == "Regulatory enzyme subunit"
    assert after["decision_status"] == original["decision_status"]
    assert after["iuphar_class"] == original["iuphar_class"]
    evidence = json.loads(after["target_subclass_evidence"])
    detail = evidence[CASCADE_EVIDENCE_FIELD]
    assert detail["protein_class_id"] == 154 and detail["protein_class_level"] == 4
    assert valid_cascade_projection(after, evidence)
    detail["protein_class_id"] = 1030
    assert not valid_cascade_projection(after, evidence)
    assert candidate.project(row, composite=False).keys() == {
        "target_subclass_evidence"
    }


@pytest.mark.parametrize(
    "field,value", [("l4_name", "wrong"), ("component_id", 1006), ("leaf_id", 1030)]
)
def test_reject_foreign_class_relation(candidate, field, value):
    row = _input(candidate)
    evidence = _regulatory_relation()
    evidence["classifications"][0][field] = value
    row["candidate_protein_classifications"] = evidence
    result = candidate.project(row, composite=True)
    assert "target_working_subclass" not in result
    assert (
        json.loads(result["target_subclass_evidence"])["candidate_step8"]["reason"]
        == "UNKNOWN_PARENT"
    )


def test_terminal_outcome_and_component_identity_hold(candidate):
    original = _input(candidate)
    row = {**original, "primary_component_id": None, "component_accessions": []}
    result = candidate.project(row, composite=True)
    assert set(result) == {"target_subclass_evidence"}
    assert (
        json.loads(result["target_subclass_evidence"])["candidate_step8"]["reason"]
        == "INCOMPLETE_IDENTITY_KEY"
    )
    assert original["effective_class"] is None


def test_v4_adapter_guard_is_explicit_and_v37_refuses_candidate(candidate):
    profile = load_review_profile()
    with pytest.raises(ValueError, match="isolated V40"):
        IupharTargetClassificationAdapter(
            profile, table_contract="3.7.0", candidate_cascade=candidate
        )


def test_all_10_rf112_holds_precede_every_candidate_layer(candidate):
    blocked = {
        key: review
        for key, review in candidate.reviews.items()
        if review.identity_status != "MATCHED_RF112"
    }
    assert len(blocked) == 10
    for key, review in blocked.items():
        row = {
            **_input(candidate),
            "target_id": key,
            "effective_class": review.request.previous_class,
        }
        for composite in (False, True):
            projection = candidate.project(row, composite=composite)
            assert set(projection) == {"target_subclass_evidence"}
            evidence = json.loads(projection["target_subclass_evidence"])
            assert evidence["owner_review_hold"]["reason"] == review.reason
            assert evidence["owner_review_hold"]["blocked_evidence"] == sorted(
                review.blocked_evidence
            )
            assert evidence["candidate_step8"]["decision"] == "preserve_nullable"
