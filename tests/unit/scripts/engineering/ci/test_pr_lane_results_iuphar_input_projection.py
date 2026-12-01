"""The projection move retains its runtime, export and acceptance guards."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


def test_reference_annotations_selects_its_resolution_tests():
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/reference_annotations.py"], repo_root=root
    )
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_extended_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_exact_scope_reference_resolution.py",
        "tests/unit/iuphar_target_class/test_target_classification_v33_contract.py",
        "tests/unit/iuphar_target_class/test_pipeline.py",
    ]
    assert report["covers_full_suite"] is False


def test_projection_move_selects_real_consumers_without_a_kernel_catch_all():
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/bioetl_input.py"],
        repo_root=root,
    )
    assert set(report["selected"]) == {
        "tests/unit/iuphar_target_class/test_stage0_v2.py",
        "tests/unit/iuphar_target_class/test_integration_acceptance.py",
        "tests/unit/iuphar_target_class/test_extended_identity_inputs.py",
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        "tests/unit/infrastructure/adapters/iuphar/test_classification_evidence_boundaries.py",
    }
    assert report["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["src/iuphar_target_class/unreviewed_projection.py"], repo_root=root
        )


def test_identifier_normalizer_selects_its_contract_tests():
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["src/iuphar_target_class/identifier_normalization.py"], repo_root=root
    )
    assert set(report["selected"]) == {
        "tests/unit/iuphar_target_class/test_extended_identifier_normalization.py",
        "tests/unit/iuphar_target_class/test_extended_identity_inputs.py",
        "tests/unit/iuphar_target_class/test_gene_name_casefold.py",
        "tests/unit/iuphar_target_class/test_hgnc_name_casefold.py",
    }
    assert report["covers_full_suite"] is False
