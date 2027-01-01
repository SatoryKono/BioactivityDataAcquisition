"""Keep Composite Target classification ownership and column order stable."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml

from bioetl.application.composite.column_service import ColumnOrderService
from bioetl.application.composite.helpers.target_composite_lineage import PROTEIN_FIELDS
from bioetl.domain.composite import ColumnGroupConfig, LayerColumnConfig

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
CLASSIFICATION_FIELDS = (
    "iuphar_target_id",
    "iuphar_class",
    "iuphar_match_status",
    "iuphar_annotation_status",
    "local_class",
    "effective_class",
    "effective_source",
    "decision_status",
    "target_class_profile_sha256",
)
TARGET_FIELDS = ("target_type", "organism", "taxonomy_id", "species_group_flag")


def _read_target_groups() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    runtime = yaml.safe_load(
        (REPO_ROOT / "configs/composites/target.yaml").read_text(encoding="utf-8")
    )
    entity = yaml.safe_load(
        (REPO_ROOT / "configs/entities/composite/target.yaml").read_text(
            encoding="utf-8"
        )
    )
    return runtime["composite"]["merge"]["column_groups"], entity["schema"]


def test_composite_target_classification_fields_have_one_ordering_group() -> None:
    runtime_groups, schema = _read_target_groups()
    assert runtime_groups == schema["column_groups"]

    for field in CLASSIFICATION_FIELDS:
        assert [
            group["name"] for group in runtime_groups if field in group["fields"]
        ] == ["classification"]

    outcome = next(
        group
        for group in runtime_groups
        if group["name"] == "target_classification_outcome"
    )
    assert outcome["fields"] == [
        "target_classification_owner",
        "target_classification_completeness",
        "target_classification_absent_features",
    ]


def test_composite_target_layer_filters_keep_v37_classification_order() -> None:
    groups, schema = _read_target_groups()
    orderer = ColumnOrderService(
        MagicMock(), column_groups=[ColumnGroupConfig(**group) for group in groups]
    )
    expected = [
        "chembl.target.target_id",
        *(f"chembl.target.{field}" for field in TARGET_FIELDS),
        *CLASSIFICATION_FIELDS,
        "chembl.target.pref_name",
        "chembl.target.component_ids",
    ]

    for layer in ("silver", "gold"):
        assert (
            orderer.filter_by_layer_config(
                list(reversed(expected)), LayerColumnConfig(**schema[layer])
            )
            == expected
        )


def test_protein_coverage_projection_matches_silver_and_gold_contracts() -> None:
    groups, schema = _read_target_groups()
    selected = {
        "protein_function",
        "disease_pharma",
        "ontology_structure",
        "protein_properties",
    }
    assert selected.issubset(schema["silver"]["include_groups"])
    fields = [
        name
        for group in groups
        if group["name"] in selected
        for name in group["fields"]
    ]
    assert (*fields, "publication_count") == PROTEIN_FIELDS
    snapshot = (
        REPO_ROOT
        / "tests/contract/silver_schemas/snapshots/uniprot_protein_schema.json"
    )
    assert set(PROTEIN_FIELDS).issubset(
        json.loads(snapshot.read_text(encoding="utf-8"))
    )
    for version in ("1.1", "1.7", "2.0"):
        contract = (
            REPO_ROOT
            / f"docs/04-reference/contracts/gold/composite_target_v{version}.json"
        )
        properties = json.loads(contract.read_text(encoding="utf-8"))["properties"]
        assert "uniprot_accession" in properties
        assert set(PROTEIN_FIELDS).isdisjoint(properties)
        assert not any(name.startswith("uniprot.protein.") for name in properties)
