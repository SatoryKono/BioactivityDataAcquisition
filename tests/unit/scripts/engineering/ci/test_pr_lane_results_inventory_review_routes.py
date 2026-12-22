"""Keep inventory review snapshots on their bounded impact owners."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import (
    affected_pytest_targets,
    build_shadow_compare,
)

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
OWNERS = {
    "tests/architecture/test_external_resource_inventory_catalog.py",
    "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
}
UNKNOWN = "configs/quality/external_resource_inventory_pr0_unreviewed.json"


def test_issue13285_inventory_decisions_keep_bounded_owners() -> None:
    path = "configs/quality/external_resource_inventory_issue13285_decisions.json"
    selected = affected_pytest_targets([path], repo_root=ROOT)
    assert OWNERS.issubset(selected)
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare([path, UNKNOWN], repo_root=ROOT)


@pytest.mark.parametrize(
    "path",
    [
        "configs/quality/external_resource_inventory_pr13166_review_findings_review.json",
        "configs/quality/external_resource_inventory_pr13166_schema_selection_review.json",
        "configs/quality/external_resource_inventory_pr13166_assembly_ownership_review.json",
        "configs/quality/external_resource_inventory_pr13166_row_lifecycle_review.json",
        "configs/quality/external_resource_inventory_pr13166_replay_preflight_review.json",
        "configs/quality/external_resource_inventory_pr13166_eager_reader_review.json",
        "configs/quality/external_resource_inventory_pr13166_template_lifecycle_review.json",
        "configs/quality/external_resource_inventory_pr13166_workflow_replay_review.json",
        "configs/quality/external_resource_inventory_pr13166_batch_writer_review.json",
        "configs/quality/external_resource_inventory_pr13166_deferred_evidence_scope_review.json",
        "configs/quality/external_resource_inventory_pr13166_runtime_dq_review.json",
        "configs/quality/external_resource_inventory_pr13166_writer_boundaries_review.json",
    ],
)
def test_pr13166_inventory_review_snapshots_keep_bounded_owners(path: str) -> None:
    selected = affected_pytest_targets([path], repo_root=ROOT)
    assert OWNERS.issubset(selected)
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare([path, UNKNOWN], repo_root=ROOT)


@pytest.mark.parametrize(
    "path",
    [
        "configs/quality/external_resource_inventory_issue13518_review.json",
        "configs/quality/external_resource_inventory_pr13649_final_boundary_review.json",
        "configs/quality/external_resource_inventory_issue13520_review.json",
        "configs/quality/external_resource_inventory_issue13770_review.json",
        "configs/quality/external_resource_inventory_pr13608_ex008_review.json",
        "configs/quality/external_resource_inventory_pr13608_ex008_mypy_review.json",
        "configs/quality/external_resource_inventory_pr13609_ex014_review.json",
        "configs/quality/external_resource_inventory_pr13625_ex011_review.json",
        "configs/quality/external_resource_inventory_pr13629_review.json",
        "configs/quality/external_resource_inventory_pr13634_review.json",
        "configs/quality/external_resource_inventory_pr13693_review.json",
        "configs/quality/external_resource_inventory_pr13714_ex002_rematch_review.json",
        "configs/quality/external_resource_inventory_pr13656_review.json",
        "configs/quality/external_resource_inventory_pr13624_review.json",
        "configs/quality/external_resource_inventory_pr13591_coderabbit_review.json",
        "configs/quality/external_resource_inventory_pr13591_ex010_rematch_review.json",
        "configs/quality/external_resource_inventory_pr13606_ex004_review.json",
        "configs/quality/external_resource_inventory_pr13517_ex004_cursor_review.json",
        "configs/quality/external_resource_inventory_pr13642_ex004_rematch_review.json",
        "configs/quality/external_resource_inventory_pr13730_recovery_review.json",
        "configs/quality/external_resource_inventory_pr13730_typecheck_review.json",
        "configs/quality/external_resource_inventory_pr13730_architecture_review.json",
        "configs/quality/external_resource_inventory_pr13713_ex014_rematch_review.json",
        "configs/quality/external_resource_inventory_pr13517_remainder_review.json",
        "configs/quality/external_resource_inventory_pr13687_review.json",
        "configs/quality/external_resource_inventory_pr13702_review.json",
        "configs/quality/external_resource_inventory_pr13606_ex008_merge_review.json",
        "configs/quality/external_resource_inventory_pr13615_ex002_review.json",
        "configs/quality/external_resource_inventory_pr13659_ex002_review.json",
        "configs/quality/external_resource_inventory_pr13571_review.json",
        "configs/quality/external_resource_inventory_pr13587_review.json",
        "configs/quality/external_resource_inventory_pr13506_review.json",
        "configs/quality/external_resource_inventory_pr13554_review.json",
        "configs/quality/external_resource_inventory_pr13507_sync_review.json",
        "configs/quality/external_resource_inventory_pr13346_dq_alias_review.json",
        "configs/quality/external_resource_inventory_pr13342_sync_review.json",
        "configs/quality/external_resource_inventory_pr13398_review.json",
        "configs/quality/external_resource_inventory_pr13400_main_merge_review.json",
        "configs/quality/external-resource-requalification-pr13402.json",
        "configs/quality/external-resource-requalification-pr13402-main-merge.json",
        "configs/quality/external_resource_inventory_pr13414_iuphar_review.json",
        "configs/quality/external_resource_inventory_issue14315_review.json",
        "configs/quality/external_resource_inventory_issue14336_review.json",
        "configs/quality/external_resource_inventory_rf006_shadow_review.json",
        "configs/quality/external_resource_inventory_rf006_stage0_ec_review.json",
        "configs/quality/external_resource_inventory_rf116_15057_review.json",
        "configs/quality/external_resource_inventory_15065_review.json",
        "configs/quality/external_resource_inventory_15080_review.json",
        "configs/quality/external_resource_inventory_rf006_release_review.json",
        "configs/quality/external_resource_inventory_crossref_planner_review.json",
        "configs/quality/external_resource_inventory_issue14417_review.json",
        "configs/quality/external_resource_inventory_issue14416_review.json",
        "configs/quality/external_resource_inventory_issue14414_review.json",
        "configs/quality/external_resource_inventory_issue14413_review.json",
        "configs/quality/external_resource_inventory_pr14509_review.json",
        "configs/quality/external_resource_inventory_pr14513_review.json",
        "configs/quality/external_resource_inventory_pr14567_review.json",
        "configs/quality/external_resource_inventory_issue14535_review.json",
        "configs/quality/external_resource_inventory_issue14584_review.json",
        "configs/quality/external_resource_inventory_issue14584_sync14610_review.json",
        "configs/quality/external_resource_inventory_issue14584_sync14642_review.json",
        "configs/quality/external_resource_inventory_issue14585_review.json",
        "configs/quality/external_resource_inventory_issue15128_review.json",
    ],
)
def test_review_receipts_route_only_to_inventory_owners(path: str) -> None:
    assert set(affected_pytest_targets([path], repo_root=ROOT)) == OWNERS
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare([path, UNKNOWN], repo_root=ROOT)


def test_target_replay_owner_keeps_lock_and_admission_coverage() -> None:
    selected = affected_pytest_targets(
        ["src/bioetl/composition/bootstrap/cli/lock.py"], repo_root=ROOT
    )
    owners = {
        "tests/unit/composition/bootstrap/test_lock_bootstrap.py",
        "tests/unit/composition/test_target_workflow_admission.py",
        "tests/unit/composition/test_target_classification_runtime.py",
    }
    assert all(
        any(
            owner == target or owner.startswith(target.rstrip("/") + "/")
            for target in selected
        )
        for owner in owners
    )


def test_effective_class_policy_keeps_classifier_and_pipeline_owners() -> None:
    path = "src/iuphar_target_class/effective_policy.py"
    owners = {
        "tests/unit/infrastructure/adapters/iuphar/test_target_classification.py",
        "tests/unit/iuphar_target_class/test_pipeline.py",
    }
    assert owners.issubset(affected_pytest_targets([path], repo_root=ROOT))
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        (
            "src/iuphar_target_class/candidate_projection_validation.py",
            "tests/unit/infrastructure/storage/test_target_classification_migration.py",
        ),
        (
            "reports/quality/ex007-candidate-coverage.xml",
            "tests/architecture/test_module_coverage_inventory_freshness.py",
        ),
    ],
)
def test_ex007_files_route_to_their_validation(path: str, owner: str) -> None:
    assert owner in affected_pytest_targets([path], repo_root=ROOT)
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "configs/quality/external_resource_inventory_13886_terminal_review.json",
        "configs/quality/external_resource_inventory_13886_ci_review.json",
        "configs/quality/external_resource_inventory_pr14628_rf113_review.json",
        "configs/quality/external_resource_inventory_pr14729_review.json",
    ],
)
def test_grafana_13886_catalog_reviews_have_bounded_owners(path: str) -> None:
    selected = affected_pytest_targets([path], repo_root=ROOT)
    assert OWNERS.issubset(selected)
    assert build_shadow_compare([path], repo_root=ROOT)["covers_full_suite"] is False
