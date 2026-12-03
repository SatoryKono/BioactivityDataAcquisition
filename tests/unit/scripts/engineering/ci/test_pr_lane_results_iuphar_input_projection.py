"""The projection move retains its runtime, export and acceptance guards."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import (
    affected_pytest_targets,
    build_shadow_compare,
)

pytestmark = pytest.mark.unit


def test_iuphar_batch_pipeline_keeps_bounded_owners(tmp_path: Path) -> None:
    owners = [
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        "tests/unit/iuphar_target_class/test_pipeline.py",
        "tests/unit/iuphar_target_class/test_extended_input_isolation.py",
    ]
    matching_owners = [
        "tests/unit/iuphar_target_class/test_gene_name_casefold.py",
        "tests/unit/iuphar_target_class/test_hgnc_name_casefold.py",
    ]
    for name in (*owners, *matching_owners):
        owner = tmp_path / name
        owner.parent.mkdir(parents=True, exist_ok=True)
        owner.write_text("def test_owner():\n    assert True\n", encoding="utf-8")
    for path in (
        "src/iuphar_target_class/effective_policy.py",
        "src/iuphar_target_class/pipeline.py",
        "src/iuphar_target_class/pipeline_io.py",
        "src/iuphar_target_class/pipeline_acceptance.py",
    ):
        report = build_shadow_compare([path], repo_root=tmp_path)
        expected = (
            owners
            if path.endswith("effective_policy.py")
            else [*owners, *matching_owners]
        )
        assert set(report["selected"]) == set(expected)
        assert report["covers_full_suite"] is False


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
        "tests/contract/test_iuphar_extended_contracts.py",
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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "src/iuphar_target_class/acceptance_replay.py",
            {
                "tests/unit/infrastructure/adapters/iuphar/test_exact_scope_bundle.py",
                "tests/unit/iuphar_target_class/test_acceptance_bundle_relations.py",
                "tests/unit/iuphar_target_class/test_acceptance_replay_overlay.py",
                "tests/unit/iuphar_target_class/test_integration_acceptance.py",
                "tests/unit/iuphar_target_class/test_reference_coverage_v2.py",
            },
        ),
        (
            "src/iuphar_target_class/exact_scope_reference.py",
            {
                "tests/unit/infrastructure/adapters/iuphar/test_exact_scope_bundle.py",
                "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
                "tests/unit/iuphar_target_class/test_exact_scope_reference_resolution.py",
                "tests/unit/iuphar_target_class/test_integration_acceptance.py",
            },
        ),
    ],
)
def test_acceptance_replay_and_exact_scope_select_their_owners(
    path: str, expected: set[str]
) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)

    assert set(report["selected"]) == expected
    assert set(affected_pytest_targets([path], repo_root=root)) == expected
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "known",
    [
        "src/iuphar_target_class/acceptance_replay.py",
        "src/iuphar_target_class/exact_scope_reference.py",
    ],
)
def test_acceptance_routes_do_not_admit_unknown_siblings(known: str) -> None:
    root = Path(__file__).resolve().parents[5]
    unknown = "src/iuphar_target_class/unreviewed_acceptance.py"

    with pytest.raises(ValueError, match="unmapped paths.*unreviewed_acceptance"):
        build_shadow_compare([known, unknown], repo_root=root)


@pytest.mark.parametrize(
    ("path", "owners"),
    [
        (
            "configs/quality/external_resource_inventory_ex002_scoped_review.json",
            {
                "tests/architecture/test_external_resource_inventory_catalog.py",
                "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
            },
        ),
        (
            "reports/coverage/ex002-scoped-module-coverage.xml",
            {
                "tests/architecture/test_module_coverage_inventory_freshness.py",
                "tests/unit/scripts/qa/test_report_module_coverage_inventory.py",
            },
        ),
    ],
)
def test_ex002_inventory_evidence_selects_governing_tests(
    path: str, owners: set[str]
) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)

    assert set(report["selected"]) == owners
    assert report["covers_full_suite"] is False


def test_ex002_inventory_routes_do_not_admit_unknown_evidence() -> None:
    root = Path(__file__).resolve().parents[5]
    with pytest.raises(ValueError, match="unmapped paths.*unreviewed-evidence"):
        build_shadow_compare(
            ["reports/coverage/unreviewed-evidence.xml"], repo_root=root
        )
