"""RF-112 replay of the source-bound joined CHEMBL1250371 alias.

The values are the selected immutable proof facts from ChEMBL 37 component
5229 and the observed UniProt P25805 source. The donor stays unbound.
"""

from __future__ import annotations

import json

import pytest

from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_composite_gold_validation import (
    valid_projected_effective_subclasses,
)
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_reviewed_accession_alias import (
    reviewed_projected_accession_alias,
)

pytestmark = [pytest.mark.unit, pytest.mark.no_api]


@pytest.fixture
def compact_row() -> dict[str, object]:
    """Persisted Gold identity and the exact native EC and subclass observations."""
    ec = {
        "accession": "Q8I6V0",
        "component_codes": ["3.4.22.-"],
        "component_form": "Cysteine proteinase falcipain 1",
        "component_id": "5229",
        "entity": "SINGLE PROTEIN",
        "reason": "single_group",
        "reported_groups": [3],
        "sources": [
            {
                "accession": "Q8I6V0",
                "availability": "present",
                "column": "target_components.target_component_synonyms.EC_NUMBER",
                "component_bound": True,
                "groups": [3],
                "malformed_source_encoding": False,
                "parsed": [
                    {
                        "category_name": "Hydrolases",
                        "confirmed_levels": ["3", "3.4", "3.4.22"],
                        "depth": 3,
                        "diagnostic": None,
                        "raw": "3.4.22.-",
                        "valid": True,
                    }
                ],
                "preliminary_allowed": True,
                "primary_component_id": "5229",
                "provider": "chembl",
                "raw": ["3.4.22.-"],
                "source_hash": None,
                "target_id": "CHEMBL1250371",
                "taxonomy_id": "36329",
            },
            {
                "accession": "P25805",
                "availability": "present",
                "column": "uniprot.protein.protein_ec_numbers",
                "component_bound": False,
                "groups": [],
                "malformed_source_encoding": False,
                "parsed": [
                    {
                        "category_name": "Hydrolases",
                        "confirmed_levels": ["3", "3.4", "3.4.22"],
                        "depth": 3,
                        "diagnostic": None,
                        "raw": "3.4.22.-",
                        "valid": True,
                    }
                ],
                "preliminary_allowed": True,
                "primary_component_id": "5229",
                "provider": "uniprot",
                "raw": '["3.4.22.-"]',
                "source_hash": "034bb11137c6da556efa86623ff8bc6ad9dea25b85646b36564fa31fd1af1cf1",  # pragma: allowlist secret
                "target_id": "CHEMBL1250371",
                "taxonomy_id": "36329",
            },
        ],
        "status": "single_group",
        "target_ec_numbers_raw": "3.4.22.-",
        "target_id": "CHEMBL1250371",
        "taxon": "36329",
        "version": "1.0.0",
    }
    evidence: dict[str, object] = {
        "accession": "Q8I6V0",
        "component_id": "5229",
        "ec_assignment_status": "single_group",
        "effective_subclass": {
            "component_role": None,
            "kind": "catalytic",
            "label": "Hydrolase",
            "reason": "confirmed_ec_group",
            "references": [],
            "subgroup": None,
        },
        "entity": "SINGLE PROTEIN",
        "profile_sha256": "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",  # pragma: allowlist secret
        "provider_target_id": None,
        "reason": "confirmed_ec_group",
        "release": "2026.3.1",
        "rule_version": "enzyme-ec-subclasses-1.2.0",
        "scope": "target",
        "snapshot_id": (
            "gtopdb:2026.3.1:48825b4fb54b0051d4eb01fd045fc448f14e44cc2ada4fd3ffe620d932a249f7"  # pragma: allowlist secret
        ),
        "source": "BioETL reviewed EC",
        "target_id": "CHEMBL1250371",
        "taxon": "36329",
    }
    evidence["ec_sources"] = ec["sources"]
    return {
        "target_id": "CHEMBL1250371",
        "taxonomy_id": 36329,
        "uniprot_accession": "P25805",
        "decision_status": "requires_review",
        "ec_assignment_status": "single_group",
        "ec_top_level_categories": "[3]",
        "ec_evidence": serialize_json_canonical(ec),
        "effective_class": "Enzyme",
        "effective_source": "local_rule",
        "effective_subclass_projection_version": "1.1.0",
        "effective_subclasses": '["Hydrolase"]',
        "iuphar_class": None,
        "iuphar_family_paths": "[]",
        "iuphar_subclasses": "[]",
        "iuphar_target_id": None,
        "target_class_profile_sha256": evidence["profile_sha256"],
        "target_subclass_evidence": serialize_json_canonical(evidence),
        "target_subclass_status": "local",
        "target_subgroup": None,
        "target_working_subclass": "Hydrolase",
    }


