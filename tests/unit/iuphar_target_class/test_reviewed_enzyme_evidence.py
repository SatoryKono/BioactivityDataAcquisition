"""Exercise reviewed-enzyme snapshots and the row-to-form binding independently."""

from __future__ import annotations

import json
from hashlib import sha256

import pytest

from iuphar_target_class import reviewed_enzyme_evidence as review
from iuphar_target_class.enzyme_subclasses import (
    reviewed_enzyme_class,
    verified_multifunctional_form,
)

pytestmark = pytest.mark.unit

_NAME = "Uridine 5'-monophosphate synthase"
_CODES = ("2.4.2.10", "4.1.1.23")
_SEQUENCE = "A" * 480
_EVIDENCE = {"code": "ECO:0000269", "source": {"name": "PubMed"}}


def _synthetic_documents():
    component = {
        "component_id": 3516,
        "component_type": "PROTEIN",
        "component_description": _NAME,
        "accession": "P11172",
        "relationship": "SINGLE PROTEIN",
        "target_component_synonyms": [
            {"syn_type": "EC_NUMBER", "component_synonym": code} for code in _CODES
        ],
    }
    return {
        "chembl-release.json": {"chembl_db_version": "ChEMBL_37"},
        "chembl-target-5216.json": {
            "target_chembl_id": "CHEMBL5216",
            "target_type": "SINGLE PROTEIN",
            "tax_id": 9606,
            "pref_name": _NAME,
            "target_components": [component],
        },
        "chembl-component-3516.json": {
            **component,
            "description": _NAME,
            "tax_id": 9606,
            "targets": [{"target_chembl_id": "CHEMBL5216"}],
            "sequence": _SEQUENCE,
            "protein_classifications": [{"protein_classification_id": 1}],
        },
        "chembl-protein-class-1.json": {
            "protein_class_id": 1,
            "class_level": 1,
            "parent_id": 0,
            "replaced_by": None,
            "pref_name": "Enzyme",
        },
        "P11172.ebi.json": {
            "accession": "P11172",
            "organism": {"taxonomy": 9606},
            "info": {"type": "Swiss-Prot", "version": 249},
            "sequence": {"length": 480, "sequence": _SEQUENCE},
            "comments": [
                {
                    "type": "CATALYTIC_ACTIVITY",
                    "reaction": {"ecNumber": code, "evidences": [_EVIDENCE]},
                }
                for code in _CODES
            ],
        },
    }


@pytest.fixture
def pin_synthetic(monkeypatch):
    """Pin fixture bytes for semantic controls only, independent of real provider pins."""

    def pin(documents):
        blobs = {
            name: json.dumps(record).encode() for name, record in documents.items()
        }
        blobs["pmid-8631878.xml"] = (
            b"<article><PMID>8631878</PMID>"
            b"<abstract>native UMP synthase 2.4.2.10 and 4.1.1.23</abstract></article>"
        )
        monkeypatch.setattr(
            review,
            "_SOURCE_SHA256",
            {name: sha256(blob).hexdigest() for name, blob in blobs.items()},
        )
        monkeypatch.setattr(
            review, "_SEQUENCE_SHA256", sha256(_SEQUENCE.encode()).hexdigest()
        )
        return blobs

    return pin


def _business():
    chembl = {
        "target_id": "CHEMBL5216",
        "taxonomy_id": 9606,
        "primary_component_id": 3516,
        "accession": "P11172",
        "bound": True,
        "raw": _CODES,
    }
    return {
        **chembl,
        "target_type": "SINGLE PROTEIN",
        "pref_name": _NAME,
        "ec_component_form": _NAME,
        "target_catalytic_axis_version": "1.0.0",
        "component_accessions": ["P11172"],
        "target_components": _synthetic_documents()["chembl-target-5216.json"][
            "target_components"
        ],
        "target_ec_sources_v1": {"chembl": chembl},
        "ec_component_codes": _CODES,
    }


