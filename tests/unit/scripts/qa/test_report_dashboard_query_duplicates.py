# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
from __future__ import annotations

import pytest

from pathlib import Path

from scripts.engineering.qa import __main__ as qa_router
from scripts.engineering.qa.report_dashboard_query_duplicates import (
    QueryUse,
    _render_markdown,
    build_exact_duplicate_groups,
    build_near_duplicate_groups,
    evaluate_governance,
)
from tests.helpers import assert_cli_succeeded, run_main_in_process


pytestmark = pytest.mark.unit


def test_build_exact_duplicate_groups_collects_cross_panel_reuse() -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Monitor: Score",
            target_ref="target[1]",
            expression='sum(metric_a{pipeline=~"$pipeline"})',
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track: Score",
            target_ref="target[1]",
            expression='sum(metric_a{pipeline=~"$pipeline"})',
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track: Other",
            target_ref="target[1]",
            expression="sum(metric_b)",
        ),
    )

    groups = build_exact_duplicate_groups(query_uses)

    assert len(groups) == 1
    assert groups[0].scope == "single_dashboard_multi_panel"
    assert groups[0].dashboards == ("bioetl-dq-v2.json",)
    assert groups[0].panel_refs == (
        "bioetl-dq-v2.json :: Monitor: Score",
        "bioetl-dq-v2.json :: Track: Score",
    )


def test_build_near_duplicate_groups_excludes_single_panel_triplets_by_default() -> (
    None
):
    query_uses = (
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Latency p50/p95/p99",
            target_ref="target[1]",
            expression="histogram_quantile(0.50, sum by (le) (rate(bioetl_latency_bucket[$__rate_interval])))",
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Latency p50/p95/p99",
            target_ref="target[2]",
            expression="histogram_quantile(0.95, sum by (le) (rate(bioetl_latency_bucket[$__rate_interval])))",
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Latency p50/p95/p99",
            target_ref="target[3]",
            expression="histogram_quantile(0.99, sum by (le) (rate(bioetl_latency_bucket[$__rate_interval])))",
        ),
    )

    default_groups = build_near_duplicate_groups(query_uses)
    all_groups = build_near_duplicate_groups(query_uses, include_single_panel=True)

    assert default_groups == ()
    assert len(all_groups) == 1
    assert all_groups[0].scope == "single_panel_multi_target"


def test_build_near_duplicate_groups_surfaces_cross_panel_stage_variants() -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track Bronze",
            target_ref="target[1]",
            expression=(
                "round(sum(increase(bioetl_records_processed_total"
                '{pipeline=~"$pipeline",stage="bronze"}[$__range])) or vector(0))'
            ),
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track Gold",
            target_ref="target[1]",
            expression=(
                "round(sum(increase(bioetl_records_processed_total"
                '{pipeline=~"$pipeline",stage="gold"}[$__range])) or vector(0))'
            ),
        ),
    )

    groups = build_near_duplicate_groups(query_uses)

    assert len(groups) == 1
    assert groups[0].scope == "single_dashboard_multi_panel"
    assert groups[0].metrics == ("bioetl_records_processed_total",)
    assert len(groups[0].distinct_expressions) == 2


def test_build_near_duplicate_groups_ignores_standard_prometheus_metrics() -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-alerts-slo.json",
            panel_title="Firing Alerts / Range",
            target_ref="target[1]",
            expression='sum(ALERTS{alertstate="firing"}) or vector(0)',
        ),
        QueryUse(
            dashboard="bioetl-alerts-slo.json",
            panel_title="Critical/Page Alerts",
            target_ref="target[1]",
            expression=(
                'sum(ALERTS{alertstate="firing",severity=~"critical|page|p0|p1"}) '
                "or vector(0)"
            ),
        ),
        QueryUse(
            dashboard="bioetl-alerts-slo.json",
            panel_title="SLO/SLA Alert Pressure",
            target_ref="target[1]",
            expression=(
                'sum(ALERTS{alertstate="firing",alertname=~".*SLO.*|.*SLA.*|.*Budget.*|.*Burn.*"}) '
                "or vector(0)"
            ),
        ),
    )

    assert build_near_duplicate_groups(query_uses) == ()
    assert build_near_duplicate_groups(query_uses, include_single_panel=True) == ()


def test_render_markdown_includes_exact_and_near_sections() -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Monitor: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Bronze",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="bronze"})',
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Gold",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="gold"})',
        ),
    )

    markdown = _render_markdown(
        exact_duplicates=build_exact_duplicate_groups(query_uses),
        near_duplicates=build_near_duplicate_groups(query_uses),
        include_single_panel=False,
    )

    assert "# Dashboard Query Duplicate Report" in markdown
    assert "## Exact Duplicate Groups" in markdown
    assert "## Near-Duplicate Families" in markdown
    assert "single_dashboard_multi_panel" in markdown