@pytest.fixture
def joined_row(compact_row: dict[str, object]) -> dict[str, object]:
    """Qualified post-join shape; ChEMBL target xrefs survive finalization."""
    row = {**compact_row}
    row.pop("target_id")
    row.pop("taxonomy_id")
    row.pop("uniprot_accession")
    row.update(
        {
            "chembl.target.target_id": "CHEMBL1250371",
            "chembl.target.taxonomy_id": 36329,
            "chembl.target.primary_component_id": "5229",
            "chembl.target.component_accessions": '["Q8I6V0"]',
            "chembl.target.target_type": "SINGLE PROTEIN",
            "chembl.target.target_xref_uniprot_ids": "P25805|Q8I6V0",
            "chembl.target_component.component_id": "5229",
            "uniprot.idmapping.uniprot_accession": "P25805",
            "uniprot.protein.taxonomy_id": 36329,
        }
    )
    return row


def test_native_joined_alias_preserves_the_original_assignment(joined_row):
    assert valid_ec_decision(joined_row)
    assert valid_effective_subclasses(joined_row)
    evidence = json.loads(joined_row["ec_evidence"])
    assert evidence["sources"][0]["groups"] == [3]
    assert evidence["sources"][1]["groups"] == []
    assert evidence["sources"][1]["component_bound"] is False
    assert joined_row["decision_status"] == "requires_review"


def test_candidate_premerge_transports_exact_joined_alias_witness(joined_row):
    from bioetl.application.composite.helpers.candidate_cascade_features import (
        retain_candidate_features,
    )

    business = {
        "target_id": joined_row["chembl.target.target_id"],
        "taxonomy_id": joined_row["chembl.target.taxonomy_id"],
        "primary_component_id": joined_row["chembl.target.primary_component_id"],
        "component_accessions": joined_row["chembl.target.component_accessions"],
        "target_type": joined_row["chembl.target.target_type"],
        "target_xref_uniprot_ids": joined_row["chembl.target.target_xref_uniprot_ids"],
        "uniprot_accession": "P25805",
    }
    projection = {
        k: v for k, v in joined_row.items() if not k.startswith(("chembl.", "uniprot."))
    }
    assert not valid_effective_subclasses({**business, **projection})
    retain_candidate_features(joined_row, business, {}, {})
    candidate = {**business, **projection}
    assert valid_effective_subclasses(candidate)
    assert (
        json.loads(candidate["ec_evidence"])["sources"][1]["component_bound"] is False
    )
    assert json.loads(candidate["ec_evidence"])["sources"][1]["groups"] == []
    assert candidate["target_working_subclass"] == "Hydrolase"
    assert candidate["decision_status"] == "requires_review"

    # Qualified conflict remains visible to the alias guard; no proof is
    # fabricated for another target or an absent raw witness.
    for field in ("uniprot.idmapping.uniprot_accession", "uniprot.protein.taxonomy_id"):
        changed = {k: v for k, v in business.items() if k != field}
        with_conflict = {**joined_row, field: "borrowed"}
        retain_candidate_features(with_conflict, changed, {}, {})
        assert not valid_effective_subclasses({**changed, **projection})
    unrelated = {"target_id": "CHEMBL1250372"}
    retain_candidate_features(joined_row, unrelated, {}, {})
    assert "uniprot.idmapping.uniprot_accession" not in unrelated
    missing = {
        k: v for k, v in business.items() if k != "uniprot.idmapping.uniprot_accession"
    }
    source = {
        k: v
        for k, v in joined_row.items()
        if k != "uniprot.idmapping.uniprot_accession"
    }
    retain_candidate_features(source, missing, {}, {})
    assert not valid_effective_subclasses({**missing, **projection})


def test_projected_gold_alias_preserves_native_ec_evidence(compact_row):
    assert reviewed_projected_accession_alias(compact_row)
    assert valid_projected_effective_subclasses(compact_row)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("chembl.target.target_id", "CHEMBL1250372"),
        ("target_id", "CHEMBL1250372"),
        ("chembl.target.primary_component_id", "5230"),
        ("primary_component_id", "5230"),
        ("chembl.target.component_accessions", '["P25805"]'),
        ("component_accessions", '["P25805"]'),
        ("chembl.target.taxonomy_id", 9606),
        ("taxonomy_id", 9606),
        ("chembl.target.target_type", "PROTEIN COMPLEX"),
        ("chembl.target.target_xref_uniprot_ids", "P25805"),
        ("chembl.target.target_xref_uniprot_ids", None),
        ("target_xref_uniprot_ids", "P25805|Q8I6V0|P11111"),
        ("chembl.target_component.component_id", "5230"),
        ("uniprot.idmapping.uniprot_accession", "P11111"),
        ("uniprot.protein.accession", "Q8I6V0"),
        ("uniprot.protein.taxonomy_id", 9606),
        ("uniprot.protein.content_hash", "wrong"),
    ],
)
def test_raw_alias_rejects_conflicting_joined_identity(joined_row, field, value):
    changed = {**joined_row, field: value}
    assert not reviewed_projected_accession_alias(changed)
    assert not valid_effective_subclasses(changed)


