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
"""Integration tests for Grafana dashboard first-screen responsibility."""

from pathlib import Path

import pytest
import yaml

from tests.integration._dashboard_layout_budgets import FIRST_WINDOW_Y
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
)

pytestmark = pytest.mark.integration


def test_critical_panels_on_first_screen():
    """Critical panels (status, current cause, first action) should be on first screen."""
    # Define critical panel patterns that should be on first screen
    critical_titles = {
        "System Status",
        "Runtime Status",
        "Runtime Blockers",
        "Current Status",
        "Current Cause",
        "First Action",
    }
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            title = panel.get("title", "")
            # Check if this is a critical panel
            if title in critical_titles:
                grid_pos = panel.get("gridPos", {})
                y = grid_pos.get("y", 0)
                assert y < FIRST_WINDOW_Y, (
                    f"{dashboard_path.name}:{title} should be in the first "
                    f"{FIRST_WINDOW_Y} rows, got y={y}"
                )


def test_primary_evidence_panels_stay_on_the_first_screen() -> None:
    """#14704: answer panels remain discoverable on the first window."""
    gates = yaml.safe_load(
        Path(
            "docs/03-guides/dashboards/contracts/requirement-gates.yaml"
        ).read_text(encoding="utf-8")
    )
    questions = gates["operator_question"]
    for profile in ("dashboards", "dashboards-adaptive"):
        for name, spec in questions.items():
            dashboard = load_dashboard(Path("grafana") / profile / name)
            panels = {panel["id"]: panel for panel in get_dashboard_panels(dashboard)}
            for panel_id in spec["answer_ids"]:
                panel = panels.get(panel_id)
                assert panel is not None, f"{profile}/{name} missing answer {panel_id}"
                y = panel.get("gridPos", {}).get("y", 0)
                assert y < FIRST_WINDOW_Y, (
                    f"{profile}/{name}:{panel_id} left the first window at y={y}"
                )
