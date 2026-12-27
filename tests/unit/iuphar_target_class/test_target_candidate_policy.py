"""Candidate projection uses independent before-state, admission and evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields, replace
from pathlib import Path

import pytest

from bioetl.domain.normalization.target_candidate_policy import (
    select_working_subclass,
    BASELINES,
    CANDIDATE_SHA256,
    CandidatePolicy,
    SubclassProposal,
)
from bioetl.domain.normalization.target_classification_correction import (
    CANDIDATE_RULES_VERSION,
    WorkingSubclassSync,
    admitted_working_subclasses,
    CandidateCorrection,
    evaluate_correction,
    matrix_rows_for,
)
from bioetl.domain.normalization.target_classification_values import (
    project_effective_class,
)
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_SNAPSHOT,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v37_normalization_profile,
    target_v40_normalization_profile,
)
from bioetl.infrastructure.audit.gold_v13_audit import tier
from bioetl.infrastructure.audit.subclass_audit import candidate_coverage

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_LABEL = "Basic leucine zipper domain TFs"
_LAYER = "target_gold"
_PARENT = "Other Protein Target"


@pytest.fixture
def policy():
    return CandidatePolicy(
        (_ROOT / "configs/reference/iuphar/candidate-v4/admission-v1.json").read_bytes()
    )


@pytest.fixture
def review(policy):
    # Synthetic decision for the CHEMBL3255 shape. No approval is read or persisted.
    descriptions = '["synthetic component"]'
    req = WorkingSubclassSync(
        decision_id="fixture-1",
        operation="SYNC_WORKING_SUBCLASS",
        profile="L3A",
        target_id="CHEMBL3255",
        entity_id="chembl:CHEMBL3255",
        component_id="1576",
        taxon="9606",
        accession="P18846",
        entity="SINGLE PROTEIN",
        form_sha256=hashlib.sha256(descriptions.encode()).hexdigest(),
        snapshot_version=BASELINES[_LAYER] + ":0",
        baseline_sha256=policy.baseline_sha256,
        candidate_sha256=CANDIDATE_SHA256,
        previous_class=_PARENT,
        proposed_class=_PARENT,
        previous_subclasses=frozenset({_LABEL}),
        proposed_subclasses=frozenset({_LABEL}),
        previous_working_subclass=None,
        previous_status="unassigned",
        previous_decision_status="resolved",
        approved_label=_LABEL,
        proposed_working_subclass=_LABEL,
        supersedes=None,
        rules_version=CANDIDATE_RULES_VERSION,
        evidence_hash="e" * 64,
        independent_conclusion="APPROVED",
        iuphar_class=None,
        approvals=frozenset(
            {"scientific_reviewer", "independent_reviewer", "write_admission"}
        ),
        review_status="APPLY",
    )
    evidence = {
        "target_id": req.target_id,
        "component_id": req.component_id,
        "accession": req.accession,
        "entity": req.entity,
        "taxon": req.taxon,
        "snapshot_id": FAMILY_SUBCLASS_SNAPSHOT,
        "profile_sha256": policy.profile_sha256,
        "provider_target_id": None,
        "source": None,
        "reason": "source_unavailable",
        "rule_version": "target-subclass-1.0.0",
        "scope": "target",
        "release": "2026.3.1",
    }
    row = {
        "target_id": req.target_id,
        "entity_id": req.entity_id,
        "primary_component_id": 1576.0,
        "component_accessions": json.dumps([req.accession]),
        "taxonomy_id": 9606,
        "target_type": req.entity,
        "component_descriptions": descriptions,
        "target_components": json.dumps(
            {"accession": req.accession, "component_id": 1576}
        ),
        "target_class_profile_sha256": policy.profile_sha256,
        "iuphar_class": None,
        "iuphar_subclasses": "[]",
        "iuphar_target_id": None,
        "target_subgroup": "stale",
        "decision_status": "resolved",
        "effective_class": _PARENT,
        "effective_source": "local_rule",
        "target_working_subclass": None,
        "target_subclass_status": "unassigned",
        "effective_subclasses": json.dumps([_LABEL]),
        "target_subclass_evidence": json.dumps(evidence),
        "effective_subclass_projection_version": EFFECTIVE_SUBCLASS_V4_VERSION,
        "target_subclass_family_catalog_sha256": EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    }
    return req, row


def test_reject_non_ascii_digits_even_when_the_entire_taxon_binding_matches(
    policy, review
):
    req, row = review
    taxon = "960\u0666"
    evidence = json.loads(row["target_subclass_evidence"])
    evidence["taxon"] = taxon
    current = {
        **row,
        "taxonomy_id": taxon,
        "target_subclass_evidence": json.dumps(evidence),
    }
    verdict = evaluate_correction(
        replace(req, taxon=taxon), row=current, candidate=policy, layer=_LAYER
    )
    assert not verdict.allowed
    assert verdict.reason == "INCOMPLETE_IDENTITY_OR_ASSIGNMENT"


def test_compact_composite_gold_keeps_the_bound_identity(policy, review):
    req, row = review
    layer = "composite_gold_classification_projection"
    bound = replace(req, snapshot_version=BASELINES[layer] + ":0")
    with admitted_working_subclasses(policy, [(bound, row)], layer=layer) as sealed:
        projected = dict(sealed[req.target_id])
        for field in (
            "primary_component_id",
            "target_components",
            "component_descriptions",
            "component_accessions",
        ):
            projected.pop(field)
        assert valid_effective_subclasses(projected, projection_version="1.2.0")
        projected["chembl.target.primary_component_id"] = 1234
        assert not valid_effective_subclasses(projected, projection_version="1.2.0")


def test_projection_is_scoped_and_rejects_forged_owner_evidence(policy, review):
    req, row = review
    assert req.operation not in {r[0] for r in matrix_rows_for("L3A")}
    assert req.operation in {
        r[0] for r in matrix_rows_for("L3A", rules_version=CANDIDATE_RULES_VERSION)
    }
    assert evaluate_correction(req).reason == "UNKNOWN_OPERATION"
    assert evaluate_correction(req, candidate=policy, row=row, layer=_LAYER).allowed
    with admitted_working_subclasses(policy, [review], layer=_LAYER) as sealed:
        projected = sealed[req.target_id]
        assert projected["target_working_subclass"] == _LABEL
        assert projected["target_subgroup"] is None
        for key in (
            "effective_class",
            "effective_subclasses",
            "effective_source",
            "iuphar_class",
            "decision_status",
        ):
            assert projected[key] == row[key]
        assert row["target_working_subclass"] is None
        assert valid_effective_subclasses(projected, projection_version="1.2.0")
        assert not valid_effective_subclasses(projected)
        for field in (
            "target_id",
            "target_working_subclass",
            "iuphar_class",
            "effective_subclasses",
            "target_subclass_evidence",
            "chembl.target.effective_class",
            "component_accessions",
            "chembl.target.component_accessions",
            "uniprot.protein.accession",
            "uniprot.idmapping.uniprot_accession",
            "target_subgroup",
        ):
            assert not valid_effective_subclasses(
                {**projected, field: "tampered"}, projection_version="1.2.0"
            )
        for key in (
            "effective_source",
            "iuphar_class",
            "iuphar_subclasses",
            "target_subgroup",
            "primary_component_id",
            "component_accessions",
        ):
            missing = dict(projected)
            del missing[key]
            assert not valid_effective_subclasses(missing, projection_version="1.2.0")
    assert not valid_effective_subclasses(
        projected, projection_version="1.2.0", accepted=projected
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"profile": "L2D"},
        {"operation": "REFINE_FAMILY"},
        {"review_status": "HOLD"},
        {"review_status": "REJECT"},
        {"review_status": None},
        {"approvals": frozenset({"write_admission"})},
        {"independent_conclusion": "NO-GO"},
        {"mutate_official_fields": True},
        {"candidate_sha256": "0" * 64},
        {"baseline_sha256": "0" * 64},
        {"snapshot_version": "gold-v13"},
        {"rules_version": "tc-rf-203-correction-1.0.0"},
        {"evidence_hash": ""},
        {"previous_working_subclass": "old"},
        {"previous_status": "conflicting"},
        {"proposed_class": "Enzyme"},
        {"previous_subclasses": frozenset()},
        {"proposed_working_subclass": "Hydrolase"},
        {"approved_label": "Hydrolase"},
        {"supersedes": "missing"},
        {"known_decision_ids": frozenset({"fixture-1"})},
        {
            "supersedes": "old",
            "known_decision_ids": frozenset({"old"}),
            "supersession_edges": {"old": "fixture-1"},
        },
        {"accession": "wrong"},
        {"component_id": "0"},
        {"taxon": "10116"},
        {"entity_id": "wrong"},
        {"form_sha256": "1" * 64},
        {"target_id": "CHEMBL1"},
    ],
)
def test_refuse_unbound_sync(policy, review, changes):
    req, row = review
    verdict = evaluate_correction(
        replace(req, **changes), candidate=policy, row=row, layer=_LAYER
    )
    assert not verdict.allowed


@pytest.mark.parametrize(
    "changes",
    [
        {"effective_subclasses": json.dumps([_LABEL, _LABEL])},
        {"effective_subclasses": "[]"},
        {"target_working_subclass": _LABEL},
        {"decision_status": "requires_review"},
        {"target_subclass_status": "conflicting"},
        {"target_components": "{}"},
        {"uniprot.protein.accession": "P99999"},
        {"uniprot.idmapping.uniprot_accession": "P99999"},
        {"component_accessions": '["P99999"]'},
        {"chembl.target.component_accessions": '["P99999"]'},
        {"chembl.target.target_id": "CHEMBL99"},
        {"target_components": "["},
        {"primary_component_id": None},
        {"ec_assignment_status": "multiple_groups"},
        {"target_class_profile_sha256": "a" * 64},
        {"target_subclass_evidence": "{}"},
        {"effective_subclass_projection_version": "1.1.0"},
        {"target_subclass_family_catalog_sha256": "0" * 64},
    ],
)
def test_refuse_stale_before_state(policy, review, changes):
    req, row = review
    assert not evaluate_correction(
        req, candidate=policy, row={**row, **changes}, layer=_LAYER
    ).allowed
    with (
        pytest.raises(ValueError),
        admitted_working_subclasses(policy, [(req, {**row, **changes})], layer=_LAYER),
    ):
        pytest.fail("stale state admitted")


def test_multi_ec_allows_annotation_only(policy, review):
    req, row = review
    current = {
        **row,
        "effective_class": "Enzyme",
        "target_working_subclass": "Multifunctional",
        "effective_subclasses": '["Multifunctional"]',
        "target_subclass_status": "local",
        "ec_assignment_status": "multiple_groups",
    }
    base = CandidateCorrection(
        **{f.name: getattr(req, f.name) for f in fields(CandidateCorrection)}
    )
    annotation = replace(
        base,
        operation="ANNOTATE_ACTIVITY",
        previous_status="local",
        previous_class="Enzyme",
        proposed_class="Enzyme",
        previous_working_subclass="Multifunctional",
        previous_subclasses=frozenset({"Multifunctional"}),
        proposed_subclasses=frozenset({"Multifunctional"}),
    )
    assert evaluate_correction(
        annotation, candidate=policy, layer=_LAYER, row=current
    ).allowed
    correction = replace(
        annotation,
        operation="CORRECT_SUBCLASS",
        proposed_subclasses=frozenset({"Hydrolase"}),
    )
    verdict = evaluate_correction(
        correction, candidate=policy, layer=_LAYER, row=current
    )
    assert not verdict.allowed and verdict.reason == "ANNOTATE_ACTIVITY_ONLY"


def test_legacy_nuclear_parent_requires_official_membership() -> None:
    row = {
        "effective_class": "Receptor.Nuclear receptor",
        "decision_status": "resolved",
        "iuphar_class": "Receptor",
        "iuphar_match_status": "matched",
        "target_subclass_status": "official",
        "target_working_subclass": "Nuclear hormone receptors",
    }
    assert project_effective_class(row) == {"effective_class": "Receptor"}
    for change in (
        {"iuphar_class": None},
        {"iuphar_match_status": "unmatched"},
        {"target_subclass_status": "local"},
        {"target_working_subclass": None},
    ):
        assert project_effective_class({**row, **change}) == {
            "effective_class": None,
            "effective_source": "none",
            "decision_status": "requires_review",
        }


def test_status_and_nuclear_vocabulary_are_versioned():
    field = "target_subclass_status"
    with pytest.raises(ValueError):
        target_v37_normalization_profile().field_rules[field].normalizer(
            "owner_approved"
        )
    normalize = target_v40_normalization_profile().field_rules[field].normalizer
    for status in (
        "unassigned",
        "out_of_scope",
        "conflicting",
        "official",
        "local",
        "fallback",
        "owner_approved",
    ):
        assert normalize(status) == status
    with pytest.raises(ValueError):
        normalize("forced")
    row = {
        "effective_class": "Receptor",
        "iuphar_class": "Receptor",
        "iuphar_match_status": "matched",
        "target_subclass_status": "official",
        "target_working_subclass": "Nuclear hormone receptors",
        "target_subclass_evidence": '{"reason":"official"}',
    }
    assert (
        project_effective_subclass(row)["effective_subclasses"]
        == '["Nuclear receptor"]'
    )
    assert (
        project_effective_subclass(row, projection_version="1.2.0")[
            "effective_subclasses"
        ]
        == '["Nuclear hormone receptor"]'
    )


def test_precedence_and_ineligible_evidence(policy):
    owner = SubclassProposal("owner", "Transferase", "review", "APPLY")
    ec = SubclassProposal("multi_ec", "Multifunctional", "ec", "APPLY")
    curated = SubclassProposal("curated", "Hydrolase", "review", "APPLY")
    joined = SubclassProposal("cascade", "Lyase", "independent", "APPLY", 4)
    for items in ([owner, ec, curated], [curated, ec, owner]):
        assert select_working_subclass(policy, "Enzyme", items, composite=True) == (
            "Multifunctional",
            "multi_ec",
        )
    with pytest.raises(ValueError, match="admitted parent"):
        select_working_subclass(policy, "Receptor", [owner], composite=False)
    held = replace(owner, verdict="HOLD")
    assert select_working_subclass(
        policy, "Enzyme", [held, curated, joined], composite=False
    ) == (None, "review_required")
    assert select_working_subclass(
        policy, "Enzyme", [held, curated, joined], composite=True
    ) == ("Lyase", "step_4")
    assert select_working_subclass(policy, None, [owner], composite=True) == (
        None,
        "missing_class",
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"target_working_subclass": "Uncharacterized proteins"},
        {"effective_subclasses": '["Uncharacterized proteins"]'},
        {"effective_class": None},
    ],
)
def test_candidate_rejects_terminal_substitution(review, changes):
    _, row = review
    assert not valid_effective_subclasses(
        {**row, **changes}, projection_version="1.2.0"
    )


def test_metrics_keep_abstentions_and_fallbacks_separate():
    base = {
        "effective_class": "Enzyme",
        "target_working_subclass": "Hydrolase",
        "effective_subclasses": '["Hydrolase"]',
        "target_subclass_status": "local",
        "target_subclass_evidence": '{"reason":"ec","source":"review"}',
    }
    rows = [
        dict(base, target_id="1"),
        dict(base, target_id="2", target_subclass_status="fallback"),
        dict(base, target_id="3", target_working_subclass=None),
        dict(base, target_id="4", target_working_subclass=None, effective_class=None),
    ]
    assert candidate_coverage(rows) == {
        "total": 4,
        "filled": 2,
        "confirmed_specific": 1,
        "heuristic": 1,
        "unresolved": {"3": "missing_working_subclass", "4": "missing_class"},
    }
    assert (
        tier({"effective_subclasses": '["Uncharacterized proteins"]'}) == "unresolved"
    )
    assert tier({"effective_subclasses": None}) == "empty"
    with pytest.raises(ValueError):
        tier({"effective_subclasses": ""})
    with pytest.raises(ValueError, match="duplicate"):
        candidate_coverage(rows + rows)
