"""Check the observability slice within one complete integration run."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_PATTERNS = (
    "test_*dashboard*.py",
    "test_grafana*.py",
    "test_prometheus_*.py",
    "test_incident_panel_130_*.py",
)
_CONDITIONAL = {
    "test_dashboard_ux_report_freshness.py::test_dashboard_json_changes_require_fresh_ux_report_and_change_note_link": "No grafana/dashboards/*.json changes detected in git diff.",
    "test_grafana_panel_fill_errors.py::test_every_dashboard_panel_fill_has_no_gateway_or_query_error": "Live Grafana panel-fill is opt-in (BIOETL_GRAFANA_PANEL_FILL=true)",
}


def _paths(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for pattern in _PATTERNS
        for path in (root / "tests/integration").glob(pattern)
        if path.is_file()
    }


def pytest_configure(config: pytest.Config) -> None:
    """Register per-session state only for explicit -p runs."""
    config.pluginmanager.register(_Audit(_paths(config.rootpath)))


class _Audit:
    def __init__(self, paths: set[str]) -> None:
        self.paths = paths
        self.expected: set[str] = set()
        self.completed: set[str] = set()
        self.conditional: set[str] = set()
        self.duplicates: set[str] = set()

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        """Record node IDs before -m or another plugin deselects tests."""
        for item in items:
            path = item.nodeid.partition("::")[0]
            if path in self.paths:
                if item.nodeid in self.expected:
                    self.duplicates.add(item.nodeid)
                self.expected.add(item.nodeid)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.nodeid not in self.expected:
            return
        if report.when == "call" and report.passed:
            self.completed.add(report.nodeid)
        elif report.skipped and report.when == "call":
            reason = _CONDITIONAL.get(report.nodeid.removeprefix("tests/integration/"))
            if (
                reason
                and isinstance(report.longrepr, tuple)
                and report.longrepr[2] == f"Skipped: {reason}"
            ):
                self.conditional.add(report.nodeid)

    def missing(self) -> set[str]:
        collected = {node.partition("::")[0] for node in self.expected}
        return (self.paths - collected) | (
            self.expected - self.completed - self.conditional
        )

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if not self.paths or self.missing() or self.duplicates:
            if session.exitstatus == pytest.ExitCode.OK:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(
        self, terminalreporter: pytest.TerminalReporter
    ) -> None:
        rev = os.environ.get("GITHUB_SHA", "local")
        terminalreporter.write_line(
            f"Observability {rev} paths={len(self.paths)} collected={len(self.expected)} "
            f"passed={len(self.completed)} conditional={len(self.conditional)}"
        )
        for label, values in (
            ("conditional skip", self.conditional),
            ("missing pass", self.missing()),
            ("duplicate", self.duplicates),
        ):
            for value in sorted(values)[:20]:
                terminalreporter.write_line(f"Observability {label} {value}")
