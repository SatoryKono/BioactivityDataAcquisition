"""Transformer and summary keep role identity through flatten and fold."""

from __future__ import annotations

import pytest

import json

from bioetl.application.core.dict_transformers import extract_list_field
from bioetl.application.pipelines.chembl.target_helpers import ComponentHelper
from bioetl.application.pipelines.chembl.target_protein_classification_summary import (
    summarize_target_protein_classification_role_links,
    summarize_target_protein_classification_rows,
)
from bioetl.application.pipelines.chembl.target_transformer import TargetTransformer
from bioetl.domain.normalization.target_component_roles import ROLE_VOCABULARY_VERSION
from tests.helpers.transformer_dependencies import build_test_transformer_dependencies
from tests.unit.application.composite.test_target_protein_classification_summary import (
    _mapping,
)

pytestmark = pytest.mark.unit


def test_flatten_drops_empty_description_but_role_bind_keeps_original_object() -> None:
    components = [
        {
            "accession": "P11111",
            "component_id": 11,
            "component_type": "PROTEIN",
            "relationship": "PROTEIN SUBUNIT",
            "component_description": "First subunit",
            "tax_id": 9606,
        },
        {
            "accession": "P22222",
            "component_id": 22,
            "component_type": "PROTEIN",
            "relationship": "PROTEIN SUBUNIT",
            "component_description": None,
            "tax_id": 9606,
        },
    ]
    flattened = ComponentHelper.flatten_target_components(
        components, extract_list_field
    )
    assert flattened["component_descriptions"] == ["First subunit"]
    subjects = ComponentHelper.bind_original_component_subjects(
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "target_components": components,
        },
        version=ROLE_VOCABULARY_VERSION,
    )
    assert [subject.component_id for subject in subjects] == ["11"]
    assert subjects[0].form == "First subunit"


def test_summary_keeps_role_links_when_two_components_share_leaf_id() -> None:
    rows = [
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 11,
            "leaf_id": 50,
            "l1_id": 1,
            "l1_name": "Enzyme",
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "catalytic_subunit",
            "references": ["PMID:C1"],
            "classification_status": "resolved",
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 11,
            "leaf_id": 50,
            "l1_id": 1,
            "l1_name": "Enzyme",
            "accession": "P11111",
            "taxon": "9606",
            "form": "First subunit",
            "role_id": "ligand_binding_subunit",
            "references": ["PMID:L1"],
            "classification_status": "resolved",
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "component_id": 22,
            "leaf_id": 50,
            "l1_id": 1,
            "l1_name": "Enzyme",
            "accession": "P22222",
            "taxon": "9606",
            "form": "Second subunit",
            "role_id": "regulatory_subunit",
            "references": ["PMID:R2"],
            "classification_status": "resolved",
        },
        {
            "target_id": "CHEMBL_COMPLEX",
            "target_type": "PROTEIN COMPLEX",
            "taxonomy_id": 9606,
            "complex_id": "CHEMBL_COMPLEX",
            "subject_type": "complex",
            "component_id": 11,
            "leaf_id": 50,
            "l1_id": 1,
            "l1_name": "Enzyme",
            "role_id": "scaffold",
            "references": ["PMID:CX"],
            "classification_status": "resolved",
        },
    ]
    before = summarize_target_protein_classification_role_links(rows)
    summary = summarize_target_protein_classification_rows(
        "CHEMBL_COMPLEX", rows, _mapping()
    )
    after = summarize_target_protein_classification_role_links(rows)
    assert [item.role_id for item in before] == [
        "scaffold",
        "catalytic_subunit",
        "ligand_binding_subunit",
        "regulatory_subunit",
    ]
    assert [item.assertion_key for item in before] == [
        item.assertion_key for item in after
    ]
    assert summary["protein_classifications"] is not None
    assert "component_role" not in summary


def test_single_protein_transform_keeps_historical_fields() -> None:
    transformer = TargetTransformer(
        provider="chembl", dependencies=build_test_transformer_dependencies()
    )
    components = [
        {
            "accession": "P7",
            "component_id": 7,
            "component_type": "PROTEIN",
            "relationship": "PROTEIN SUBUNIT",
            "component_description": "Full chain",
            "tax_id": 9606,
        }
    ]
    business = transformer._extract_business_data(
        {
            "target_id": "CHEMBL_SINGLE",
            "target_type": "SINGLE PROTEIN",
            "tax_id": 9606,
            "target_components": components,
        },
        "CHEMBL_SINGLE",
    )
    assert business["target_type"] == "SINGLE PROTEIN"
    assert business["primary_component_id"] == 7
    # serialize_json unwraps a one-element component list.
    assert json.loads(str(business["target_components"])) == components[0]
    assert "component_role" not in business
    assert "component_role_assertions" not in business
    assert "role_id" not in business
