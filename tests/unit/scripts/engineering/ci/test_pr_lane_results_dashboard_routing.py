"""Focused shadow-compare routing for dashboard docs and shipped JSON."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.engineering.ci.pr_lane_results import (
    affected_pytest_targets,
    build_shadow_compare,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "fixture",
    [
        "dashboard_improvements.test.yml",
        "dashboard_state_followup.test.yml",
        "telemetry_coverage_panel.test.yml",
        "replay_counter_history.test.yml",
    ],
)
def test_monitoring_rule_fixtures_route_to_prometheus_gates(fixture: str) -> None:
    root = Path(__file__).resolve().parents[5]
    changed = f"grafana/prometheus-rules/tests/{fixture}"
    report = build_shadow_compare([changed], repo_root=root)
    assert {
        "tests/integration/test_prometheus_rules_config.py",
        "tests/integration/test_grafana_dashboard_metric_semantics.py",
        "tests/architecture/test_observability_metric_governance.py",
    } <= set(report["selected"])
    assert report["covers_full_suite"] is False


def test_alertmanager_compose_routes_to_docker_runtime_contracts() -> None:
    root = Path(__file__).resolve().parents[5]
    changed = "scripts/ops/runtime/docker/compose/alertmanager.yml"
    report = build_shadow_compare([changed], repo_root=root)
    assert {
        "tests/architecture/test_docker_runtime_contracts.py",
        "tests/integration/test_prometheus_rules_config.py",
    } <= set(report["selected"])
    assert report["covers_full_suite"] is False


def test_dashboard_query_duplicate_allowlist_routes_to_promql_gates() -> None:
    root = Path(__file__).resolve().parents[5]
    changed = "configs/quality/dashboard_query_duplicate_allowlist.yaml"
    owners = {
        "tests/unit/scripts/qa/test_report_dashboard_query_duplicates.py",
        "tests/integration/test_dashboard_qa_check_gates.py",
        "tests/integration/test_grafana_dashboard_promql_reuse.py",
        "tests/integration/test_grafana_dashboard_query_governance.py",
    }
    assert owners <= set(affected_pytest_targets([changed], repo_root=root))
    report = build_shadow_compare([changed], repo_root=root)
    assert owners <= set(report["selected"])
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        (
            "docs/03-guides/dashboard-guide.md",
            "tests/architecture/test_observability_docs_drift.py",
        ),
        (
            "scripts/ops/observability/grafana/render_all_grafana_screenshots.ps1",
            "tests/unit/scripts/ops/observability/test_grafana_render_contract.py",
        ),
    ],
)
def test_dashboard_audit_preflight_surfaces_are_routed(path: str, owner: str) -> None:
    root = Path(__file__).resolve().parents[5]
    preflight = (
        "tests/unit/scripts/ops/observability/test_grafana_dashboard_audit_preflight.py"
    )
    expected = {owner, preflight}
    assert expected <= set(affected_pytest_targets([path], repo_root=root))
    report = build_shadow_compare([path], repo_root=root)
    assert expected <= set(report["selected"])
    assert report["covers_full_suite"] is False


def test_pipeline_failure_runbook_routes_to_alert_contract() -> None:
    root = Path(__file__).resolve().parents[5]
    path = "docs/05-operations/runbooks/pipeline-failure-critical.md"
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/unit/grafana/test_incident_runbook_alert_semantics.py"
        in report["selected"]
    )
    assert "tests/integration/test_prometheus_rules_config.py" in report["selected"]


def test_dashboard_audit_roster_drift_guard_is_selected_for_roster_inputs() -> None:
    """Fragment, shipped dashboards, and the roster generator keep the drift guard."""
    root = Path(__file__).resolve().parents[5]
    owner = "tests/integration/test_dashboard_audit_fragment_roster.py"
    changed = (
        "docs/00-project/ai/prompts/fragments/dashboard-requirements-audit.md",
        "docs/00-project/ai/prompts/library/audit/dashboard.md",
        "docs/00-project/ai/prompts/library/audit/grafana-layout.md",
        "grafana/dashboards/bioetl-incident-v1.json",
        "scripts/engineering/qa/generate_dashboard_audit_roster.py",
    )
    for path in changed:
        report = build_shadow_compare([path], repo_root=root)
        assert owner in report["selected"], path
    assert owner in affected_pytest_targets(
        ["grafana/dashboards/bioetl-incident-v1.json"], repo_root=root
    )


def test_shadow_compare_routes_dashboard_docs_and_json() -> None:
    """Dashboard contracts and shipped JSON select their governing tests."""
    root = Path(__file__).resolve().parents[5]
    changed = [
        "docs/03-guides/dashboards/contracts/selector-contracts.yaml",
        "docs/03-guides/dashboards/selector-architecture.md",
        "docs/03-guides/dashboards/variable-reference.md",
        "grafana/dashboards/bioetl-control-plane-v1.json",
        "grafana/dashboards/bioetl-dq-v2.json",
        "grafana/dashboards/bioetl-incident-v1.json",
        "grafana/dashboards/bioetl-overview-v2.json",
        "grafana/dashboards/bioetl-run-explorer-v1.json",
    ]
    report = build_shadow_compare(changed, repo_root=root)
    assert "tests/architecture/test_documentation_sync.py" in report["selected"]
    assert "tests/architecture/test_dashboard_scenes_contract.py" in report["selected"]
    assert "tests/integration/test_grafana_selector_contract.py" in report["selected"]
    assert (
        "tests/integration/test_dashboard_variable_dependencies.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "configs/quality/promql_max_over_time_counter_policy.yaml",
        "docs/05-operations/runbooks/pipeline-failure-dq.md",
        "docs/03-guides/dashboards/panel-contract-inventory.json",
        "grafana/prometheus-rules/bioetl_observability.yml",
        "grafana/prometheus-rules/bioetl_control_plane_current_status.yml",
        "grafana/prometheus-rules/bioetl_workflow_scope.yml",
        "grafana/prometheus-rules/tests/bioetl_observability.test.yml",
        "grafana/prometheus-rules/tests/inc04_stage_lag_or_preserve.test.yml",
        "grafana/prometheus-rules/tests/workflow_selector_isolation.test.yml",
    ],
)
def test_observability_remediation_paths_have_strict_test_routes(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert "tests/integration/test_prometheus_rules_config.py" in report["selected"]
    assert (
        "tests/architecture/test_observability_metric_governance.py"
        in report["selected"]
    )


@pytest.mark.parametrize(
    "path",
    [
        "docs/03-guides/running-pipelines.md",
        "docs/05-operations/runbooks/bounded-pipeline-smoke.md",
    ],
)
def test_operator_campaign_docs_route_to_campaign_contract(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert (
        "tests/unit/scripts/ops/observability/test_run_report_campaign.py"
        in report["selected"]
    )
    assert (
        "tests/architecture/test_documentation_cleanup_inventory.py"
        in report["selected"]
    )


def test_metric_exceptions_select_inventory_and_lifecycle_checks() -> None:
    """Keep changes to expiring metric entries on the targeted test route."""
    from scripts.engineering.ci.pr_lane_results import build_shadow_compare

    result = build_shadow_compare(
        ["configs/quality/observability_metric_inventory_allowlist.yaml"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert not result["covers_full_suite"]
    assert {
        "tests/architecture/test_observability_metric_governance.py",
        "tests/unit/repo_backed/scripts/test_report_observability_metric_inventory_cli.py",
        "tests/architecture/test_tech_debt_issues_5811_5816_closeout.py",
    } <= set(result["selected"])


def test_terminal_observability_contract_paths_route_to_owning_tests() -> None:
    """Exercise the promotion guard for terminal observability configuration."""
    from scripts.engineering.ci.pr_lane_results import build_shadow_compare

    paths = [
        "configs/quality/observability_coverage_classes.yaml",
        "configs/quality/observability_metric_declarations.yaml",
        "configs/quality/observability_slo_alert_contract.yaml",
        "grafana/prometheus.yml",
        "grafana/prometheus-rules/tests/grafana_runtime_acceptance.test.yml",
    ]
    payload = build_shadow_compare(paths, repo_root=Path(__file__).resolve().parents[5])
    assert payload["covers_full_suite"] is False


@pytest.mark.parametrize(
    ("changed", "owner"),
    [
        (
            "docs/01-requirements/DASHBOARD_REQUIREMENTS.md",
            "tests/integration/test_dashboard_first_window_noscroll.py",
        ),
        (
            "docs/03-guides/dq-configuration.md",
            "tests/architecture/test_documentation_residual_keyword_guards.py",
        ),
        (
            "docs/03-guides/metrics-monitoring.md",
            "tests/architecture/test_observability_docs_drift.py",
        ),
        (
            "docs/04-reference/observability/metrics-catalog.md",
            "tests/architecture/test_observability_docs_drift.py",
        ),
        (
            "docs/04-reference/contracts/observability.md",
            "tests/architecture/test_observability_docs_drift.py",
        ),
        (
            "docs/04-reference/observability/alerting-guide.md",
            "tests/integration/test_prometheus_rules_config.py",
        ),
        (
            "tests/fixtures/golden/observability/prometheus_metric_inventory.json",
            "tests/unit/infrastructure/observability/test_metrics_golden.py",
        ),
        (
            "tests/fixtures/golden/observability/prometheus_counter_registry.json",
            "tests/unit/infrastructure/observability/test_metrics_golden.py",
        ),
        (
            "tests/fixtures/golden/observability/prometheus_histogram_registry.json",
            "tests/unit/infrastructure/observability/test_metrics_golden.py",
        ),
    ],
)
def test_dashboard_audit_inputs_select_real_owners_in_both_modes(changed, owner):
    repo_root = Path(__file__).resolve().parents[5]
    assert owner in affected_pytest_targets([changed], repo_root=repo_root)
    report = build_shadow_compare([changed], repo_root=repo_root)
    assert owner in report["selected"]
    assert not report["covers_full_suite"]


@pytest.mark.parametrize(
    "unknown",
    [
        "docs/03-guides/metrics-monitoring-unknown.md",
        "tests/fixtures/golden/observability/unregistered.json",
    ],
)
def test_unknown_observability_peers_still_fail_closed(unknown):
    repo_root = Path(__file__).resolve().parents[5]
    assert affected_pytest_targets([unknown], repo_root=repo_root) == []
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([unknown], repo_root=repo_root)


@pytest.mark.parametrize(
    "changed",
    [
        "docs/03-guides/dashboards/contracts/design-consistency.yaml",
        "tests/integration/_dashboard_design_consistency.py",
        "docs/01-requirements/DASHBOARD_REQUIREMENTS.md",
    ],
)
def test_design_coherence_contract_routes_to_its_owning_gate(changed):
    """The coherence contract and its owners select the coherence gate."""
    repo_root = Path(__file__).resolve().parents[5]
    owner = "tests/integration/test_dashboard_design_consistency.py"
    assert owner in affected_pytest_targets([changed], repo_root=repo_root), changed
    report = build_shadow_compare([changed], repo_root=repo_root)
    assert owner in report["selected"], changed
    assert not report["covers_full_suite"]


@pytest.mark.parametrize(
    "path",
    [
        "reports/observability/scenes-parity-ledger.json",
        "reports/observability/scenes-parity-ledger.md",
    ],
)
def test_scenes_parity_report_routes_only_the_known_ledger(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    owners = {
        "tests/unit/scripts/qa/test_report_dashboard_scenes_parity.py",
        "tests/architecture/test_dashboard_scenes_contract.py",
    }
    assert set(affected_pytest_targets([path], repo_root=root)) == owners
    assert set(build_shadow_compare([path], repo_root=root)["selected"]) == owners
    with pytest.raises(ValueError, match="unmapped paths"):
        build_shadow_compare([path, path + ".unknown"], repo_root=root)


@pytest.mark.parametrize("profile", ["dashboards", "dashboards-adaptive"])
def test_incident_changes_route_to_telemetry_queries(profile: str) -> None:
    root = Path(__file__).resolve().parents[5]
    changed = [f"grafana/{profile}/bioetl-incident-v1.json"]
    owner = "tests/integration/test_trust_telemetry_coverage.py"
    assert owner in affected_pytest_targets(changed, repo_root=root)
    report = build_shadow_compare(changed, repo_root=root)
    assert owner in report["selected"]
    assert report["covers_full_suite"] is False
