"""Bounded security and resource-review impact routes retain exact owners."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import (
    affected_pytest_targets,
    build_shadow_compare,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "audit", ["003", "003_extraction", "004", "004_tip", "005", "006", "007"]
)
def test_security_inventory_reviews_route_to_source_qualification_tests(audit):
    root = Path(__file__).resolve().parents[5]
    path = (
        f"configs/quality/external_resource_inventory_security_aud{audit}_review.json"
    )
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/architecture/test_external_resource_inventory_catalog.py"
        in json.dumps(report)
    )
    assert (
        "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py"
        in json.dumps(report)
    )


@pytest.mark.parametrize(
    "review",
    [
        "configs/quality/external_resource_inventory_pr13835_review.json",
        "configs/quality/external_resource_inventory_15174_catalog_review.json",
        "configs/quality/external_resource_inventory_15174_main_review.json",
        "configs/quality/external_resource_inventory_pr15181_singleflight_review.json",
        "configs/quality/external_resource_inventory_pr15196_core_followup_review.json",
        "configs/quality/external_resource_inventory_pr15228_architecture_review.json",
        "configs/quality/external_resource_inventory_15239_review.json",
        "configs/quality/external_resource_inventory_15242_review.json",
        "configs/quality/external_resource_inventory_15251_review.json",
        "configs/quality/external_resource_inventory_15252_review.json",
        "configs/quality/external_resource_inventory_15159_prep_review.json",
        "configs/quality/external_resource_inventory_15174_browser_freshness_review.json",
        "configs/quality/external_resource_inventory_pr13951_review.json",
        "configs/quality/external_resource_inventory_pr13952_review.json",
        "configs/quality/external_resource_inventory_pr13953_review.json",
        "configs/quality/external_resource_inventory_pr13954_review.json",
        "configs/quality/external_resource_inventory_pr14101_review.json",
        "configs/quality/external_resource_inventory_pr14235_review.json",
        "configs/quality/external_resource_inventory_pr13571_review.json",
        "configs/quality/external_resource_inventory_pr13587_review.json",
        "configs/quality/external_resource_inventory_pr13690_review.json",
        "configs/quality/external_resource_inventory_pr13502_review.json",
        "configs/quality/external_resource_inventory_pr13168_review.json",
        "configs/quality/external_resource_inventory_pr13166_legacy_receipt_review.json",
        "configs/quality/external_resource_inventory_pr13555_review.json",
        "configs/quality/external-resource-requalification-pr13626.json",
        "configs/quality/external-resource-requalification-pr13643.json",
        "configs/quality/external-resource-requalification-pr14222.json",
        "configs/quality/external-resource-requalification-pr14568.json",
        "configs/quality/external-resource-requalification-pr14695.json",
        "configs/quality/external-resource-requalification-pr14721.json",
        "configs/quality/external-resource-requalification-pr14706.json",
        "configs/quality/external-resource-requalification-pr14718.json",
        "configs/quality/external-resource-requalification-pr14718-parent-matrix.json",
        "configs/quality/external-resource-requalification-pr14718-sim114.json",
        "configs/quality/external-resource-requalification-pr14718-typed-review.json",
        "configs/quality/external-resource-requalification-pr14718-main-14693.json",
        "configs/quality/external-resource-requalification-pr14724.json",
        "configs/quality/external_resource_inventory_pr14728_review.json",
        "configs/quality/external-resource-requalification-pr14730.json",
        "configs/quality/external-resource-requalification-pr14753.json",
        "configs/quality/external-resource-requalification-pr15058.json",
        "configs/quality/external-resource-requalification-pr15107.json",
        "configs/quality/external-resource-requalification-pr15162.json",
        "configs/quality/external-resource-requalification-15199-main-sync.json",
        "configs/quality/external-resource-requalification-15159-v40-silver-identity.json",
        "configs/quality/external-resource-requalification-15159-v40-silver-canonical-identity.json",
        "configs/quality/external-resource-requalification-15159-v40-silver-rf117.json",
        "configs/quality/external-resource-requalification-15159-v40-silver-main-sync.json",
        "configs/quality/external-resource-requalification-15210-xenon.json",
        "configs/quality/external-resource-requalification-15158-ai-v1.json",
        "configs/quality/external-resource-requalification-15158-rf113-scope-v1.json",
        "configs/quality/external-resource-requalification-15158-rf113-reserve-v1.json",
        "configs/quality/external-resource-requalification-15158-rf113-reserve-main-sync.json",
        "configs/quality/external-resource-requalification-15158-rf113-reserve-format.json",
        "configs/quality/external-resource-requalification-15158-ai-scope-main-rebind.json",
        "configs/quality/external-resource-requalification-15158-ai-scope-main-sync.json",
        "configs/quality/external-resource-requalification-15199-rf117-final.json",
        "configs/quality/external_resource_inventory_issue14566_review.json",
        "configs/quality/external_resource_inventory_15503_review.json",
        "configs/quality/external_resource_inventory_15443_browse_review.json",
        "configs/quality/external_resource_inventory_15444_chain_review.json",
        "configs/quality/external_resource_inventory_15449_selected_review.json",
    ],
)
def test_resource_review_keeps_bounded_source_qualification_routes(review: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [review],
        repo_root=root,
    )
    assert {
        "tests/architecture/test_external_resource_inventory_catalog.py",
        "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
    } <= set(report["selected"])
    assert report["covers_full_suite"] is False
    assert report["activation"] == "not_applied"
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare(
            ["configs/quality/external_resource_inventory_pr13168_unreviewed.json"],
            repo_root=root,
        )


def test_parent_fragment_bundle_routes_to_validation_tests() -> None:
    root = Path(__file__).resolve().parents[5]
    bundle = root / "configs/reference/parent_fragments"
    paths = sorted(
        path.relative_to(root).as_posix()
        for path in bundle.rglob("*")
        if path.is_file()
    )
    assert paths
    report = build_shadow_compare(paths, repo_root=root)
    assert {
        "tests/architecture/test_config_validation_surface.py",
        "tests/unit/domain/normalization/test_parent_fragments.py",
        "tests/unit/infrastructure/config/test_parent_fragment_loader.py",
    } <= set(report["selected"])
    assert report["covers_full_suite"] is False


def test_hook_qualification_inputs_have_bounded_shadow_routes() -> None:
    root = Path(__file__).resolve().parents[5]
    expected = {
        ".gitattributes": {
            "tests/unit/scripts/repo/test_hook_receipts.py",
            "tests/architecture/test_config_discrepancy_report_drift.py",
            "tests/architecture/test_tech_debt_issues_5847_5852_closeout.py",
        },
        "configs/quality/external_resource_inventory_pr13133_platform_narrowing_review.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        },
        "configs/quality/external_resource_inventory_pr13133_main_66ef9357_review.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        },
        "configs/quality/external_resource_inventory_pr13133_main_c41cd6_review.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        },
        "configs/quality/external_resource_inventory_iuphar_rf003_review.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        },
        "configs/quality/external_resource_inventory_pr13133_accepted_main_review.json": {
            "tests/architecture/test_external_resource_inventory_catalog.py",
            "tests/unit/scripts/engineering/qa/test_requalify_external_resource_inventory.py",
        },
    }
    for path, owning_tests in expected.items():
        report = build_shadow_compare([path], repo_root=root)
        assert owning_tests <= set(report["selected"]), path
        assert report["covers_full_suite"] is False
    for unknown in (
        ".gitattributes.unreviewed",
        "configs/quality/external_resource_inventory_pr99999_unreviewed_review.json",
        "configs/quality/external_resource_inventory_pr13133_main_unreviewed_review.json",
    ):
        with pytest.raises(ValueError, match="unmapped paths"):
            build_shadow_compare([unknown], repo_root=root)


def test_branch_hygiene_runbook_routes_only_to_owned_checks():
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        ["docs/05-operations/runbooks/branch-hygiene-wave.md"], repo_root=root
    )
    assert "tests/unit/scripts/repo/test_branch_hygiene.py" in json.dumps(report)
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare(
            ["docs/05-operations/runbooks/branch-hygiene-wave-unknown.md"],
            repo_root=root,
        )


@pytest.mark.parametrize(
    "changed",
    [
        ".github/tooling/jscpd/package-lock.json",
        ".github/tooling/jscpd/package.json",
        ".github/tooling/picomatch-backport/BACKPORT.md",
        ".github/tooling/picomatch-backport/picomatch-4.0.8-bioetl.17.tgz",
        ".github/tooling/picomatch-backport/provenance.json",
        ".github/tooling/picomatch-backport/test.cjs",
        "grafana/plugins/bioetl-scenes-app/package-lock.json",
        "grafana/plugins/bioetl-selectorshell-panel/package.json",
    ],
)
def test_security_backport_inputs_select_executable_security_contracts(
    changed: str,
) -> None:
    root = Path(__file__).resolve().parents[5]
    owner = "tests/architecture/test_picomatch_backport.py"
    assert owner in affected_pytest_targets([changed], repo_root=root)
    assert owner in build_shadow_compare([changed], repo_root=root)["selected"]


def test_nyc_yaml_compatibility_routes_only_the_shared_plugin_fixture() -> None:
    root = Path(__file__).resolve().parents[5]
    fixture = ".github/tooling/nyc-yaml-compat.test.cjs"
    owner = "tests/architecture/test_residual_osv_9853.py"
    assert owner in affected_pytest_targets([fixture], repo_root=root)
    report = build_shadow_compare([fixture], repo_root=root)
    assert owner in report["selected"]
    assert report["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([fixture + ".unowned"], repo_root=root)


def test_static_lifecycle_review_routes_to_registry_and_expiry_owners() -> None:
    root = Path(__file__).resolve().parents[5]
    report = "reports/quality/scripts-lifecycle-static-review-20261222.json"
    owners = {
        "tests/architecture/test_scripts_lifecycle_registry.py",
        "tests/architecture/test_scripts_lifecycle_fast_guard.py",
        "tests/unit/scripts/repo/test_check_scripts_inventory_lifecycle.py",
    }
    assert owners <= set(affected_pytest_targets([report], repo_root=root))
    assert owners <= set(build_shadow_compare([report], repo_root=root)["selected"])


def test_lifecycle_review_report_has_specific_impact_owners() -> None:
    root = Path(__file__).resolve().parents[5]
    report = "reports/codex/review_py-audit-bot_20261118_1200_review.md"
    owners = {
        "tests/architecture/test_documentation_cleanup_inventory.py",
        "tests/architecture/test_scripts_lifecycle_registry.py",
        "tests/unit/scripts/qa/test_lifecycle_review_output_destinations.py",
    }
    assert owners <= set(affected_pytest_targets([report], repo_root=root))
    assert owners <= set(build_shadow_compare([report], repo_root=root)["selected"])
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare(["reports/codex/unregistered-review.md"], repo_root=root)


@pytest.mark.parametrize(
    "path",
    [
        "reports/coverage/pr12323-missing-modules-coverage.xml",
        "reports/coverage/pr13591-iuphar-candidate-modules.xml",
        "reports/coverage/runtime-basics-targeted-5795.xml",
        "reports/quality/target-classification-coverage-20261222.xml",
        "reports/quality/target-classification-coverage-20261222.json",
        "reports/quality/target-v40-rollback-coverage-20261222.xml",
        "reports/quality/target-v40-rollback-coverage-20261222.json",
    ],
)
def test_tracked_additive_coverage_xml_routes_to_inventory_freshness(
    path: str,
) -> None:
    root = Path(__file__).resolve().parents[5]
    owners = {
        "tests/architecture/test_module_coverage_inventory_freshness.py",
        "tests/unit/scripts/qa/test_report_module_coverage_inventory.py",
    }
    assert owners <= set(affected_pytest_targets([path], repo_root=root))
    report = build_shadow_compare([path], repo_root=root)
    assert owners <= set(report["selected"])
    assert report["covers_full_suite"] is False
    with pytest.raises(ValueError, match="unmapped"):
        build_shadow_compare(
            ["reports/coverage/untracked-additive-coverage.xml"],
            repo_root=root,
        )


def test_live_cardinality_deployment_receipt_routes_to_owners() -> None:
    root = Path(__file__).resolve().parents[5]
    path = "reports/observability/runtime_cardinality_review_deac-20261222_receipt.json"
    owners = {
        "tests/architecture/test_observability_metric_governance.py",
        "tests/unit/repo_backed/scripts/test_report_observability_metric_inventory_cli.py",
    }
    assert owners <= set(affected_pytest_targets([path], repo_root=root))
    assert owners <= set(build_shadow_compare([path], repo_root=root)["selected"])


@pytest.mark.parametrize(
    "path",
    [
        "configs/reference/iuphar/v37-offline-l2b/profile-offline.template.json",
        "reports/evidence/target-gold-v13/rf004b-replay.json",
    ],
)
def test_l2b_routes_require_candidate_and_vocabulary_tests(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert {
        "tests/unit/infrastructure/adapters/iuphar/test_v37_l2b.py",
        "tests/contract/test_target_other_protein_vocabulary.py",
    } <= set(report["selected"])


@pytest.mark.parametrize(
    "path",
    [
        "docs/plans/14626-RF111-independent-review-plan.md",
        "docs/plans/14634-protocol-A-verification-BLOCKED.md",
        "docs/plans/14657-L3A-fixation-BLOCKED.md",
        "docs/plans/coordination-registry-stream-A-2026-12-20.md",
    ],
)
def test_gold_review_plan_routes(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert {
        "tests/unit/infrastructure/audit/test_gold_v13_audit.py",
        "tests/architecture/test_documentation_cleanup_inventory.py",
    } <= set(report["selected"])
