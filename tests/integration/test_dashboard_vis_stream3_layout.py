# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUnknownArgumentType=false
# pyright: reportUnknownMemberType=false
# pyright: reportUnknownParameterType=false
# pyright: reportUnknownVariableType=false
# pyright: reportAny=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""VIS-20260908 stream-3 layout contracts (#10249, #10250, #10254, #10255, #10256)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    root_panel_geometry,
)
from tests.integration._grafana_test_support import get_dashboard_panels, load_dashboard

pytestmark = pytest.mark.integration

_OVERVIEW = Path("grafana/dashboards/bioetl-overview-v2.json")
_INCIDENT = Path("grafana/dashboards/bioetl-incident-v1.json")
_RUNS = Path("grafana/dashboards/bioetl-run-explorer-v1.json")
_RUNBOOK = (
    "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/"
    "docs/05-operations/runbooks/incident-response.md"
)


def _panel(dashboard: dict, panel_id: int) -> dict:
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == panel_id
    )
    assert isinstance(panel, dict)
    return panel


def _root_ids(dashboard: dict) -> set[object]:
    return {
        panel.get("id")
        for panel in dashboard.get("panels") or []
        if isinstance(panel, dict)
    }


def test_overview_dq_timeline_hides_dotstar_and_in_band_state() -> None:
    dashboard = load_dashboard(_OVERVIEW)
    ids = {p["id"] for p in get_dashboard_panels(dashboard)}
    assert {9018, 9019, 9020}.isdisjoint(ids)
    quality = _panel(dashboard, 9482)
    assert quality["type"] == "canvas"
    # Accepted audit model: canvas empty-state points operators to donor panel 9002.
    assert quality["fieldConfig"]["defaults"]["noValue"] == (
        "No result · inspect source panel 9002"
    )
    target = quality["targets"][0]
    assert target["datasource"]["uid"] == "-- Dashboard --"
    assert target["panelId"] == 9002
    assert target["withTransforms"] is False
    donor = _panel(dashboard, 9002)["targets"][0]
    assert donor["url"].startswith("/ops/observability/selected-run-status?")
    assert "run_id=${run_id}" in donor["url"]


def test_set_range_action_names_run_explorer_handoff() -> None:
    dashboard = load_dashboard(_OVERVIEW)
    panel = _panel(dashboard, 9603)
    blob = str(panel)
    assert "Open Run Explorer" in blob
    assert "${__url_time_range}" in blob
    assert "${run_id:queryparam}" in blob
    assert "Set range to run" not in str(panel.get("links", []))


def test_overview_and_dq_lower_handoffs_are_explicit_links() -> None:
    overview = load_dashboard(_OVERVIEW)
    panel = _panel(overview, 9002)
    links = panel["fieldConfig"]["defaults"]["links"]
    assert {link["title"] for link in links} == {
        "Open Replay Readiness",
        "Open Data Quality",
        "Open Provider Evidence",
    }
    assert all("${__url_time_range}" in link["url"] for link in links)
    assert all("${run_id:queryparam}" in link["url"] for link in links)
    dq = load_dashboard(Path("grafana/dashboards/bioetl-dq-v2.json"))
    nav = _panel(dq, 1000)
    assert "bioetl-control-plane-v1" in nav["options"]["content"]
    assert "<a " in nav["options"]["content"] and "href=" in nav["options"]["content"]


def test_incident_current_alerts_share_first_window_with_runbook() -> None:
    """#10254 I1: active alerts + runbook on the first Incident screen."""
    dashboard = load_dashboard(_INCIDENT)
    assert 2005 in _root_ids(dashboard)
    alert = _panel(dashboard, 2005)
    suspects = _panel(dashboard, 2010)
    grid = alert.get("gridPos") or {}
    assert int(grid.get("y") or 99) < FIRST_WINDOW_Y
    assert int(grid.get("y") or 0) + int(grid.get("h") or 0) <= FIRST_WINDOW_Y
    expected = root_panel_geometry("canonical")[_INCIDENT.name]
    assert grid == expected[2005]
    assert suspects["gridPos"] == expected[2010]
    assert (suspects.get("options") or {}).get("cellHeight") == "sm"
    links = ((alert.get("fieldConfig") or {}).get("defaults") or {}).get("links") or []
    assert any("runbook" in str(item.get("title", "")).lower() for item in links)
    assert any(_RUNBOOK in str(item.get("url", "")) for item in links)
    # First-window alerts stay bounded to three rows (layout-budgets bind=limit).
    assert alert["transformations"][-1] == {
        "id": "limit",
        "options": {"limitField": 3},
    }
    assert alert["options"]["footer"]["enablePagination"] is False
    row = next(
        panel
        for panel in dashboard.get("panels") or []
        if isinstance(panel, dict) and panel.get("id") == 2020
    )
    nested = {child.get("id") for child in (row.get("panels") or [])}
    assert 2005 not in nested
    assert 2006 in nested
    assert 2007 in nested


def test_run_id_selector_and_recent_runs_do_not_label_uuid_as_count() -> None:
    dashboard = load_dashboard(_RUNS)
    run_id = next(v for v in dashboard["templating"]["list"] if v["name"] == "run_id")
    query = run_id["query"]["infinityQuery"]
    assert {(c["selector"], c["text"]) for c in query["columns"]} == {
        ("text", "__text"),
        ("value", "__value"),
    }
    assert query["source"] == "inline"
    assert query["data"] == "${run_catalog_status:raw}"
    snapshot = next(
        v for v in dashboard["templating"]["list"] if v["name"] == "run_catalog_status"
    )
    url = snapshot["query"]["infinityQuery"]["url"]
    assert "response_shape=options" in url and "dashboard_snapshot=1" in url
    recent = _panel(dashboard, 3010)
    organize = next(
        t["options"] for t in recent["transformations"] if t["id"] == "organize"
    )
    rename = organize["renameByName"]
    assert len(rename) == 10
    assert "Count" not in rename.values()
    assert rename["run_label"] == "Run ID"
    assert rename["status"] == "Overview"
    assert rename["saved_evidence_status"] == "Saved Evidence"
    assert rename["replay_readiness_status"] == "Replay Readiness"
    assert "run_id" in organize["indexByName"]
