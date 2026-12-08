"""LA-06: a missing run selection must never hide the fleet alert donor."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from tests.integration._dashboard_layout_budgets import ROOT_PANEL_GEOMETRY

import pytest
import yaml

from scripts.ops.observability.grafana import render_nav_bus as nav
from scripts.ops.observability.grafana._overview_global_alerts import (
    embed_global_alerts,
)

pytestmark = pytest.mark.unit


def _load(name: str) -> dict:
    return json.loads(
        (nav.DASH_DIR / f"bioetl-{name}.json").read_text(encoding="utf-8")
    )


def test_global_alerts_retain_donor_query_and_complete_list() -> None:
    """Keep one independent complete list, without duplicate queries or truncation."""
    overview = _load("overview-v2")
    incident = _load("incident-v1")
    panels = {p["id"]: p for p in overview["panels"]}
    donor = next(p for p in incident["panels"] if p["id"] == 2005)
    summary = panels[2005]
    metric = "bioetl_incident_global_alerts"
    rules = yaml.safe_load(
        (nav.ROOT / "grafana/prometheus-rules/bioetl_observability.yml").read_text(
            encoding="utf-8"
        )
    )
    recorded = next(
        rule["expr"]
        for group in rules["groups"]
        for rule in group["rules"]
        if rule.get("record") == metric
    )
    assert "bioetl_incident_alert_priority" in recorded
    assert "bioetl_incident_alert_priority" in donor["targets"][0]["expr"]
    assert "history_key" in donor["targets"][0]["expr"]
    assert len(summary["targets"]) == 1
    assert summary["targets"] == [dict(donor["targets"][0], expr=metric)]
    sort, columns = summary["transformations"]
    assert sort["id"] == "sortBy"
    assert columns["id"] == "organize"
    assert set(columns["options"]["indexByName"]) == {
        "severity",
        "alertname",
        "pipeline",
        "provider",
        "alertstate",
    }
    assert "Since" not in columns["options"].get("renameByName", {}).values()
    assert all(t["id"] != "limit" for t in summary["transformations"])
    assert summary["options"]["footer"]["enablePagination"] is True
    assert summary["gridPos"] == {"x": 0, "y": 18, "w": 24, "h": 7}
    assert "repeat" not in summary
    assert 32005 not in panels and 22005 not in panels
    assert (
        sum(
            target.get("expr") == metric
            for panel in panels.values()
            for target in panel.get("targets", [])
        )
        == 1
    )
    for panel in (summary,):
        link = panel["links"][0]
        assert "/d/bioetl-incident-v1/" in link["url"]
        assert "var-run_id=-" in link["url"]
        assert "var-pipeline=$__all" in link["url"]
        assert "${__url_time_range}" in link["url"]
        assert link["includeVars"] is False


def test_embedding_preserves_local_queries_and_relative_layout() -> None:
    overview = _load("overview-v2")
    before = deepcopy(overview)
    incident = _load("incident-v1")
    donor_before = deepcopy(incident)
    embed_global_alerts(overview, incident)
    assert incident == donor_before
    after = {p["id"]: p for p in overview["panels"]}
    for panel in before["panels"]:
        if panel["id"] in {99, 2005, 32005, 1000}:
            continue
        assert after[panel["id"]] == panel
    # No two root panels occupy the same grid cells (collapsed children excluded).
    roots = overview["panels"]
    for index, panel in enumerate(roots):
        a = panel["gridPos"]
        for other in roots[index + 1 :]:
            b = other["gridPos"]
            assert (
                a["x"] + a["w"] <= b["x"]
                or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"]
                or b["y"] + b["h"] <= a["y"]
            )


def test_subtitle_lives_on_nav_bus_chrome_without_extra_panel() -> None:
    from scripts.ops.observability.grafana._overview_global_alerts import (
        OVERVIEW_ALERT_SUBTITLE_HTML,
        OVERVIEW_ALERT_SUBTITLE_ID,
        OVERVIEW_ALERT_SUBTITLE_TEXT,
    )
    from scripts.ops.observability.grafana._overview_identity import (
        place_overview_evidence,
    )

    overview = _load("overview-v2")
    incident = _load("incident-v1")
    embed_global_alerts(overview, incident)
    panels = {panel["id"]: panel for panel in overview["panels"]}
    nav = panels[1000]
    assert OVERVIEW_ALERT_SUBTITLE_ID not in panels
    assert OVERVIEW_ALERT_SUBTITLE_TEXT in nav["options"]["content"]
    assert OVERVIEW_ALERT_SUBTITLE_HTML in nav["options"]["content"]
    assert "bioetl-nav-subtitle" in nav["options"]["content"]
    assert "flex:1 1 9.5rem" in nav["options"]["content"]
    assert "flex:1 1 100%" not in nav["options"]["content"]
    assert nav["gridPos"]["h"] == 3
    place_overview_evidence(panels)
    # GF-03/#13832: accepted Run Overview layout places the saved-verdict
    # and fleet cards before the full-width navigation bus.
    assert panels[9604]["gridPos"]["y"] == 0
    assert panels[1000]["gridPos"]["y"] == 3
    assert (
        panels[9300]["gridPos"] == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9300]
    )
    assert panels[9300]["gridPos"]["y"] + panels[9300]["gridPos"]["h"] <= 18
    assert panels[9002]["gridPos"]["y"] + panels[9002]["gridPos"]["h"] <= 18


def test_generator_rebuilds_global_alerts_without_changing_saved_run_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = nav.DASH_DIR
    for name in ("bioetl-overview-v2.json", "bioetl-incident-v1.json"):
        (tmp_path / name).write_bytes((source / name).read_bytes())
    target = tmp_path / "bioetl-overview-v2.json"
    original = json.loads(target.read_text(encoding="utf-8"))
    drifted = deepcopy(original)
    drifted["panels"] = [p for p in drifted["panels"] if p["id"] not in {2005, 32005}]
    target.write_text(json.dumps(drifted), encoding="utf-8")
    monkeypatch.setattr(nav, "DASH_DIR", tmp_path)
    assert not nav.apply_to_dashboard(
        target, current_uid="bioetl-overview-v2", check=True
    )
    assert nav.apply_to_dashboard(target, current_uid="bioetl-overview-v2")
    rebuilt = json.loads(target.read_text(encoding="utf-8"))
    assert rebuilt == original
    assert nav.apply_to_dashboard(target, current_uid="bioetl-overview-v2", check=True)
