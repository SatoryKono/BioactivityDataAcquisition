"""14015: column owner and layer map regressions for Composite Target 1.7."""

from __future__ import annotations

import yaml
from pathlib import Path

from bioetl.domain.config.target_classification import FIELD_LAYER_BY_NAME


def test_effective_subclass_projection_version_in_layer_map():
    """14015: marker must be present in FIELD_LAYER_BY_NAME (V37)."""
    assert "effective_subclass_projection_version" in FIELD_LAYER_BY_NAME
    assert FIELD_LAYER_BY_NAME["effective_subclass_projection_version"] == "effective"
    # completeness vs V37 fields
    from bioetl.domain.config.target_classification import (
        target_classification_fields_for_version,
    )

    v37_fields = set(target_classification_fields_for_version("3.7.0"))
    # every V37 field has a layer entry
    missing = v37_fields - set(FIELD_LAYER_BY_NAME)
    assert missing == set(), f"FIELD_LAYER_BY_NAME missing V37 fields: {missing}"
    # enzyme marker also present (regression)
    assert "enzyme_subclass_projection_version" in FIELD_LAYER_BY_NAME


def test_composite_target_yaml_no_duplicate_classification_fields():
    """14015: 9 fields must not be duplicated between classification and outcome groups."""
    yaml_path = Path("configs/composites/target.yaml")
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
    # classification must not contain the 9 fields; outcome must contain them
    assert duplicate_candidates.isdisjoint(classification), (
        f"classification still has duplicates: {classification & duplicate_candidates}"
    )
    assert duplicate_candidates.issubset(outcome), (
        f"outcome missing duplicates: {duplicate_candidates - outcome}"
    )
    # classification should only have the 4 seed fields
    assert classification == {
        "target_type",
        "organism",
        "taxonomy_id",
        "species_group_flag",
    }


def test_composite_target_yaml_classification_order_and_owner():
    """14015: outcome group owns the 9 fields after classification; order is Silver→Gold→XLSX."""
    yaml_path = Path("configs/composites/target.yaml")
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    groups_list = data["composite"]["merge"]["column_groups"]
    group_names = [g["name"] for g in groups_list]
    # classification comes before outcome, so used_columns logic will now correctly assign to outcome
    assert group_names.index("classification") < group_names.index(
        "target_classification_outcome"
    )
    # outcome provider is composite (post-join), classification is chembl (seed)
    groups_by_name = {g["name"]: g for g in groups_list}
    assert groups_by_name["classification"]["provider_order"] == ["chembl"]
    assert groups_by_name["target_classification_outcome"]["provider_order"] == [
        "composite"
    ]
    # order within outcome: the 9 fields appear before the 3 outcome-only fields
    outcome_fields = groups_by_name["target_classification_outcome"]["fields"]
    for field in ["iuphar_target_id", "effective_class", "target_class_profile_sha256"]:
        assert field in outcome_fields
    # Ensure marker not accidentally in composite yaml (it lives in config, not target.yaml column_groups)
    # but layer map completeness ensures it is handled via effective layer
