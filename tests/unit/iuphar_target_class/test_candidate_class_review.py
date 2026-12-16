"""Compare opt-in class review with the accepted offline v3 profile."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter
from bioetl.infrastructure.adapters.iuphar.snapshot_models import acceptance_contract
from iuphar_target_class.effective_policy import (
    CLASS_REVIEW_CANDIDATE_VERSION,
    EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
    WORKING_SUBCLASS_REVIEW_RULES_VERSION,
)
from iuphar_target_class.reviewed_classes import ReviewedClass
from tests.unit.iuphar_target_class.class_review_helpers import (
    classify_rows,
    load_review_profile,
)

pytestmark = pytest.mark.unit

_RYR_GO = ("GO:0005219", "ryanodine-sensitive calcium-release channel activity")


def _protein(target_id, name, accession, component_id, taxon=9606, go=None):
    refs = []
    if go:
        refs.append(
            {"xref_src_db": "GO_FUNCTION", "xref_id": go[0], "xref_name": go[1]}
        )
    component = {
        "component_id": component_id,
        "accession": accession,
        "component_type": "PROTEIN",
        "relationship": "SINGLE PROTEIN",
        "target_component_xrefs": refs,
    }
    return {
        "target_id": target_id,
        "pref_name": name,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": taxon,
        "organism": {9606: "Homo sapiens", 10090: "Mus musculus", 9913: "Bos taurus"}[
            taxon
        ],
        "primary_component_id": component_id,
        "component_accessions": json.dumps([accession]),
        "target_components": json.dumps([component]),
    }


def _compare(data):
    profile = load_review_profile()
    (legacy,) = classify_rows(profile, [data], profile.rules_version)
    (candidate,) = classify_rows(profile, [data], CLASS_REVIEW_CANDIDATE_VERSION)
    assert candidate.result.provenance == replace(
        legacy.result.provenance, rules_version=CLASS_REVIEW_CANDIDATE_VERSION
    )
    return legacy, candidate


def _assert_deferred(data, label, reason, *, prior_status="resolved"):
    legacy, candidate = _compare(data)
    assert legacy.result.decision_status == prior_status
    assert legacy.result.effective_class == legacy.result.local_class == label
    result = candidate.result
    assert result.decision_status == "requires_review"
    assert result.effective_class is result.local_class is None
    assert result.effective_source == "none"
    assert result.candidate_target_ids == legacy.result.candidate_target_ids
    assert reason in result.conflict_codes
    assert set(legacy.result.conflict_codes) <= set(result.conflict_codes)
    (original,) = (
        e
        for e in legacy.evidence.records
        if e.source_id in legacy.result.local_rule_ids
    )
    (witness,) = (e for e in candidate.evidence.records if e.source_id == reason)
    assert witness.evidence_id in result.local_evidence_ids
    assert original.source_id in witness.content
    assert (
        original.content.removeprefix(f"{result.provenance.matching_policy_version}:")
        in witness.content
    )
    return candidate


@pytest.mark.parametrize(
    ("target", "number", "accession", "component", "taxon"),
    [
        ("CHEMBL3663", 2, "P62993", 1978, 9606),
        ("CHEMBL4830", 2, "Q60631", 3147, 10090),
        ("CHEMBL3621028", 10, "Q13322", 10061, 9606),
        ("CHEMBL1649051", 7, "Q14451", 5098, 9606),
    ],
)
def test_growth_factor_receptor_bound_proteins(
    target, number, accession, component, taxon
):
    data = _protein(
        target,
        f"Growth factor receptor-bound protein {number}",
        accession,
        component,
        taxon,
    )
    _assert_deferred(data, "Receptor", "class_review_receptor_relation")


@pytest.mark.parametrize("term", ["receptor bound", "receptor\u2011bound"])
def test_receptor_bound_separators(term):
    data = _protein("CHEMBL3663", f"Growth factor {term} protein 2", "P62993", 1978)
    _assert_deferred(data, "Receptor", "class_review_receptor_relation")


@pytest.mark.parametrize("term", ["receptor binding", "receptor-associated"])
def test_relations_already_excluded_from_keyword_matching(term):
    data = _protein("CHEMBL3663", f"Growth factor {term} protein 2", "P62993", 1978)
    for row in _compare(data):
        assert row.result.effective_class is row.result.local_class is None
        assert row.result.effective_source == "none"


def test_relation_requires_a_whole_word():
    data = _protein(
        "CHEMBL3663", "Growth factor receptor-boundary protein", "P62993", 1978
    )
    for row in _compare(data):
        assert row.result.effective_class == "Receptor"
        assert row.result.effective_source == "keyword_rule"


def test_transcription_factor_needs_independent_receptor_support():
    data = _protein(
        "CHEMBL3255", "Cyclic AMP-dependent transcription factor ATF-1", "P18846", 1576
    )
    _assert_deferred(data, "Receptor.Nuclear receptor", "class_review_nuclear_receptor")


@pytest.mark.parametrize(
    ("target", "name", "accession", "component", "label"),
    [
        ("CHEMBL4549", "Apolipoprotein B-100", "P04114", 2866, "Ion Channel"),
        ("CHEMBL5864", "Kinesin-1 heavy chain", "P33176", 4324, "Enzyme.Isomerase"),
    ],
)
def test_unsubstantiated_manual_decisions(target, name, accession, component, label):
    _assert_deferred(
        _protein(target, name, accession, component), label, "class_review_manual"
    )


@pytest.mark.parametrize("name", ["Ryanodine receptor 3", "Calcium release receptor"])
def test_channel_go_on_the_primary_component(name):
    data = _protein("CHEMBL2365", name, "A2AGL3", 707, 10090, _RYR_GO)
    _assert_deferred(data, "Receptor", "class_review_channel")


@pytest.mark.parametrize(
    "name", ["Ryanodine receptor 2", "Cardiac calcium release receptor"]
)
def test_channel_candidate_without_go(name):
    data = _protein("CHEMBL4745", name, "E9Q401", 5789, 10090)
    data["target_protein_synonyms"] = "RyR2"
    row = _assert_deferred(
        data, "Receptor", "class_review_channel", prior_status="requires_review"
    )
    assert "ambiguous_match" in row.result.conflict_codes
    assert row.result.candidate_target_ids == ("748",)
    assert row.result.iuphar_class is None


def test_rf005_review_replaces_rejected_keyword_without_changing_official_match():
    data = _protein("CHEMBL4745", "Ryanodine receptor 2", "E9Q401", 5789, 10090)
    data["target_protein_synonyms"] = "RyR2"
    profile = load_review_profile()
    snapshot = profile.snapshot.snapshot
    review = ReviewedClass(
        "CHEMBL4745", "10090", "E9Q401", "Ion Channel", "manual_review", "review:case"
    )
    reviewed_profile = replace(
        profile,
        snapshot=replace(
            profile.snapshot,
            snapshot=replace(
                snapshot,
                reviewed_classes={**snapshot.reviewed_classes, review.key: review},
            ),
        ),
    )

    (before,) = classify_rows(profile, [data], WORKING_SUBCLASS_REVIEW_RULES_VERSION)
    (after,) = classify_rows(
        reviewed_profile, [data], WORKING_SUBCLASS_REVIEW_RULES_VERSION
    )
    (rf004,) = classify_rows(
        reviewed_profile, [data], EFFECTIVE_CLASS_REVIEW_RULES_VERSION
    )

    assert before.result.effective_class is rf004.result.effective_class is None
    assert after.result.effective_class == "Ion Channel"
    assert after.result.effective_source == "local_rule"
    assert after.result.match_status == before.result.match_status == "ambiguous"
    assert after.result.iuphar_class is before.result.iuphar_class is None
    assert after.result.candidate_target_ids == before.result.candidate_target_ids
    assert "ambiguous_match" in after.result.conflict_codes
    assert any("review:case" in evidence.content for evidence in after.evidence.records)


def test_unbound_component_go_cannot_veto_a_keyword():
    data = _protein(
        "CHEMBL2365", "Calcium release receptor", "A2AGL3", 707, 10090, _RYR_GO
    )
    data["primary_component_id"] = 999
    for row in _compare(data):
        assert row.result.effective_class == "Receptor"
        assert row.result.effective_source == "keyword_rule"
        assert "class_review_channel" not in row.result.conflict_codes


@pytest.mark.parametrize(
    ("data", "subclass"),
    [
        (
            _protein(
                "CHEMBL1785",
                "Endothelin receptor type B",
                "P24530",
                76,
                go=("GO:0005245", "voltage-gated calcium channel activity"),
            ),
            "G protein-coupled receptors",
        ),
        (
            _protein(
                "CHEMBL3009", "Receptor tyrosine-protein kinase erbB-4", "Q15303", 1338
            ),
            "Catalytic receptors",
        ),
        (
            _protein("CHEMBL206", "Estrogen receptor", "P03372", 410),
            "Nuclear hormone receptors",
        ),
    ],
    ids=["gpcr-unrelated-go", "receptor-kinase", "nuclear-receptor"],
)
def test_confirmed_receptors_keep_their_provider_class(data, subclass):
    for row in _compare(data):
        assert row.result.decision_status == "resolved"
        assert row.result.effective_class == row.result.iuphar_class == "Receptor"
        assert row.result.effective_source == "iuphar_normalized"
        assert row.result.iuphar_subclass == subclass


@pytest.mark.parametrize(
    ("data", "label"),
    [
        (
            _protein(
                "CHEMBL4680021",
                "Apolipoprotein L1",
                "O14791",
                19613,
                go=("GO:0005254", "chloride channel activity"),
            ),
            "Ion Channel",
        ),
        (
            _protein("CHEMBL6023", "Topoisomerase I", "Q2HPH0", 4544, 9913),
            "Enzyme.Isomerase",
        ),
    ],
    ids=["apol1", "topoisomerase-i"],
)
def test_unaffected_manual_decisions_are_preserved(data, label):
    for row in _compare(data):
        assert row.result.decision_status == "resolved"
        assert row.result.effective_class == row.result.local_class == label
        assert row.result.effective_source == "local_rule"
        assert "reviewed_target_effective_class" in row.result.local_rule_ids


def test_candidate_cannot_reuse_accepted_profile():
    profile = load_review_profile()
    candidate = replace(profile, rules_version=CLASS_REVIEW_CANDIDATE_VERSION)
    versions = (
        candidate.normalization_version,
        candidate.rules_version,
        candidate.classification_schema_version,
        candidate.matching_policy_version,
    )
    for receipt in (1, 2):
        with pytest.raises(ValueError, match="unsupported IUPHAR acceptance version"):
            acceptance_contract(receipt, versions)
    with pytest.raises(ValueError, match="unsupported IUPHAR computational profile"):
        IupharTargetClassificationAdapter(candidate, table_contract="3.7.0")


def test_effective_class_candidate_requires_unadmitted_v37():
    active = load_review_profile()
    candidate = replace(active, rules_version=EFFECTIVE_CLASS_REVIEW_RULES_VERSION)
    with pytest.raises(
        ValueError, match="effective-class candidate requires unadmitted V37"
    ):
        IupharTargetClassificationAdapter(candidate, table_contract="3.7.0")
    with pytest.raises(
        ValueError, match="effective-class candidate requires unadmitted V37"
    ):
        IupharTargetClassificationAdapter(
            replace(candidate, acceptance_sha256=None), table_contract="3.6.0"
        )


@pytest.mark.parametrize(
    ("name", "codes", "component_count", "expected_parent", "expected_ec_status"),
    [
        ("Beta-lactamase TEM", ["3.5.2.6"], 1, "Enzyme", "single_group"),
        (
            "Protein with two catalytic activities",
            ["3.5.2.6", "4.1.1.1"],
            1,
            "Enzyme",
            "multiple_groups",
        ),
        ("Inactive beta-lactamase", ["3.5.2.6"], 1, None, "conflicting_activity_name"),
        ("Protein kinase", ["3.5.2.6"], 1, None, "conflicting_activity_name"),
        ("Beta-lactamase TEM", [], 1, None, "unassigned"),
        ("Beta-lactamase TEM", ["3.5.2.6"], 2, None, "insufficient_evidence"),
    ],
    ids=[
        "single-ec",
        "multiple-ec",
        "inactive",
        "name-conflict",
        "no-ec",
        "two-components",
    ],
)
def test_candidate_ec_uses_bound_protein_without_trusting_ambiguous_gene_symbols(
    name, codes, component_count, expected_parent, expected_ec_status
):
    active = load_review_profile()
    candidate = replace(
        active,
        rules_version=EFFECTIVE_CLASS_REVIEW_RULES_VERSION,
        acceptance_sha256=None,
    )
    data = _protein("CHEMBL2065", name, "P62593", 405)
    data.update(taxonomy_id=562, organism="Escherichia coli")
    component = json.loads(data["target_components"])[0]
    component["target_component_synonyms"] = [
        {"syn_type": "GENE_SYMBOL", "component_synonym": symbol}
        for symbol in ("gene-A", "gene-B")
    ] + [{"syn_type": "EC_NUMBER", "component_synonym": code} for code in codes]
    data["target_components"] = json.dumps(
        [component]
        if component_count == 1
        else [component, {**component, "component_id": 406}]
    )
    run = {
        "input_row_id": "chembl.target:CHEMBL2065",
        "run_id": "rf004-scope",
        "run_started_at": "2026-12-14T06:24:39+00:00",
    }
    original = IupharTargetClassificationAdapter(active, table_contract="3.7.0")
    current = IupharTargetClassificationAdapter(candidate, table_contract="3.7.0")
    original_result = original.classify_record(data, **run).projection
    projection = current.classify_record(data, **run).projection

    assert original_result["ec_assignment_status"] == "insufficient_evidence"
    assert original_result["effective_class"] is None
    assert projection["effective_class"] == expected_parent
    assert projection["ec_assignment_status"] == expected_ec_status
    assert projection["iuphar_target_id"] == original_result["iuphar_target_id"]
    assert projection["iuphar_class"] == original_result["iuphar_class"]
    if expected_parent == "Enzyme":
        assert projection["effective_source"] == "ec_rule"
        assert json.loads(projection["ec_evidence"])["accession"] == "P62593"