def test_two_proofs_are_independent_and_missing_sources_stay_missing(pin_synthetic):
    documents = _synthetic_documents()
    blobs = pin_synthetic(documents)
    assert not review.verify_reviewed_enzyme_sources({}).class_verified
    good = review.verify_reviewed_enzyme_sources(blobs)
    assert good.class_verified and good.form_verified
    assert dict(good.source_hashes) == {
        name: sha256(blob).hexdigest() for name, blob in blobs.items()
    }
    mutated = {**blobs, "P11172.ebi.json": blobs["P11172.ebi.json"] + b" "}
    proof = review.verify_reviewed_enzyme_sources(mutated)
    assert proof.class_verified and not proof.form_verified
    assert proof.form_reason == "reviewed_source_sha256_mismatch"

    blobs.pop("chembl-protein-class-1.json")
    proof = review.verify_reviewed_enzyme_sources(blobs)
    assert not proof.class_verified and proof.form_verified
    assert proof.class_reason == "missing_reviewed_source"


@pytest.mark.parametrize(
    ("file", "field", "value", "reason"),
    [
        (
            "P11172.ebi.json",
            "info",
            {"type": "Swiss-Prot"},
            "reviewed_catalytic_form_mismatch",
        ),
        ("P11172.ebi.json", "sequence", {}, "reviewed_catalytic_form_mismatch"),
        ("P11172.ebi.json", "comments", [], "reviewed_catalytic_form_mismatch"),
        (
            "chembl-protein-class-1.json",
            "pref_name",
            "Other",
            "reviewed_chembl_class_mismatch",
        ),
        (
            "chembl-target-5216.json",
            "tax_id",
            9544,
            "reviewed_source_identity_mismatch",
        ),
        (
            "chembl-release.json",
            "chembl_db_version",
            "ChEMBL_36",
            "reviewed_source_identity_mismatch",
        ),
    ],
)
def test_names_and_fresh_hashes_do_not_substitute_for_source_semantics(
    pin_synthetic, file, field, value, reason
):
    documents = _synthetic_documents()
    documents[file][field] = value
    proof = review.verify_reviewed_enzyme_sources(pin_synthetic(documents))
    assert reason in (proof.class_reason, proof.form_reason)


def test_strict_row_binding_requires_active_form_and_exact_codes(pin_synthetic):
    proof = review.verify_reviewed_enzyme_sources(pin_synthetic(_synthetic_documents()))
    business = _business()
    assert reviewed_enzyme_class(business, proof)
    assert verified_multifunctional_form(business, proof)
    assert not verified_multifunctional_form(
        business, review.verify_reviewed_enzyme_sources({})
    )

    for patch in (
        {"target_id": "CHEMBL1"},
        {"taxonomy_id": 9544},
        {"primary_component_id": 3517},
        {"component_accessions": ["P11172-2"]},
        {"ec_component_form": "Uridine fragment"},
        {"ec_component_sequence": "A" * 200},
        {"chembl_release": "ChEMBL_36"},
        {"uniprot_entry_version": 248},
        {"ec_component_codes": ("2.4.2.10", "4.1.1.24")},
        {"ec_component_codes": ("2.4.2.10", "2.4.2.11")},
    ):
        assert not verified_multifunctional_form({**business, **patch}, proof)


def test_same_top_level_codes_are_not_same_form_activity(pin_synthetic):
    proof = review.verify_reviewed_enzyme_sources(pin_synthetic(_synthetic_documents()))
    business = _business()
    chembl = business["target_ec_sources_v1"]["chembl"]
    uniprot = {**chembl, "raw": _CODES}
    business["target_ec_sources_v1"]["uniprot"] = uniprot
    assert verified_multifunctional_form(business, proof)

    uniprot.update(raw=("2.7.11.22", "4.2.1.1"))
    assert reviewed_enzyme_class(business, proof)
    assert not verified_multifunctional_form(business, proof)

    uniprot.update(raw=_CODES, primary_component_id=3517)
    assert not verified_multifunctional_form(business, proof)

    uniprot.update(primary_component_id=3516, entry_version=248)
    assert not verified_multifunctional_form(business, proof)

    uniprot.update(entry_version=249)
    chembl.update(release="ChEMBL_36")
    assert not reviewed_enzyme_class(business, proof)
    assert not verified_multifunctional_form(business, proof)