def test_evaluate_governance_allows_reviewed_exact_duplicate(tmp_path: Path) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Monitor: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        """
version: 1
exact_duplicates:
  allowed_groups:
    - id: reviewed
      normalized_expression: sum(metric_a)
      panel_refs:
        - "bioetl-dq-v2.json :: Monitor: Score"
        - "bioetl-dq-v2.json :: Track: Score"
near_duplicates:
  max_count: 0
""",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=build_exact_duplicate_groups(query_uses),
        near_duplicates=(),
        allowlist_path=allowlist,
    )

    assert violations == ()


def test_evaluate_governance_flags_exact_expression_mismatch(
    tmp_path: Path,
) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Monitor: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        """
version: 1
exact_duplicates:
  allowed_groups:
    - id: reviewed
      normalized_expression: sum(metric_b)
      panel_refs:
        - "bioetl-dq-v2.json :: Monitor: Score"
        - "bioetl-dq-v2.json :: Track: Score"
near_duplicates:
  max_count: 0
""",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=build_exact_duplicate_groups(query_uses),
        near_duplicates=(),
        allowlist_path=allowlist,
    )

    assert len(violations) == 1
    assert violations[0].kind == "unreviewed_exact_duplicate"


def test_evaluate_governance_flags_unreviewed_exact_duplicate(tmp_path: Path) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Monitor: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
        QueryUse(
            dashboard="bioetl-dq-v2.json",
            panel_title="Track: Score",
            target_ref="target[1]",
            expression="sum(metric_a)",
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        "version: 1\nnear_duplicates:\n  max_count: 0\n",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=build_exact_duplicate_groups(query_uses),
        near_duplicates=(),
        allowlist_path=allowlist,
    )

    assert len(violations) == 1
    assert violations[0].kind == "unreviewed_exact_duplicate"


def test_evaluate_governance_flags_near_duplicate_budget(tmp_path: Path) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Bronze",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="bronze"})',
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Gold",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="gold"})',
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        "version: 1\nnear_duplicates:\n  max_count: 0\n",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=(),
        near_duplicates=build_near_duplicate_groups(query_uses),
        allowlist_path=allowlist,
    )

    assert len(violations) == 1
    assert violations[0].kind == "near_duplicate_budget_exceeded"


def test_evaluate_governance_requires_declared_near_group_when_reviewed_groups_exist(
    tmp_path: Path,
) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Bronze",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="bronze"})',
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Gold",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="gold"})',
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        "version: 1\nnear_duplicates:\n  max_count: 1\n  reviewed_groups: []\n",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=(),
        near_duplicates=build_near_duplicate_groups(query_uses),
        allowlist_path=allowlist,
    )

    assert len(violations) == 1
    assert violations[0].kind == "unreviewed_near_duplicate"


def test_evaluate_governance_allows_declared_near_group(tmp_path: Path) -> None:
    query_uses = (
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Bronze",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="bronze"})',
        ),
        QueryUse(
            dashboard="bioetl-runtime.json",
            panel_title="Track Gold",
            target_ref="target[1]",
            expression='sum(bioetl_metric_b{stage="gold"})',
        ),
    )
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        """\
version: 1
near_duplicates:
  max_count: 1
  reviewed_groups:
    - id: reviewed
      panel_refs:
        - "bioetl-runtime.json :: Track Bronze"
        - "bioetl-runtime.json :: Track Gold"
""",
        encoding="utf-8",
    )

    violations = evaluate_governance(
        exact_duplicates=(),
        near_duplicates=build_near_duplicate_groups(query_uses),
        allowlist_path=allowlist,
    )

    assert violations == ()


def test_qa_cli_report_dashboard_query_duplicates_help_smoke() -> None:
    spec = qa_router.COMMAND_SPECS["report-dashboard-query-duplicates"]
    assert spec.runner == "module"
    assert spec.target == "scripts.engineering.qa.report_dashboard_query_duplicates"

    result = run_main_in_process(
        qa_router.main,
        "report-dashboard-query-duplicates",
        "--help",
    )

    assert_cli_succeeded(result)
    assert "exact and near-duplicate dashboard PromQL" in result.stdout


def test_qa_cli_report_dashboard_query_duplicates_check_passes_current_allowlist() -> (
    None
):
    result = run_main_in_process(
        qa_router.main,
        "report-dashboard-query-duplicates",
        "--check",
    )

    assert_cli_succeeded(result)


def test_governance_rejects_absent_active_refs_and_ignores_history(
    tmp_path: Path,
) -> None:
    policy = tmp_path / "allowlist.yaml"
    policy.write_text(
        """
near_duplicates:
  reviewed_groups:
    - panel_refs: ["active.json :: Missing", "active.json :: Present"]
  resolved_groups:
    - panel_refs: ["retired.json :: Archived"]
""",
        encoding="utf-8",
    )
    violations = evaluate_governance(
        exact_duplicates=(),
        near_duplicates=(),
        allowlist_path=policy,
        active_panel_refs={"active.json :: Present"},
    )
    assert [(item.kind, item.panel_refs) for item in violations] == [
        ("retired_allowlist_panel", ("active.json :: Missing",))
    ]
