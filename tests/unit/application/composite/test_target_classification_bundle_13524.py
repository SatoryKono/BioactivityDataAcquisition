"""Composite classification provenance and physical field selection."""

from __future__ import annotations

import json
from types import MappingProxyType

import polars as pl
import pytest
from iuphar_target_class.bioetl_input import project_target_fields

from bioetl.application.composite.helpers.candidate_cascade_features import (
    retain_candidate_features,
)
from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.application.composite.helpers.target_classification_contract import (
    composite_classification_fields,
)
from bioetl.application.composite.helpers.target_classification_decisions import (
    with_source_hash,
)
from bioetl.application.composite.helpers.target_classification_values import (
    source_hashes,
)
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.infrastructure.adapters.iuphar.adapter_inputs import prepare_ec_inputs
from iuphar_target_class.cascade_fallback import Protein
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    composite_classification_fields_for_version,
    composite_classification_row_id,
    composite_classification_run_id,
    target_classification_fields_for_version,
)

from bioetl.domain.normalization.target_effective_subclass import (
    valid_effective_subclasses,
)
from tests.unit.domain.normalization.test_target_reviewed_accession_alias import (
    compact_row as compact_row,
    joined_row as joined_row,
)

pytestmark = pytest.mark.unit


def test_joined_gene_sources_remain_separate_and_scoped() -> None:
    business = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "uniprot.idmapping.uniprot_accession": "P12345",
            "uniprot.protein.accession": "P12345",
            "uniprot.protein.gene_primary": "GENE1",
            "uniprot.idmapping.gene_primary": "GENE2",
            "uniprot.protein.taxonomy_id": 9606,
            "uniprot.idmapping.taxonomy_id": 9606,
            "chembl.target.taxonomy_id": 9606,
        },
        {("uniprot_protein", "P12345"): "a" * 64},
    )["business"]
    identifiers = business["scoped_identifiers"]
    assert [item["raw_token"] for item in identifiers] == ["GENE1", "GENE2"]
    assert [item["origin_group"] for item in identifiers] == [
        "uniprot.protein",
        "uniprot.idmapping",
    ]
    assert all(item["entity_scope"] == "P12345" for item in identifiers)
    assert all(item["species_scope"] == "9606" for item in identifiers)
    assert identifiers[0]["source_content_hash"] == "a" * 64


def test_nullified_and_unjoined_values_are_not_recovered() -> None:
    business = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "uniprot.idmapping.uniprot_accession": "P12345",
            "uniprot.protein.accession": "Q99999",
            "uniprot.protein.gene_primary": "BAD",
            "uniprot.idmapping.gene_primary": None,
            "gene_primary": "COALESCED",
            "iuphar_target_id": "123",
            "iuphar_family_name": "not independent",
        },
        {("uniprot_idmapping", "CHEMBL1"): "b" * 64},
    )["business"]
    assert "scoped_identifiers" not in business
    assert "iuphar_target_id" not in business
    assert "iuphar_family_name" not in business


def test_current_projection_does_not_consume_scoped_gene_names() -> None:
    business = feature_bundle(
        {
            "target_id": "CHEMBL1",
            "uniprot.idmapping.uniprot_accession": "P12345",
            "uniprot.protein.gene_primary": "GENE1",
        },
        {},
    )["business"]
    fields = project_target_fields(business, "9606")
    assert business["scoped_identifiers"][0]["raw_token"] == "GENE1"
    assert fields["gene_symbol"] is None
    assert "gene_name" not in fields
    assert "scoped_identifiers" not in fields
    assert (
        json.loads(fields["source_business_data"])["scoped_identifiers"][0]["raw_token"]
        == "GENE1"
    )


def test_only_validated_activity_retains_the_ec_policy_in_business_data() -> None:
    row = {
        "target_id": "CHEMBL1",
        "chembl.target.target_type": "SINGLE PROTEIN",
        "chembl.target.taxonomy_id": 9606,
        "chembl.target.target_ec_numbers": "1.1.1.1",
        "uniprot.idmapping.uniprot_accession": "P12345",
        "uniprot.protein.accession": "P12345",
        "uniprot.protein.taxonomy_id": 9606,
        "uniprot.protein.protein_ec_numbers": "1.1.1.1",
    }
    validated = feature_bundle(row, {}, target_ec_policy="validated_activity_v1")[
        "business"
    ]
    complete = feature_bundle(row, {}, target_ec_policy="complete_subclass_ec_v1")[
        "business"
    ]
    sources = validated["target_ec_sources_v1"]
    assert sources == complete["target_ec_sources_v1"]
    assert sources["chembl"]["bound"] is True
    assert sources["uniprot"]["bound"] is True
    assert validated["target_ec_policy"] == "validated_activity_v1"
    assert "target_ec_policy" not in complete


