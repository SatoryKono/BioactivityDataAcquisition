"""14015: composite target YAML column owner and group order regressions."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_composite_target_yaml_no_duplicate_classification_fields() -> None:
    """14015: 9 fields must not be duplicated between classification and outcome groups."""
    yaml_path = REPO_ROOT / "configs/composites/target.yaml"
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    groups = {
        g["name"]: set(g.get("fields", []))
        for g in data["composite"]["merge"]["column_groups"]
    }
    duplicate_candidates = {
        "iuphar_target_id",
        "iuphar_class",
        "iuphar_match_status",
        "iuphar_annotation_status",
        "local_class",
        "effective_class",
        "effective_source",
        "decision_status",
        "target_class_profile_sha256",
    }
    classification = groups.get("classification", set())
    outcome = groups.get("target_classification_outcome", set())
    assert duplicate_candidates.isdisjoint(classification), (
        f"classification still has duplicates: {classification & duplicate_candidates}"
    )
    assert duplicate_candidates.issubset(outcome), (
        f"outcome missing duplicates: {duplicate_candidates - outcome}"
    )
    assert classification == {
        "target_type",
        "organism",
        "taxonomy_id",
        "species_group_flag",
    }


def test_composite_target_yaml_classification_order_and_owner() -> None:
    """14015: outcome group owns the 9 fields after classification; order is Silver->Gold->XLSX."""
    yaml_path = REPO_ROOT / "configs/composites/target.yaml"
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    groups_list = data["composite"]["merge"]["column_groups"]
    group_names = [g["name"] for g in groups_list]
    assert group_names.index("classification") < group_names.index(
        "target_classification_outcome"
    )
    groups_by_name = {g["name"]: g for g in groups_list}
    assert groups_by_name["classification"]["provider_order"] == ["chembl"]
    assert groups_by_name["target_classification_outcome"]["provider_order"] == [
        "composite"
    ]
    outcome_fields = groups_by_name["target_classification_outcome"]["fields"]
    for field in ["iuphar_target_id", "effective_class", "target_class_profile_sha256"]:
        assert field in outcome_fields
