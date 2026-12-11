"""Shared Grafana Provenance readability contract (#7226-#7233)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.integration._dashboard_layout_budgets import ROOT_PANEL_GEOMETRY
from tests.integration._grafana_test_support import panel_base_title

ROOT = Path(__file__).resolve().parents[2]
DASHBOARDS = ROOT / "grafana" / "dashboards"

pytestmark = pytest.mark.integration

_SPECS = {
    "bioetl-control-plane-v1.json": (
        9400,
        "Inspect Scope & Evidence",
        ("${run_id}", "Replay Checks"),
    ),
    "bioetl-overview-v2.json": (
        99,
        "Inspect Scope & Evidence",
        ("${run_id}", "assesses that run only", "UNKNOWN"),
    ),
    "bioetl-dq-v2.json": (
        9400,
        "Understand Evidence Scope",
        ("SELECTED RUN", "CURRENT", "TIME RANGE", "not on this page"),
    ),
    "bioetl-incident-v1.json": (
        9400,
        "Understand Incident Scope",
        (
            "PERIOD END SNAPSHOT",
            "GLOBAL",
            "Run ID does not filter",
        ),
    ),
    "bioetl-run-explorer-v1.json": (
        1,
        "Understand Run Scope",
        ("Last 20 launches", "independent of the time range", "Reset filters"),
    ),
}

_REQUIRED_CSS = (
    "padding:6px 10px",
    "border-left:4px solid #6b7280",
    "font-size:16px",
    "font-size:18px",
    "line-height:1.35",
    "white-space:normal",
    "overflow-wrap:anywhere",
    "max-width:96ch",
)
_REQUIRED_CSS_FIRST_WINDOW_H3 = (
    "padding:4px 10px",
    "border-left:4px solid #6b7280",
    "font-size:16px",
    "line-height:1.2",
    "white-space:normal",
    "overflow-wrap:anywhere",
    "max-width:96ch",
)
_FIRST_WINDOW_H3 = {
    "bioetl-overview-v2.json",
    "bioetl-run-explorer-v1.json",
    "bioetl-control-plane-v1.json",
    "bioetl-runtime.json",
    "bioetl-provider-health-v2.json",
    "bioetl-dq-v2.json",
    "bioetl-incident-v1.json",
}


@pytest.mark.parametrize(
    ("filename", "panel_id", "title", "required_copy"),
    tuple(
        (filename, panel_id, title, required_copy)
        for filename, (panel_id, title, required_copy) in _SPECS.items()
    ),
)
def test_provenance_panel_readability_contract(
    filename: str,
    panel_id: int,
    title: str,
    required_copy: tuple[str, ...],
) -> None:
    dashboard = json.loads((DASHBOARDS / filename).read_text(encoding="utf-8"))
    panel = next(item for item in dashboard["panels"] if item.get("id") == panel_id)
    if filename in {"bioetl-overview-v2.json", "bioetl-dq-v2.json"}:
        # LA-12 replaces static copy with evidence from the shared saved-run frame.
        assert panel["title"] == "Review Run Context"
        assert panel["type"] == ("table" if panel_id == 99 else "stat")
        if panel_id == 9400:
            assert panel["options"]["textMode"] == "value_and_name"
        assert panel["gridPos"] == ROOT_PANEL_GEOMETRY[filename][panel_id]
        assert panel["targets"][0]["withTransforms"] is False
        assert panel["targets"][0]["panelId"] == (9002 if panel_id == 99 else 9406)
        assert panel["fieldConfig"]["defaults"]["custom"]["inspect"] is True
        assert "selection_context" in json.dumps(panel["transformations"])
        for token in (
            "SELECTED RUN",
            "SELECT RUN",
            "EXPLICIT",
            "UNKNOWN",
            "TIME RANGE",
        ):
            assert token in panel["description"]
        assert "font-size:12px" not in json.dumps(panel)
        return
    if filename == "bioetl-control-plane-v1.json":
        # Replay readiness uses the shared Review Run Context donor (9418), not
        # a static HTML provenance card.
        assert panel["title"] == "Review Run Context"
        assert panel["type"] == "stat"
        assert panel["gridPos"] == ROOT_PANEL_GEOMETRY[filename][panel_id]
        assert panel["targets"][0]["withTransforms"] is False
        assert panel["targets"][0]["panelId"] == 9418
        blob = f"{panel.get('description') or ''}\n{panel.get('title') or ''}"
        assert "SELECTED RUN" in blob
        assert "Replay Checks" in blob or "Review Exact Replay Checks" in blob
        assert "${run_id}" in blob or "Run ID" in blob
        assert "font-size:12px" not in json.dumps(panel)
        return
    content = str(panel["options"]["content"])

    assert panel_base_title(panel) == title
    # Incident keeps a compact first-window scope card (layout-budgets h=2).
    min_h = (
        2
        if filename == "bioetl-incident-v1.json"
        else (3 if filename in _FIRST_WINDOW_H3 else 4)
    )
    assert panel["gridPos"]["h"] >= min_h
    assert panel["options"]["mode"] == "html"
    css = (
        _REQUIRED_CSS_FIRST_WINDOW_H3 if filename in _FIRST_WINDOW_H3 else _REQUIRED_CSS
    )
    assert all(token in content for token in css if not token.startswith("line-height"))
    assert "line-height:1.2" in content or "line-height:20px" in content
    assert all(token in content for token in required_copy)
    if filename == "bioetl-incident-v1.json":
        assert "Suspects are not verified causes." in panel["description"]
        adaptive = panel["options"]["bioetlCurrentPresentation"]
        assert "CURRENT" in adaptive["content"]
        assert "CURRENT" in adaptive["description"]
    assert "background:" not in content.replace("background:none", "")
    assert "background-color" not in content
    assert "#ff9830" not in content
    assert "rgba(255,152,48" not in content
    assert "white-space:nowrap" not in content
    assert "font-size:12px" not in content

    companions = [
        item
        for item in dashboard["panels"]
        if item.get("gridPos", {}).get("y") == panel["gridPos"]["y"]
        and item.get("id") != panel_id
    ]
    companion_min_h = (
        2
        if filename == "bioetl-incident-v1.json"
        else (3 if filename in _FIRST_WINDOW_H3 else 4)
    )
    for companion in companions:
        assert companion["gridPos"]["h"] >= companion_min_h
