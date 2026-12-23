"""Exercise the V40 runtime adapter's exact source-bound candidate layers."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import polars as pl
import pytest
from iuphar_target_class.cascade_fallback import component_scope
from bioetl.application.composite.helpers.candidate_cascade_features import (
    protein_class_relations,
    retain_candidate_features,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)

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
    assert candidate.project(row, composite=False).keys() == {
        "target_subclass_evidence"
    }


@pytest.fixture
def verified_silver_relation(candidate):
    path = Path(
        "tests/fixtures/iuphar/target-classification-rf005/protein-class-silver-row.json"
    )
    fixture = json.loads(path.read_bytes())
    relation = fixture["relation"]
    scope = fixture["target_scope"]
    assert relation["target_id"] == scope["target_id"]
    assert relation["component_id"] == scope["primary_component_id"]
    assert all(type(relation[f"l{level}_id"]) is str for level in range(1, 6))
    assert type(relation["leaf_id"]) is str
    row = {**_input(candidate), **scope}
    # The source target was already Enzyme/Hydrolase. Simulate an unassigned
    # prior using its actual component identity to test the conditional map.
    prior = json.loads(row["target_subclass_evidence"])
    prior.update(
        target_id=scope["target_id"],
        component_id=str(relation["component_id"]),
        taxon=str(scope["taxonomy_id"]),
        accession=json.loads(scope["component_accessions"])[0],
    )
    row["target_subclass_evidence"] = serialize_json_canonical(prior)
    frames = {"chembl_target_protein_classification": pl.DataFrame([relation])}
    retain_candidate_features(
        {}, row, source_hashes(frames), protein_class_relations(frames)
    )
    payload = row["candidate_protein_classifications"]
    assert payload["source_hash"] == relation["content_hash"]
    assert payload["classifications"][0]["leaf_id"] == relation["leaf_id"]
    return row, fixture


def test_native_silver_text_ids_admit_the_existing_catalog_pair(
    candidate, verified_silver_relation
):
    row, fixture = verified_silver_relation
    scope = component_scope(row)
    assert scope is not None and candidate.protein_classes is not None
    hit = candidate.protein_classes.resolve(row, scope)
    assert (hit.parent, hit.label, hit.class_id, hit.level) == (
        "Enzyme",
        "Hydrolase",
        1028,
        2,
    )
    assert hit.source_hash == fixture["relation"]["content_hash"]
    projected = candidate.project(row, composite=True)
    after = {**row, **projected}
    assert after["effective_class"] == hit.parent
    assert after["target_working_subclass"] == hit.label
    assert after["effective_subclasses"] == '["Hydrolase"]'
    assert after["effective_source"] == "local_rule"
    assert after["decision_status"] == row["decision_status"]
    assert after["iuphar_class"] == row["iuphar_class"]
    evidence = json.loads(after["target_subclass_evidence"])
    assert evidence[CASCADE_EVIDENCE_FIELD]["step"] == 0
    assert evidence[CASCADE_EVIDENCE_FIELD]["basis"] == (
        f"ChEMBL_37:1028:2:{hit.source_hash}"
    )
    assert valid_cascade_projection(after, evidence)
    # Existing valid standalone and populated paths retain their own policy.
    standalone = candidate.project(row, composite=False)
    assert (
        json.loads(standalone["target_subclass_evidence"])
        .get(CASCADE_EVIDENCE_FIELD, {})
        .get("step")
        != 0
    )
    assert (
        candidate.project({**row, **fixture["observed_decision"]}, composite=True) == {}
    )


def test_canonical_mixed_integer_text_path_preserves_catalog_identity(
    candidate, verified_silver_relation
):
    row, _ = verified_silver_relation
    scope = component_scope(row)
    assert scope is not None and candidate.protein_classes is not None
    original = candidate.protein_classes.resolve(row, scope)
    relation = row["candidate_protein_classifications"]["classifications"][0]
    for field in ("l1_id", "l3_id", "leaf_id"):
        relation[field] = int(relation[field])
    assert candidate.protein_classes.resolve(row, scope) == original


@pytest.mark.parametrize(
    "field,value",
    [
        ("l1_id", True),
        ("l2_id", 1028.0),
        ("l2_id", "01028"),
        ("l2_id", "1028.0"),
        ("l2_id", " 1028"),
        ("l2_id", "+1028"),
        ("l3_id", "1078"),
        ("l3_id", "not_an_id"),
        ("l2_id", None),
        ("l5_id", None),
        ("l4_name", "Foreign branch"),
        ("leaf_id", True),
        ("leaf_id", 18.0),
        ("leaf_id", "018"),
        ("leaf_id", "19"),
        ("component_id", 4666.0),
        ("component_id", "04666"),
        ("component_id", 4667),
        ("chembl_release", "ChEMBL_36"),
        ("classification_status", "unresolved"),
    ],
)
def test_silver_path_rejects_malformed_or_foreign_identity(
    candidate, verified_silver_relation, field, value
):
    row, _ = verified_silver_relation
    relation = row["candidate_protein_classifications"]["classifications"][0]
    relation[field] = value
    scope = component_scope(row)
    assert scope is not None and candidate.protein_classes is not None
    assert candidate.protein_classes.resolve(row, scope) is None
    projected = candidate.project(row, composite=True)
    evidence = json.loads(projected["target_subclass_evidence"])
    assert evidence.get(CASCADE_EVIDENCE_FIELD, {}).get("step") != 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("release", "ChEMBL_36"),
        ("target_id", "CHEMBL1"),
        ("source_hash", "unverified"),
    ],
)
def test_silver_path_requires_complete_released_source_binding(
    candidate, verified_silver_relation, field, value
):
    row, _ = verified_silver_relation
    row["candidate_protein_classifications"][field] = value
    scope = component_scope(row)
    assert scope is not None and candidate.protein_classes is not None
    assert candidate.protein_classes.resolve(row, scope) is None


def test_silver_path_cannot_replace_a_conflicting_parent_or_ignore_bad_relation(
    candidate, verified_silver_relation
):
    row, _ = verified_silver_relation
    scope = component_scope(row)
    assert scope is not None and candidate.protein_classes is not None
    assert (
        candidate.protein_classes.resolve({**row, "effective_class": "Receptor"}, scope)
        is None
    )
    payload = row["candidate_protein_classifications"]
    other = {**payload["classifications"][0], "l3_id": "1078"}
    payload["classifications"].append(other)
    assert candidate.protein_classes.resolve(row, scope) is None


@pytest.mark.parametrize("disposition", ["HOLD", "REJECT"])
def test_valid_string_path_cannot_bypass_a_refused_owner_decision(
    candidate, verified_silver_relation, disposition
):
    row, _ = verified_silver_relation
    assert (
        candidate.composite_reviews is not None
        and candidate.protein_classes is not None
    )
    review = candidate.composite_reviews["CHEMBL1075104"]
    # Synthetic per-row test refusal, never a real review/admission.
    refused = replace(
        review,
        request=replace(
            review.request, target_id=row["target_id"], review_status=disposition
        ),
    )
    guarded = replace(candidate, composite_reviews={row["target_id"]: refused})
    scope = component_scope(row)
    assert (
        scope is not None and candidate.protein_classes.resolve(row, scope) is not None
    )
    projected = guarded.project(row, composite=True)
    assert set(projected) == {"target_subclass_evidence"}
    evidence = json.loads(projected["target_subclass_evidence"])
    assert evidence["candidate_step8"]["reason"] == "OWNER_REVIEW_HOLD"
    assert evidence["owner_review_hold"]["blocked_evidence"] == sorted(
        refused.blocked_evidence
    )
    assert CASCADE_EVIDENCE_FIELD not in evidence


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
