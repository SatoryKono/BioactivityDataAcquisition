"""Exercise the V40 runtime adapter's exact source-bound candidate layers."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.application.composite.helpers.candidate_cascade_features import (
    retain_candidate_features,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.adapter_inputs import prepare_ec_inputs
from bioetl.infrastructure.adapters.iuphar import candidate_cascade as candidate_loader
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.json import serialize_json_canonical, stable_json_hash
from bioetl.domain.normalization.target_cascade_contract import CASCADE_EVIDENCE_FIELD
from bioetl.domain.normalization.target_curated_membership import (
    _CURATED_OWNER_HOLD_AUDITS,
)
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
from iuphar_target_class.cascade_fallback import Hit, Protein, evidence_digest
from tests.unit.iuphar_target_class.class_review_helpers import load_review_profile

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def candidate():
    return load_candidate_cascade(
        Path("configs/reference/iuphar"), load_review_profile()
    )


def test_candidate_runtime_loader_is_v4_only(monkeypatch, tmp_path, candidate):
    profile = load_review_profile()
    root_calls = []
    loader_calls = []

    def configs_root():
        root_calls.append(tmp_path)
        return tmp_path

    def load_candidate(root, bound_profile):
        loader_calls.append((root, bound_profile))
        return candidate

    monkeypatch.setattr(candidate_loader, "resolve_configs_root", configs_root)
    monkeypatch.setattr(candidate_loader, "load_candidate_cascade", load_candidate)
    assert candidate_loader.load_for_contract("3.7.0", profile) is None
    assert root_calls == loader_calls == []
    assert candidate_loader.load_for_contract("4.0.0", profile) is candidate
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
    standalone = candidate.project(row, composite=False)
    assert standalone["effective_class"] == "Other Protein Target"
    assert standalone["target_working_subclass"] == "Uncharacterized proteins"
    assert standalone["target_subclass_status"] == "fallback"


@pytest.mark.parametrize(
    "field,value", [("l4_name", "wrong"), ("component_id", 1006), ("leaf_id", 1030)]
)
def test_reject_foreign_class_relation(candidate, field, value):
    row = _input(candidate)
    evidence = _regulatory_relation()
    evidence["classifications"][0][field] = value
    row["candidate_protein_classifications"] = evidence
    result = candidate.project(row, composite=True)
    assert result["effective_class"] == "Other Protein Target"
    assert result["target_working_subclass"] == "Uncharacterized proteins"
    assert result["target_subclass_status"] == "fallback"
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


@pytest.mark.parametrize("composite", [False, True])
def test_populated_rf112_holds_preserve_the_existing_scalar(candidate, composite):
    # The four previously populated RF112 controls from the first full V40 readback.
    populated = {
        "CHEMBL1641353": "Multifunctional",
        "CHEMBL2364674": "Transferase",
        "CHEMBL2364679": "Oxidoreductase",
        "CHEMBL5635": "Multifunctional",
    }
    blocked = {
        key: review
        for key, review in candidate.reviews.items()
        if review.identity_status != "MATCHED_RF112"
    }
    assert len(blocked) == 10 and populated.keys() <= blocked.keys()
    for key, review in blocked.items():
        row = {
            **_input(candidate),
            "target_id": key,
            "effective_class": review.request.previous_class,
            "target_working_subclass": populated.get(key),
        }
        before = dict(row)
        projection = candidate.project(row, composite=composite)
        assert set(projection) == {"target_subclass_evidence"}
        assert row == before
        evidence = json.loads(projection["target_subclass_evidence"])
        marker = evidence["owner_review_hold"]
        assert marker["decision_id"] == review.request.decision_id
        assert marker["reason"] == review.reason
        assert marker["blocked_evidence"] == sorted(review.blocked_evidence)
        if key in populated:
            assert marker == review.existing_hold_audit()
            assert "candidate_step8" not in evidence
            assert "owner_admission" not in evidence
            del evidence["owner_review_hold"]
            assert evidence == json.loads(row["target_subclass_evidence"])
        else:
            assert evidence["candidate_step8"]["decision"] == "preserve_nullable"


@pytest.mark.parametrize(
    "key,label,operation",
    [
        ("CHEMBL1075104", "Multifunctional", "ANNOTATE_ACTIVITY"),
        ("CHEMBL1075127", "Other protein targets", "CORRECT_SUBCLASS"),
        ("CHEMBL2176775", "Enzymes", "REFINE_FAMILY"),
        ("CHEMBL2111", "Translocase", "SYNC_WORKING_SUBCLASS"),
    ],
)
def test_owner_hold_never_replaces_existing_assignment(
    candidate, key, label, operation
):
    review = candidate.reviews[key]
    assert review.request.operation == operation
    row = {
        **_input(candidate),
        "target_id": key,
        "effective_class": review.request.previous_class,
        "target_working_subclass": label,
    }
    expected = {
        **json.loads(row["target_subclass_evidence"]),
        "owner_review_hold": review.existing_hold_audit(),
    }
    for composite in (False, True):
        projected = candidate.project(row, composite=composite)
        assert projected == {
            "target_subclass_evidence": serialize_json_canonical(expected)
        }
        assert candidate.project({**row, **projected}, composite=composite) == projected
        assert not review.allows_evidence(
            review.request.evidence_hash, independent=review.blocked_evidence
        )
    with pytest.raises(ValueError, match="Conflicting owner hold target identity"):
        candidate.project(
            {**row, "chembl.target.target_id": "CHEMBL99999"}, composite=True
        )
    with pytest.raises(ValueError, match="Missing original subclass evidence"):
        candidate.project({**row, "target_subclass_evidence": None}, composite=False)
    with pytest.raises(ValueError, match="Invalid original subclass evidence"):
        candidate.project({**row, "target_subclass_evidence": "[]"}, composite=True)
    admitted = replace(review, request=replace(review.request, review_status="APPLY"))
    with pytest.raises(ValueError, match="admitted review cannot produce"):
        admitted.existing_hold_audit()


def test_curated_hold_audit_pins_match_the_immutable_registry(candidate):
    assert _CURATED_OWNER_HOLD_AUDITS == {
        key: stable_json_hash(candidate.reviews[key].existing_hold_audit())
        for key in ("CHEMBL2111", "CHEMBL227", "CHEMBL3039")
    }


@pytest.mark.parametrize("key", ["CHEMBL2111", "CHEMBL227", "CHEMBL3039"])
@pytest.mark.parametrize("joined", [False, True])
def test_curated_populated_hold_validates_original_assignment(candidate, key, joined):
    inputs = json.loads(
        Path(
            "tests/fixtures/iuphar/target-classification-rf002/curated-v4.json"
        ).read_bytes()
    )["records"]
    raw = inputs[key]
    profile = load_review_profile()
    base_adapter = IupharTargetClassificationAdapter(
        profile, table_contract="4.0.0", joined_ec_sources=joined
    )
    adapter = IupharTargetClassificationAdapter(
        profile,
        table_contract="4.0.0",
        joined_ec_sources=joined,
        candidate_cascade=candidate,
    )
    metadata = {
        "input_row_id": key,
        "run_id": "curated-hold",
        "run_started_at": "2026-12-22T00:00:00Z",
    }
    original = base_adapter.classify_record(raw, **metadata).projection
    marked = adapter.classify_record(raw, **metadata).projection
    assert {field for field in original if marked[field] != original[field]} == {
        "target_subclass_evidence"
    }
    assert original["target_working_subclass"] is not None
    evidence = json.loads(marked["target_subclass_evidence"])
    marker = evidence.pop("owner_review_hold")
    assert marker == candidate.reviews[key].existing_hold_audit()
    assert evidence == json.loads(original["target_subclass_evidence"])
    row = {**raw, **marked}
    assert valid_effective_subclasses(row, projection_version="1.2.0")
    compact_fields = set(composite_classification_fields_for_version("2.0.0"))
    compact_fields.update(("target_id", "entity_id", "taxonomy_id"))
    compact = {field: value for field, value in row.items() if field in compact_fields}
    assert valid_projected_effective_subclasses(compact, projection_version="1.2.0")
    noncanonical = json.dumps({**evidence, "owner_review_hold": marker})
    assert noncanonical != marked["target_subclass_evidence"]
    assert not valid_effective_subclasses(
        {**row, "target_subclass_evidence": noncanonical}, projection_version="1.2.0"
    )
    assert not valid_projected_effective_subclasses(
        {**compact, "target_subclass_evidence": noncanonical},
        projection_version="1.2.0",
    )
    for forged in (
        {**marker, "reason": "different"},
        {**marker, "blocked_evidence": ["0" * 64]},
        {**marker, "extra": True},
        candidate.reviews[
            "CHEMBL2111" if key != "CHEMBL2111" else "CHEMBL227"
        ].existing_hold_audit(),
    ):
        tampered = serialize_json_canonical({**evidence, "owner_review_hold": forged})
        assert not valid_effective_subclasses(
            {**row, "target_subclass_evidence": tampered}, projection_version="1.2.0"
        )
        assert not valid_projected_effective_subclasses(
            {**compact, "target_subclass_evidence": tampered},
            projection_version="1.2.0",
        )
    tampered_source = serialize_json_canonical(
        {**evidence, "source": "unreviewed", "owner_review_hold": marker}
    )
    assert not valid_effective_subclasses(
        {**row, "target_subclass_evidence": tampered_source}, projection_version="1.2.0"
    )
    assert not valid_projected_effective_subclasses(
        {**compact, "target_working_subclass": "incorrect"}, projection_version="1.2.0"
    )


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


def test_hold_cascade_requires_independent_direct_evidence(candidate):
    review = candidate.reviews["CHEMBL2865"]
    row = {
        **_input(candidate),
        "effective_class": "Enzyme",
        "target_ec_numbers": "3.1.1.1",
    }
    held = replace(
        candidate, reviews={**dict(candidate.reviews), "CHEMBL99999": review}
    )
    blocked = held.project(row, composite=False)
    assert set(blocked) == {"target_subclass_evidence"}
    evidence = json.loads(blocked["target_subclass_evidence"])
    assert evidence["owner_review_hold"]["reason"] == review.reason
    assert evidence["candidate_step8"]["reason"] == "OWNER_REVIEW_HOLD"
    hit = Hit("Hydrolase", 2, "3.1.1.1")
    digest = evidence_digest(row, hit)
    admitted = replace(
        held,
        independent_evidence={
            **dict(held.independent_evidence),
            "CHEMBL99999": frozenset({digest}),
        },
    )
    after = admitted.project(row, composite=False)
    assert after["target_working_subclass"] == "Hydrolase"
    held_evidence = json.loads(after["target_subclass_evidence"])
    assert held_evidence["owner_review_hold"]["reason"] == review.reason
    reused = replace(
        held,
        independent_evidence={"CHEMBL99999": review.blocked_evidence},
    )
    assert "target_working_subclass" not in reused.project(row, composite=False)
    mode = replace(
        held,
        independent_evidence={
            "CHEMBL99999": frozenset(
                {evidence_digest(row, Hit("Hydrolase", 7, "frozen_parent_mode"))}
            )
        },
    )
    unlabeled = {**row, "target_ec_numbers": None}
    assert "target_working_subclass" not in mode.project(unlabeled, composite=False)


def test_joined_ec_survives_candidate_boundary_only_in_composite(candidate):
    business = {**_input(candidate), "effective_class": "Enzyme"}
    plain = candidate.project(business, composite=False)
    retain_candidate_features(
        {
            "uniprot.protein.accession": "Q8AWE3",
            "uniprot.idmapping.uniprot_accession": "Q8AWE3",
            "uniprot.protein.taxonomy_id": 9031,
            "uniprot.protein.protein_ec_numbers": ["3.1.1.1"],
            "uniprot.protein.go_terms": [{"id": "GO:0003723", "aspect": "F"}],
            "uniprot.protein.keywords": [{"name": "RNA-binding"}],
            "uniprot.protein.pfam_xrefs": [{"id": "PF00001"}],
        },
        business,
        {("uniprot_protein", "Q8AWE3"): "a" * 64},
        {},
    )
    before = Protein.from_joined(business)
    assert before is not None and before.ec == ("3.1.1.1",)
    item = TargetClassificationInput("CHEMBL99999", business)
    prepared = prepare_ec_inputs((item,), joined=True)[0].business_data
    assert Protein.from_joined(prepared) == before
    assert candidate.project(prepared, composite=False) == plain
    result = candidate.project(prepared, composite=True)
    assert result["target_working_subclass"] == "Hydrolase"
    cascade = json.loads(result["target_subclass_evidence"])["candidate_cascade"]
    assert cascade["step"] == 2
    assert cascade["evidence_hash"] == evidence_digest(
        business, Hit("Hydrolase", 2, "3.1.1.1")
    )
