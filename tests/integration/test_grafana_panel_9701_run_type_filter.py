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
"""Keep the Incident Workspace run type contract in both shipped profiles."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration

_PROFILES = ("dashboards", "dashboards-adaptive")
_BARE_RUN_TYPE_MATCHER = 'run_type=~"$run_type"'


@pytest.fixture(params=_PROFILES)
def incident(request: pytest.FixtureRequest) -> dict:
    return load_dashboard(Path("grafana", request.param, "bioetl-incident-v1.json"))


def test_panel_9701_queries_use_safe_prometheus_matcher(incident: dict) -> None:
    panel = next(
        panel for panel in get_dashboard_panels(incident) if panel["id"] == 9701
    )
    if panel["type"] == "bioetl-selectorshell-panel":
        targets = panel["options"]["currentView"]["queries"]
    else:
        targets = panel["targets"]

    assert targets
    for target in targets:
        expr = target["expr"]
        assert _BARE_RUN_TYPE_MATCHER in expr
        assert "$run_type:csv" not in expr
        assert "${run_type:csv}" not in expr
        assert "$__all" not in expr
        assert 'run_type=~"All"' not in expr


def test_panel_9701_run_type_is_single_select_with_all(incident: dict) -> None:
    variable = next(
        variable
        for variable in incident["templating"]["list"]
        if variable["name"] == "run_type"
    )

    assert variable["includeAll"] is True
    assert variable["allValue"] == ".*"
    assert variable["multi"] is False
    assert variable["current"]["text"] == "All"
    assert variable["current"]["value"] == "$__all"


def test_panel_9701_copy_matches_controls_menu_variable_placement(
    incident: dict,
) -> None:
    panel = next(
        panel for panel in get_dashboard_panels(incident) if panel["id"] == 9701
    )
    descriptions = [panel["description"]]
    current = (panel.get("options") or {}).get("bioetlCurrentPresentation") or {}
    if current.get("description"):
        descriptions.append(current["description"])
    if panel["type"] == "bioetl-selectorshell-panel":
        nested = ((panel.get("options") or {}).get("currentView") or {}).get(
            "description"
        )
        if nested:
            descriptions.append(nested)

    variables = {
        variable["name"]: variable for variable in incident["templating"]["list"]
    }
    assert variables["workflow"].get("hide", 0) == 0
    assert variables["pipeline"]["hide"] == 3
    assert variables["run_type"]["hide"] == 3

    for description in descriptions:
        lowered = description.lower()
        assert "dashboard controls" in lowered
        assert "top row" not in lowered
        assert "independent of selected run" in lowered