def test_composite_selector_is_versioned_and_ids_unchanged() -> None:
    assert (
        composite_classification_fields_for_version("1.1.0")
        == TARGET_CLASSIFICATION_FIELDS
    )
    fields = composite_classification_fields_for_version("1.2.0")
    assert fields == (
        *TARGET_CLASSIFICATION_FIELDS,
        *COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    )
    assert len(fields) == 13
    assert not set(fields) & set(TARGET_CLASSIFICATION_DETAIL_FIELDS)
    with pytest.raises(ValueError, match="unknown composite"):
        composite_classification_fields_for_version("3.3.0")
    assert composite_classification_row_id("CHEMBL1") == "composite.target:CHEMBL1"
    assert (
        composite_classification_run_id("run") == "run.composite-target-classification"
    )


@pytest.mark.parametrize(
    ("gold_version", "target_version", "reason"),
    [
        ("1.4.0", "3.4.0", "requires the target subclass contract 3.4.0"),
        ("1.5.0", "3.5.0", "requires the catalytic contract 3.5.0"),
    ],
)
def test_post_join_rejects_an_older_target_contract_for_gold(
    gold_version: str, target_version: str, reason: str
) -> None:
    assert composite_classification_fields(target_version, gold_version) == (
        target_classification_fields_for_version(target_version)
    )
    with pytest.raises(ValueError) as caught:
        composite_classification_fields("3.2.0", gold_version)
    assert str(caught.value) == f"Composite Gold {gold_version} {reason}"


@pytest.mark.parametrize(
    ("gold_version", "target_version"),
    [("2.0.0", "3.5.0"), ("1.5.0", "4.0.0")],
)
def test_post_join_requires_the_current_gold_and_target_contract_to_be_paired(
    gold_version: str, target_version: str
) -> None:
    assert composite_classification_fields("4.0.0", "2.0.0") == (
        target_classification_fields_for_version("4.0.0")
    )
    with pytest.raises(ValueError) as caught:
        composite_classification_fields(target_version, gold_version)
    assert str(caught.value) == (
        "Composite Gold 2.0.0 and target contract 4.0.0 must be paired"
    )


def test_classified_target_requires_the_original_content_hash() -> None:
    classified = pl.DataFrame(
        {
            "target_classification_owner": [COMPOSITE_CLASSIFICATION_OWNER],
            "content_hash": ["a" * 64],
        }
    )
    with pytest.raises(ValueError, match="classified target row lacks source hash"):
        with_source_hash(classified)


def test_dependency_without_a_business_key_does_not_supply_target_hashes() -> None:
    unkeyed = pl.DataFrame({"content_hash": ["a" * 64]})

    assert source_hashes({"uniprot_protein": unkeyed}) == {}


def test_candidate_premerge_transports_exact_joined_alias_witness(joined_row):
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


@pytest.mark.parametrize("encode", [list, tuple, json.dumps])
def test_frozen_joined_protein_preserves_bound_features(encode):
    business = {
        "target_id": "CHEMBL99999",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "primary_component_id": 17,
        "component_accessions": ["P12345"],
    }
    joined = {
        "uniprot.idmapping.uniprot_accession": "P12345",
        "uniprot.protein.accession": "P12345",
        "uniprot.protein.taxonomy_id": 9606,
        "uniprot.protein.go_terms": encode(
            [{"aspect": "F", "id": "GO:0003723"}, {"aspect": "P", "id": "GO:0000001"}]
        ),
        "uniprot.protein.keywords": encode([{"name": "RNA-binding"}]),
        "uniprot.protein.interpro_xrefs": encode([{"id": "IPR000001"}]),
        "uniprot.protein.pfam_xrefs": encode([{"id": "PF00001"}]),
        "uniprot.protein.foreign": "ignore",
    }
    retain_candidate_features(
        joined, business, {("uniprot_protein", "P12345"): "b" * 64}, {}
    )
    expected = Protein.from_joined(business)
    assert expected is not None and expected.go == ("GO:0003723",)
    assert expected.keywords == {"RNA-binding"}
    assert expected.domains == {"IPR000001", "PF00001"}
    item = TargetClassificationInput("CHEMBL99999", business)
    prepared = prepare_ec_inputs((item,), joined=True)[0].business_data
    value = prepared["candidate_joined_protein"]
    assert isinstance(value, MappingProxyType) and "foreign" not in value
    if encode is not json.dumps:
        assert isinstance(value["go_terms"], tuple)
        assert isinstance(value["go_terms"][0], MappingProxyType)
    with pytest.raises(TypeError):
        value["source_hash"] = "changed"
    assert Protein.from_joined(prepared) == expected
    for field, bad in (
        ("accession", "P11111"),
        ("taxonomy_id", "9999"),
        ("source_hash", ""),
    ):
        wrong = {**business, "candidate_joined_protein": {**value, field: bad}}
        assert (
            Protein.from_joined(TargetClassificationInput("wrong", wrong).business_data)
            is None
        )
    for field, bad in (
        ("primary_component_id", None),
        ("component_accessions", ["P12345", "P11111"]),
    ):
        wrong = {**business, field: bad}
        assert (
            Protein.from_joined(TargetClassificationInput("wrong", wrong).business_data)
            is None
        )
