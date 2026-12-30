"""Regression inventory checks, independent of service availability."""

from types import SimpleNamespace

import pytest
from tests.integration._observability_regression import _Audit, _paths

pytestmark = pytest.mark.unit


def test_discovery_deduplicates_paths_and_keeps_supplementary_suites(tmp_path):
    root = tmp_path / "tests/integration"
    root.mkdir(parents=True)
    names = (
        "test_grafana_dashboard.py",
        "test_dashboard_policy.py",
        "test_grafana_menu.py",
        "test_prometheus_expr.py",
        "test_incident_panel_130_history.py",
    )
    for name in (*names, "test_other.py"):
        (root / name).touch()
    assert _paths(tmp_path) == {"tests/integration/" + name for name in names}


@pytest.mark.parametrize(
    "status",
    ["passed", "missing", "deselected", "skipped", "duplicate", "no paths", "failed"],
)
def test_missing_paths_or_mandatory_calls_block_success(status):
    path = "tests/integration/test_grafana_selector_contract.py"
    audit = _Audit(set() if status == "no paths" else {path})
    item = SimpleNamespace(nodeid=path + "::test_scope")
    if status != "missing":
        audit.pytest_collection_modifyitems(
            [item] * (2 if status == "duplicate" else 1)
        )
    if status not in ("missing", "deselected"):
        audit.pytest_runtest_logreport(
            SimpleNamespace(
                nodeid=item.nodeid,
                when="call",
                passed=status in ("passed", "duplicate"),
                skipped=status == "skipped",
            )
        )
    session = SimpleNamespace(exitstatus=pytest.ExitCode.OK)
    audit.pytest_sessionfinish(session)
    assert (session.exitstatus == pytest.ExitCode.OK) == (status == "passed")


def test_skip_of_live_check_is_conditional_only_for_explicit_opt_out():
    path = "tests/integration/test_grafana_panel_fill_errors.py"
    audit = _Audit({path})
    node = path + "::test_every_dashboard_panel_fill_has_no_gateway_or_query_error"
    audit.pytest_collection_modifyitems([SimpleNamespace(nodeid=node)])
    report = SimpleNamespace(
        nodeid=node,
        when="call",
        passed=False,
        skipped=True,
        longrepr=("file", 70, "Skipped: Grafana unavailable"),
    )
    audit.pytest_runtest_logreport(report)
    assert audit.missing() == {node}
    report.longrepr = (
        "file",
        72,
        "Skipped: Live Grafana panel-fill is opt-in (BIOETL_GRAFANA_PANEL_FILL=true)",
    )
    audit.pytest_runtest_logreport(report)
    assert not audit.missing()
    assert not audit.completed


def test_integration_installs_required_observability_tools_before_pytest():
    from pathlib import Path

    import yaml

    path = Path(__file__).resolve().parents[4] / ".github/workflows/tests.yml"
    steps = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["test-matrix"][
        "steps"
    ]
    run = next(i for i, step in enumerate(steps) if step.get("id") == "run-tests")
    assert "tests.integration._observability_regression" in steps[run]["run"]
    setup = next(
        step for step in steps[:run] if "playwright/cli.js" in step.get("run", "")
    )
    assert setup["if"] == "matrix.test-group.name == 'integration'"
    script = setup["run"]
    assert "npm ci " in script and "install chromium" in script
    assert "check_prometheus_rules import PROMETHEUS_IMAGE" in script
    assert "/bin/promtool" in script
    assert "PROMTOOL=" in script and "$GITHUB_ENV" in script
