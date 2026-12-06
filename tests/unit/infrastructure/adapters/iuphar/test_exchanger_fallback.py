"""RF-003 exchanger name fallback, including precedence and replay of the v1 policy."""

import json
from dataclasses import replace

import pytest

from iuphar_target_class.identifier_roles import (
    EXCHANGER_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.reviewed_classes import ReviewedClass
from tests.unit.infrastructure.adapters.iuphar.test_target_classification import (
    _channel_ec_adapter,
    _classify,
    _profile,
)

pytestmark = pytest.mark.unit

SLC_CLASS = "Transporters.SLC superfamily of solute carriers"


@pytest.mark.parametrize(
    "target_id,name,taxon,organism,accession",
    [
        (
            "CHEMBL2865",
            "Sodium/hydrogen exchanger 1",
            9986,
            "Oryctolagus cuniculus",
            "P23791",
        ),
        (
            "CHEMBL3770",
            "Sodium/hydrogen exchanger 2",
            9986,
            "Oryctolagus cuniculus",
            "P50482",
        ),
        (
            "CHEMBL3879868",
            "Sodium/hydrogen exchanger isoform 3",
            9823,
            "Sus scrofa",
            "Q9XSD0",
        ),
    ],
)
def test_exchanger_fills_empty_class_and_records_local_evidence(
    tmp_path, target_id, name, taxon, organism, accession
):
    profile = _profile(tmp_path)
    row = {
        "target_id": target_id,
        "pref_name": name,
        "taxonomy_id": taxon,
        "organism": organism,
        "component_accessions": accession,
        "target_protein_synonyms": None,
    }
    previous = _classify(
        _channel_ec_adapter(profile, REVIEWED_CLASS_POLICY_VERSION), **row
    )
    current = _classify(_channel_ec_adapter(profile, EXCHANGER_POLICY_VERSION), **row)
    assert previous.projection["effective_class"] is None
    assert previous.projection["decision_status"] == "unresolved"
    assert current.projection["effective_class"] == SLC_CLASS
    assert current.projection["effective_source"] == "keyword_rule"
    assert current.projection["decision_status"] == "resolved"
    assert current.projection["iuphar_match_status"] == "source_unavailable"
    assert current.projection["local_class"] == SLC_CLASS
    for field in (
        "iuphar_class",
        "iuphar_target_id",
        "iuphar_annotation_status",
    ):
        assert current.projection[field] is None
    output = {a.name: json.loads(a.payload) for a in current.artifacts}
    (witness,) = [
        e
        for e in output["evidence.json"]
        if e["source_id"] == "name_keyword_effective_class"
    ]
    assert witness["evidence_type"] == "local_rule"
    assert name in witness["content"]
    assert EXCHANGER_POLICY_VERSION in witness["content"]
    assert (
        witness["evidence_id"] in output["classification.json"][0]["local_evidence_ids"]
    )


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Na/H EXCHANGER", SLC_CLASS),
        ("monoexchangers", SLC_CLASS),
        ("exchanger-binding protein", SLC_CLASS),
        ("sodium exchange protein", None),
        (None, None),
        ("unknown", None),
    ],
)
def test_exchanger_uses_case_insensitive_substring_in_preferred_name_only(
    tmp_path, name, expected
):
    result = _classify(
        _channel_ec_adapter(_profile(tmp_path), EXCHANGER_POLICY_VERSION),
        pref_name=name,
        component_accessions=None,
        target_protein_synonyms="sodium exchanger",
        target_gene_synonyms="exchanger",
        target_description="exchanger",
        component_descriptions='["exchanger"]',
    )
    assert result.projection["effective_class"] == expected


@pytest.mark.parametrize(
    "target_type", ["PROTEIN COMPLEX", "PROTEIN FAMILY", "CELL-LINE"]
)
def test_exchanger_requires_single_protein(tmp_path, target_type):
    result = _classify(
        _channel_ec_adapter(_profile(tmp_path), EXCHANGER_POLICY_VERSION),
        pref_name="Sodium/hydrogen exchanger",
        target_type=target_type,
    )
    assert result.projection["effective_class"] is None
    assert "unsupported_target_type" in result.diagnostic_codes


@pytest.mark.parametrize(
    "changes,expected,source",
    [
        (
            {"pref_name": "Sodium/calcium exchanger 1"},
            "Transporter",
            "iuphar_normalized",
        ),
        (
            {
                "target_id": "CHEMBL3714292",
                "pref_name": "Ecto-NOX disulfide-thiol exchanger 2",
                "component_accessions": "Q16206",
                "target_ec_numbers": "1.-.-.-",
            },
            "Enzyme.Oxidoreductase",
            "ec_rule",
        ),
        (
            {"pref_name": "Calcium exchanger kinase", "component_accessions": None},
            "Enzyme.Transferase",
            "keyword_rule",
        ),
    ],
)
def test_exchanger_preserves_previous_assignments(tmp_path, changes, expected, source):
    profile = _profile(tmp_path, target_changes={"type": "transporter"})
    for policy in (REVIEWED_CLASS_POLICY_VERSION, EXCHANGER_POLICY_VERSION):
        result = _classify(
            _channel_ec_adapter(profile, policy),
            target_protein_synonyms=None,
            **changes,
        )
        assert result.projection["effective_class"] == expected
        assert result.projection["effective_source"] == source


def test_reviewed_class_has_precedence_over_exchanger(tmp_path):
    profile = _profile(tmp_path)
    review = ReviewedClass(
        "CHEMBL3494", "10141", "P48766", "Transporter", "manual_review", "unit-fixture"
    )
    snapshot = replace(profile.snapshot.snapshot, reviewed_classes={review.key: review})
    profile = replace(profile, snapshot=replace(profile.snapshot, snapshot=snapshot))
    result = _classify(
        _channel_ec_adapter(profile, EXCHANGER_POLICY_VERSION),
        target_id=review.target_chembl_id,
        taxonomy_id=10141,
        organism="Cavia porcellus",
        component_accessions=review.primary_uniprot,
        pref_name="Sodium/calcium exchanger 1",
        target_protein_synonyms=None,
    )
    assert result.projection["effective_class"] == "Transporter"
    assert result.projection["effective_source"] == "local_rule"
    assert result.projection["iuphar_target_id"] is None


def test_exchanger_preserves_conflicting_provider_annotation_for_review(tmp_path):
    profile = _profile(
        tmp_path, target_changes={"type": "vgic", "familyIds": [1, 78, 471]}
    )
    row = {"pref_name": "Sodium/calcium exchanger", "target_protein_synonyms": None}
    old = _classify(_channel_ec_adapter(profile, REVIEWED_CLASS_POLICY_VERSION), **row)
    new = _classify(_channel_ec_adapter(profile, EXCHANGER_POLICY_VERSION), **row)
    assert old.projection["effective_class"] is None
    assert new.projection["effective_class"] == SLC_CLASS
    for result in (old, new):
        assert result.projection["decision_status"] == "requires_review"
        assert result.projection["iuphar_target_id"] == "1"
        assert result.projection["iuphar_class"] is None
        assert result.projection["iuphar_annotation_status"] == "conflicting"