def test_raw_alias_cannot_omit_its_xref(joined_row):
    del joined_row["chembl.target.target_xref_uniprot_ids"]
    assert not valid_effective_subclasses(joined_row)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_id", "CHEMBL1250372"),
        ("target_id", None),
        ("taxonomy_id", 9606),
        ("taxonomy_id", None),
        ("uniprot_accession", "P11111"),
        ("target_class_profile_sha256", "borrowed"),
        ("decision_status", "resolved"),
    ],
)
def test_gold_alias_cannot_borrow_the_record(compact_row, field, value):
    changed = {**compact_row, field: value}
    assert not reviewed_projected_accession_alias(changed)
    assert not valid_projected_effective_subclasses(changed)


def test_missing_uniprot_link_cannot_activate_alias(compact_row):
    compact_row["uniprot_accession"] = None
    assert not reviewed_projected_accession_alias(compact_row)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_hash", None),
        ("source_hash", "b" * 64),
        ("accession", "P11111"),
        ("taxonomy_id", "9606"),
        ("primary_component_id", "5230"),
        ("target_id", "CHEMBL1250372"),
        ("component_bound", True),
        ("groups", [3]),
        ("raw", '["2.7.1.-"]'),
    ],
)
@pytest.mark.parametrize("raw", [False, True])
def test_alias_requires_exact_native_observations_and_no_donor_credit(
    request, raw, field, value
):
    row = request.getfixturevalue("joined_row" if raw else "compact_row")
    ec = json.loads(row["ec_evidence"])
    subclass = json.loads(row["target_subclass_evidence"])
    ec["sources"][1][field] = value
    subclass["ec_sources"] = ec["sources"]
    row.update(
        ec_evidence=serialize_json_canonical(ec),
        target_subclass_evidence=serialize_json_canonical(subclass),
    )
    assert not reviewed_projected_accession_alias(row)
    validate = (
        valid_effective_subclasses if raw else valid_projected_effective_subclasses
    )
    assert not validate(row)


def test_candidate_replay_accepts_the_alias_without_altering_projection(joined_row):
    fields = target_classification_fields_for_version("3.7.0")
    accepted = {key: joined_row.get(key) for key in fields}
    complete = {**accepted, **joined_row}
    assert valid_effective_subclasses(complete, accepted=accepted)
    complete["chembl.target.target_xref_uniprot_ids"] = "P25805"
    assert not valid_effective_subclasses(complete, accepted=accepted)


def test_v40_reprojects_only_the_exact_reviewed_joined_and_compact_alias(
    joined_row, compact_row
):
    """The V4 projection may reuse the same verified component, never donor credit."""
    version = EFFECTIVE_SUBCLASS_V4_VERSION
    projection = project_effective_subclass(joined_row, projection_version=version)
    assert projection["effective_subclasses"] == '["Hydrolase"]'
    joined = {**joined_row, **projection}
    compact = {**compact_row, **projection}
    assert valid_effective_subclasses(joined, projection_version=version)
    assert valid_projected_effective_subclasses(compact, projection_version=version)
    assert not valid_effective_subclasses(
        {**joined, "chembl.target.target_xref_uniprot_ids": "P25805"},
        projection_version=version,
    )
    for row, validator in (
        (joined, valid_effective_subclasses),
        (compact, valid_projected_effective_subclasses),
    ):
        ec = json.loads(row["ec_evidence"])
        evidence = json.loads(row["target_subclass_evidence"])
        assert ec["sources"][1]["component_bound"] is False
        assert ec["sources"][1]["groups"] == []
        ec["sources"][1].update(component_bound=True, groups=[3])
        evidence["ec_sources"] = ec["sources"]
        changed = {
            **row,
            "ec_evidence": serialize_json_canonical(ec),
            "target_subclass_evidence": serialize_json_canonical(evidence),
        }
        assert not reviewed_projected_accession_alias(changed)
        assert not validator(changed, projection_version=version)
