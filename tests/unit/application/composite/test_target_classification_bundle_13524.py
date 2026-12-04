"""Composite classification provenance and physical field selection."""

from __future__ import annotations

import json

import pytest
from iuphar_target_class.bioetl_input import project_target_fields

from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    composite_classification_fields_for_version,
    composite_classification_row_id,
    composite_classification_run_id,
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
