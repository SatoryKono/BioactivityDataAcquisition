"""Exercise the V40 runtime adapter's exact source-bound candidate layers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.composition.runtime_builders import config_access
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_cascade_contract import CASCADE_EVIDENCE_FIELD
from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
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


def test_candidate_config_access_is_v4_only(monkeypatch, tmp_path, candidate):
    profile = load_review_profile()
    root_calls = []
    loader_calls = []

    def configs_root():
        root_calls.append(tmp_path)
        return tmp_path

    def load_candidate(root, bound_profile):
        loader_calls.append((root, bound_profile))
        return candidate

    monkeypatch.setattr(config_access, "resolve_configs_root", configs_root)
    monkeypatch.setattr(
        config_access.candidate_cascade, "load_candidate_cascade", load_candidate
    )
    assert config_access.load_target_candidate_cascade("3.7.0", profile) is None
    assert root_calls == loader_calls == []
    assert config_access.load_target_candidate_cascade("4.0.0", profile) is candidate
    assert root_calls == [tmp_path]
    assert loader_calls == [(tmp_path / "reference/iuphar", profile)]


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


_REVIEWED_GROUPS = {
    "CHEMBL2108": "Cyclins",
    "CHEMBL2165": "Cyclins",
    "CHEMBL2582": "Cyclins",
    "CHEMBL2120": "Growth factors",
    "CHEMBL2139": "Growth factor-binding proteins",
    "CHEMBL2157": "Chemokines",
    "CHEMBL3041": "G protein-coupled receptors",
}


@pytest.fixture(scope="module")
def reviewed_group_inputs():
    groups = json.loads(
        Path(
            "tests/integration/composite/other_protein_group_controls.json"
        ).read_bytes()
    )
    working = json.loads(
        Path(
            "tests/fixtures/iuphar/target-classification-rf002/curated-v4.json"
        ).read_bytes()
    )["records"]
    return {**groups, "CHEMBL3041": working["CHEMBL3041"]}


@pytest.mark.parametrize("joined", [False, True])
@pytest.mark.parametrize("key,label", _REVIEWED_GROUPS.items())
def test_exact_reviewed_membership_synchronizes_array_only_in_v40(
    candidate, reviewed_group_inputs, key, label, joined
):
    raw = reviewed_group_inputs[key]
    profile = load_review_profile()
    legacy = IupharTargetClassificationAdapter(
        profile, table_contract="3.7.0", joined_ec_sources=joined
    )
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        candidate_cascade=candidate,
        joined_ec_sources=joined,
    )
    original = legacy.classify_record(
        raw,
        input_row_id=key,
        run_id="rf004-sync",
        run_started_at="2026-12-22T00:00:00Z",
    ).projection
    projection = adapter.classify_record(
        raw,
        input_row_id=key,
        run_id="rf004-sync",
        run_started_at="2026-12-22T00:00:00Z",
    ).projection
    row = {**raw, **projection}
    assert all(
        projection[field] == value
        for field, value in original.items()
        if field.startswith("iuphar_") or field == "decision_status"
    )
    assert original["effective_subclasses"] == "[]"
    assert projection["target_working_subclass"] == label
    assert json.loads(projection["effective_subclasses"]) == [label]
    assert valid_effective_subclasses(row, projection_version="1.2.0")
    compact_fields = set(composite_classification_fields_for_version("2.0.0"))
    compact_fields.update(("target_id", "entity_id", "taxonomy_id"))
    compact = {field: value for field, value in row.items() if field in compact_fields}
    assert valid_projected_effective_subclasses(compact, projection_version="1.2.0")
    evidence = json.loads(projection["target_subclass_evidence"])
    assert CASCADE_EVIDENCE_FIELD not in evidence
    forged = serialize_json_canonical({**evidence, "source": "unreviewed"})
    assert not valid_effective_subclasses(
        {**row, "target_subclass_evidence": forged}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(
        {**row, "effective_subclasses": "[]"}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(
        {**row, "component_accessions": '["Q12345"]'}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(
        {**row, "effective_class": "Ion Channel"}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(
        {**row, "effective_class": None}, projection_version="1.2.0"
    )
    assert not valid_effective_subclasses(
        {**row, "effective_subclasses": '["Hydrolase"]'}, projection_version="1.2.0"
    )
