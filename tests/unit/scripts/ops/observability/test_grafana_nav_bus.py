# pyright: reportArgumentType=false
# pyright: reportIndexIssue=false
"""Regression tests for Grafana action routes and navigation layout rendering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ops.observability.grafana import action_target_routes as routes
from scripts.ops.observability.grafana import render_nav_bus as nav_bus


pytestmark = pytest.mark.unit


@pytest.mark.parametrize("panel_id", [138, 241, 243, 256, 908])
def test_incident_unbounded_evidence_tables_keep_all_rows_accessible(
    panel_id: int,
) -> None:
    from scripts.ops.observability.grafana._table_wrapping import apply_table_wrapping

    panel = {"id": panel_id, "type": "table", "targets": [{"expr": "source_metric"}]}
    apply_table_wrapping([panel])
    assert panel["options"]["enablePagination"] is True
    assert panel["options"]["footer"]["enablePagination"] is True
    assert panel["targets"] == [{"expr": "source_metric"}]
    assert not panel.get("transformations")


def test_incident_tail_packs_cards_with_rows_without_gaps_or_drift() -> None:
    from copy import deepcopy

    triage = _panel(2001, "text", y=18, height=2)
    history = _panel(
        2020, "row", y=20, height=1, nested=[_panel(2007, "text", y=21, height=29)]
    )
    visibility = _panel(8809, "row", y=56, height=1, nested=[])
    fleet = _panel(8808, "row", y=57, height=1, nested=[])
    saved = _panel(
        9450, "row", y=58, height=1, nested=[_panel(9451, "table", y=59, height=8)]
    )
    cards = [_panel(pid, "text", y=73, height=3) for pid in (9460, 9452)]
    payload = {
        "uid": "bioetl-incident-v1",
        "panels": [triage, history, visibility, fleet, saved, *cards],
    }
    nav_bus._pack_incident_tail_rows(payload)
    assert [p["gridPos"]["y"] for p in (visibility, history, saved, fleet, *cards)] == [
        20,
        21,
        22,
        23,
        31,
        31,
    ]
    assert saved["panels"][1:] == cards
    assert not any(card in payload["panels"] for card in cards)
    assert [(p["gridPos"]["x"], p["gridPos"]["w"]) for p in cards] == [
        (0, 12),
        (12, 12),
    ]
    before = deepcopy(payload)
    nav_bus._pack_incident_tail_rows(payload)
    assert payload == before


def test_incident_identity_action_joins_the_selected_run_summary_row() -> None:
    """REQ-DASH-001: the identity handoff belongs to the run-summary row.

    Every additional row keeps one data panel next to one canonical handoff, so
    the count-density floor stays satisfied without an allowlist entry: the
    saved-run row hosts the domains table and the stages handoff, the
    run-summary row hosts the summary table and the identity handoff.
    """
    from copy import deepcopy

    triage = _panel(2001, "text", y=18, height=2)
    history = _panel(
        2020, "row", y=20, height=1, nested=[_panel(2007, "text", y=21, height=29)]
    )
    visibility = _panel(8809, "row", y=56, height=1, nested=[])
    fleet = _panel(8808, "row", y=57, height=1, nested=[])
    summary = _panel(
        2100, "row", y=58, height=1, nested=[_panel(2101, "table", y=59, height=5)]
    )
    saved = _panel(
        9450, "row", y=59, height=1, nested=[_panel(9451, "table", y=60, height=8)]
    )
    cards = [_panel(pid, "text", y=73, height=3) for pid in (9460, 9452)]
    payload = {
        "uid": "bioetl-incident-v1",
        "panels": [triage, history, visibility, fleet, summary, saved, *cards],
    }
    nav_bus._pack_incident_tail_rows(payload)

    summary_children = {child["id"]: child for child in summary["panels"]}
    saved_children = {child["id"]: child for child in saved["panels"]}
    assert set(summary_children) == {2101, 9452}
    assert set(saved_children) == {9451, 9460}
    assert summary_children[9452]["gridPos"] == {"x": 0, "y": 28, "w": 12, "h": 3}
    assert saved_children[9460]["gridPos"] == {"x": 0, "y": 32, "w": 12, "h": 3}
    # Each row keeps one data panel plus one handoff without a vertical gap.
    for row, data_id in ((summary, 2101), (saved, 9451)):
        data = summary_children[data_id] if row is summary else saved_children[data_id]
        handoff = next(child for child in row["panels"] if child["id"] != data_id)
        assert handoff["gridPos"]["y"] == data["gridPos"]["y"] + data["gridPos"]["h"]
    assert not any(panel["id"] in {9460, 9452} for panel in payload["panels"])
    before = deepcopy(payload)
    nav_bus._pack_incident_tail_rows(payload)
    assert payload == before


def test_incident_observability_check_is_read_only_and_detects_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: retain row 8809 on read, including its migrated metrics."""
    source = nav_bus.DASH_DIR / "bioetl-incident-v1.json"
    dashboard = tmp_path / source.name
    dashboard.write_bytes(source.read_bytes())
    monkeypatch.setattr(nav_bus, "DASH_DIR", tmp_path)
    before = dashboard.read_bytes()
    assert nav_bus.apply_to_dashboard(
        dashboard, current_uid="bioetl-incident-v1", check=True
    )
    assert dashboard.read_bytes() == before
    payload = json.loads(before)
    row = next(p for p in payload["panels"] if p["id"] == 8809)
    row["title"] = "Wrong visibility label"
    dashboard.write_text(json.dumps(payload), encoding="utf-8")
    drifted = dashboard.read_bytes()
    assert not nav_bus.apply_to_dashboard(
        dashboard, current_uid="bioetl-incident-v1", check=True
    )
    assert dashboard.read_bytes() == drifted
    assert nav_bus.apply_to_dashboard(dashboard, current_uid="bioetl-incident-v1")
    # Writes may use native Windows newlines; compare the serialized content.
    assert dashboard.read_text(encoding="utf-8") == before.decode().replace(
        "\r\n", "\n"
    )


@pytest.mark.parametrize("root_signals", [False, True])
def test_observability_migration_preserves_sources_and_is_idempotent(
    root_signals: bool,
) -> None:
    from copy import deepcopy
    from scripts.ops.observability.grafana._apply_dsa_residual import (
        OBSERVABILITY_PANEL_IDS,
        apply_observability_states,
    )

    signals = [
        dict(
            _panel(pid, "stat", y=21 + i * 4, height=4),
            targets=[{"expr": f"source_{pid}"}],
        )
        for i, pid in enumerate(OBSERVABILITY_PANEL_IDS)
    ]
    fleet = _panel(8808, "row", y=20, height=1, nested=[] if root_signals else signals)
    payload = {"panels": [*signals, fleet] if root_signals else [fleet]}
    apply_observability_states(payload)
    row, fleet = payload["panels"]
    assert row["id"] == 8809
    assert row["gridPos"]["y"] < fleet["gridPos"]["y"]
    assert not fleet["panels"]
    assert {p["id"]: p["targets"] for p in row["panels"] if "targets" in p} == {
        p["id"]: p["targets"] for p in signals
    }
    before = deepcopy(payload)
    apply_observability_states(payload)
    assert payload == before


def test_run_explorer_processing_status_fits_zoom_with_inspectable_run_id() -> None:
    from scripts.ops.observability.grafana._run_explorer_columns import (
        apply_run_explorer_columns,
    )

    payload = json.loads(
        (nav_bus.DASH_DIR / "bioetl-run-explorer-v1.json").read_text(encoding="utf-8")
    )
    apply_run_explorer_columns(payload)
    panel = next(item for item in payload["panels"] if item["id"] == 3010)
    fields = {
        override["matcher"]["options"]: {
            property["id"]: property["value"] for property in override["properties"]
        }
        for override in panel["fieldConfig"]["overrides"]
    }
    assert fields["Overview"]["custom.width"] == 98
    assert fields["Overview"]["custom.minWidth"] == 95
    assert fields["Started (browser time)"]["unit"] == "time:YYYY-MM-DD HH:mm [UTC]Z"
    assert fields["Run ID"]["custom.width"] == 96
    assert fields["Run ID"]["custom.inspect"] is True
    assert fields["Run ID"]["custom.wrapText"] is False
    assert fields["Run ID"]["custom.cellOptions"]["wrapText"] is False
    assert any(
        "${__data.fields.run_id}" in link["title"] for link in fields["Run ID"]["links"]
    )
    assert all("tooltip" not in link for link in fields["Run ID"]["links"][:2])
    assert fields["Run ID"]["custom.tooltip.field"] == "run_id"
    visible_width = sum(
        max(
            int(properties.get("custom.width", 0) or 0),
            int(properties.get("custom.minWidth", 0) or 0),
        )
        for properties in fields.values()
        if properties.get("custom.hidden") is not True
    )
    budget = (1366 // 2) * panel["gridPos"]["w"] // 24 - 40
    assert visible_width <= budget


def test_complete_run_discovery_preserves_scope_and_avoids_null_auto_height() -> None:
    from scripts.ops.observability.grafana._latest_complete_run_panel import (
        stamp_latest_complete_run_panel,
    )

    panels: list[object] = []
    stamp_latest_complete_run_panel(panels)
    stamp_latest_complete_run_panel(panels)
    assert len(panels) == 1
    row = panels[0]
    assert isinstance(row, dict)
    assert row["collapsed"] is True
    panel = row["panels"][0]
    assert (
        panel["fieldConfig"]["defaults"]["custom"]["cellOptions"]["wrapText"] is False
    )
    overrides = panel["fieldConfig"]["overrides"]
    candidate = next(x for x in overrides if x["matcher"]["options"] == "Candidate run")
    link = candidate["properties"][0]["value"][0]
    assert link["targetBlank"] is True
    assert "${run_id:queryparam}" not in link["url"]
    for token in (
        "${workflow:queryparam}",
        "${pipeline:queryparam}",
        "${run_type:queryparam}",
        "${__url_time_range}",
    ):
        assert token in link["url"]
    assert "var-run_id=${__value.raw}" in link["url"]


def _panel(
    panel_id: int,
    panel_type: str,
    *,
    y: int,
    height: int,
    nested: list[object] | None = None,
) -> dict[str, object]:
    panel: dict[str, object] = {
        "id": panel_id,
        "type": panel_type,
        "gridPos": {"x": 0, "y": y, "w": 24, "h": height},
    }
    if nested is not None:
        panel["panels"] = nested
    return panel


def test_row_aware_action_url_preserves_row_and_destination_context() -> None:
    url = routes.row_aware_dashboard_url()

    assert "/d/${__data.fields.action_dashboard_uid}/" in url
    assert (
        "${__data.fields.action_dashboard_uid}/${__data.fields.action_dashboard_uid}"
        not in url
    )
    for field in ("workflow", "pipeline", "run_type"):
        assert f"var-{field}=${{__data.fields.{field}:percentencode}}" in url
    assert "var-run_id=${__data.fields.run_id}" in url
    assert "var-stage=" not in url
    assert "var-provider=unknown" in url
    assert "var-pipeline_context=${__data.fields.pipeline:percentencode}" in url
    assert nav_bus.build_handoff_url.__module__.endswith("dashboard_context_links")
    assert routes.TIME_TOKEN in url


@pytest.mark.parametrize(
    ("target", "expected_uid"),
    [
        ("runtime", "bioetl-overview-v2"),
        ("control_plane", "bioetl-control-plane-v1"),
        ("data_quality", "bioetl-dq-v2"),
        ("workflow", "bioetl-overview-v2"),
        ("provider", "bioetl-overview-v2"),
        ("dq", "bioetl-dq-v2"),
        ("verify_dq_reason_rules", None),
        ("future_target", None),
    ],
)
def test_dashboard_uid_for_every_action_target(
    target: str, expected_uid: str | None
) -> None:
    assert routes.dashboard_uid_for_target(target) == expected_uid


def test_nav_tooltips_describe_resets_and_escape_html_attributes() -> None:
    provider = {
        "uid": "bioetl-provider-health-v2",
        "title": '4. Provider "Health" <scope>',
        "path": "bioetl-provider-health-v2",
    }
    tooltip = nav_bus.nav_link_tooltip(
        source_uid="bioetl-overview-v2",
        target=provider,
    )
    rendered = nav_bus._chip_html(
        provider,
        current_uid="bioetl-overview-v2",
        source_uid="bioetl-overview-v2",
    )

    assert "provider=All" not in tooltip
    assert "Preserves selected scope and time range." in tooltip
    assert "run_id:queryparam" in rendered
    assert "var-provider=$__all" not in rendered
    assert "var-provider=All" not in rendered
    assert "pipeline context" in tooltip
    assert "&quot;Health&quot;" in rendered
    assert "&lt;scope&gt;" in rendered
    runtime = next(item for item in nav_bus.BUS if item["uid"] == "bioetl-dq-v2")
    tooltip = nav_bus.nav_link_tooltip(
        source_uid="bioetl-overview-v2",
        target=runtime,
    )
    assert "stage=All" not in tooltip
    assert "Preserves selected scope and time range." in tooltip


def test_overflow_reclamation_uses_root_panels_and_keeps_minimum_height() -> None:
    nav = _panel(1000, "text", y=0, height=4)
    slack = _panel(1001, "text", y=4, height=4)
    first_window = _panel(1002, "table", y=12, height=6)
    nested = _panel(9601, "table", y=15, height=6)
    collapsed_row = _panel(9600, "row", y=18, height=1, nested=[nested])
    panels: list[object] = [nav, slack, first_window, collapsed_row]

    assert nav_bus._first_window_overflow(panels) == 1
    nav_bus._reclaim_first_window_overflow(nav, panels)

    assert slack["gridPos"]["h"] == 3
    assert first_window["gridPos"]["y"] == 11
    assert collapsed_row["gridPos"]["y"] == 17
    assert nested["gridPos"]["y"] == 15
    assert nav_bus._first_window_overflow(panels) == 0


def test_overflow_reclamation_fails_when_no_text_rail_has_slack() -> None:
    nav = _panel(1000, "text", y=0, height=4)
    too_short = _panel(1001, "text", y=4, height=3)
    overflowing = _panel(1002, "table", y=12, height=6)

    with pytest.raises(SystemExit, match="no protected layout band can reclaim"):
        nav_bus._reclaim_first_window_overflow(nav, [nav, too_short, overflowing])


def test_nav_expansion_shifts_only_root_panels() -> None:
    nav = _panel(1000, "text", y=0, height=3)
    nested = _panel(9601, "table", y=4, height=6)
    collapsed_row = _panel(9600, "row", y=3, height=1, nested=[nested])

    nav_bus._expand_nav_height(nav, [nav, collapsed_row], new_height=4)

    assert collapsed_row["gridPos"]["y"] == 4
    assert nested["gridPos"]["y"] == 4


def test_trust_layout_preserves_scalar_area_and_detail_rows() -> None:
    nav = _panel(1000, "text", y=0, height=3)
    scope = _panel(9400, "text", y=4, height=4)
    status = _panel(9401, "stat", y=4, height=4)
    trust = _panel(9418, "table", y=8, height=5)
    trust["targets"] = [
        {
            "url": "/ops/control-plane/trust-summary?pipeline=${pipeline}&run_id=${run_id}"
        }
    ]
    retention = _panel(9416, "table", y=8, height=5)
    kpis = [
        _panel(891, "stat", y=13, height=4),
        _panel(892, "stat", y=13, height=4),
        _panel(893, "stat", y=13, height=4),
        _panel(907, "stat", y=13, height=4),
    ]
    recovery = _panel(906, "text", y=20, height=3)
    collapsed_row = _panel(902, "row", y=18, height=1, nested=[recovery])
    panels: list[object] = [
        nav,
        scope,
        status,
        trust,
        retention,
        *kpis,
        collapsed_row,
    ]

    nav_bus._layout_control_plane_first_window(panels)
    nav_bus._layout_control_plane_first_window(panels)
    nav_bus._normalize_collapsed_row_children(panels)

    assert scope["gridPos"] == {"x": 0, "y": 3, "w": 15, "h": 3}
    readiness = next(panel for panel in panels if panel.get("id") == 9422)
    assert readiness["gridPos"] == {"x": 15, "y": 3, "w": 9, "h": 3}
    assert readiness["links"] == []
    assert readiness["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"
    assert trust["gridPos"]["y"] == retention["gridPos"]["y"] == 6
    assert trust["gridPos"]["h"] == retention["gridPos"]["h"] == 8
    assert trust["targets"][0]["url"].count("error_as_row=1") == 1
    assert "run_id=${run_id}" in trust["targets"][0]["url"]
    assert "SELECT RUN" in trust["fieldConfig"]["defaults"]["noValue"]
    assert "SOURCE TIMEOUT" in trust["fieldConfig"]["defaults"]["noValue"]
    assert "SOURCE ERROR" in trust["fieldConfig"]["defaults"]["noValue"]
    assert all(kpi["gridPos"]["y"] == 13 for kpi in kpis)
    assert all(kpi["gridPos"]["h"] == 4 for kpi in kpis)
    assert recovery["gridPos"] == {"x": 0, "y": 15, "w": 24, "h": 3}
    assert collapsed_row["gridPos"]["y"] == 14
    assert collapsed_row["title"] == "Inspect Checkpoint and Replay Checks"
    assert nav_bus._first_window_overflow(panels) == 0


def test_phase2_nav_bus_five_chips_include_data_quality() -> None:
    html = nav_bus.render_html(current_uid="bioetl-run-explorer-v1")
    assert html.count("flex:1 1 auto") == 5
    assert "flex-wrap:wrap" in html
    assert "flex-wrap:nowrap" not in html
    assert "9.5rem" not in html
    assert html.count('class="bioetl-nav-row"') == 2
    assert html.index(">Runs<") < html.index(">Overview<")
    assert html.index(">Overview<") < html.index(">Replay<")
    assert html.index(">Replay<") < html.index(">Quality<")
    assert html.index(">Quality<") < html.index(">Incidents<")
    assert 'aria-label="1. Run Explorer"' in html
    assert ">1. Run Explorer<" not in html
    assert 'class="bioetl-nav-current"' in html
    assert '<span class="bioetl-nav-current"' in html or (
        '<span class="bioetl-nav-current"' in html
    )
    assert html.count('class="bioetl-nav-link"') == 4
    assert "/d/bioetl-overview-v2/" in html
    assert "/d/bioetl-dq-v2/" in html
    assert "bioetl-run-catalog" in html
    assert "Retry" in html
    assert len(nav_bus.render_links(current_uid="bioetl-run-explorer-v1")) == 4
    overview = nav_bus.render_html(current_uid="bioetl-overview-v2")
    assert overview.count('class="bioetl-nav-link"') == 4
    assert "/d/bioetl-run-explorer-v1/" in overview
    assert "Quality" in overview
    assert "/d/bioetl-dq-v2/" in overview
    assert len(nav_bus.render_links(current_uid="bioetl-overview-v2")) == 4


def test_run_explorer_restores_scope_and_compacts_reviewed_table() -> None:
    nav = _panel(1000, "text", y=0, height=4)
    scope = _panel(1, "text", y=4, height=2)
    browse = _panel(3010, "table", y=6, height=12)
    collapsed_row = _panel(3099, "row", y=18, height=1)
    panels: list[object] = [nav, scope, browse, collapsed_row]

    nav_bus._restore_minimum_first_window_heights(
        panels, current_uid="bioetl-run-explorer-v1"
    )
    nav_bus._reclaim_first_window_overflow(
        nav, panels, current_uid="bioetl-run-explorer-v1"
    )

    assert scope["gridPos"] == {"x": 0, "y": 4, "w": 24, "h": 3}
    assert browse["gridPos"] == {"x": 0, "y": 7, "w": 24, "h": 10}
    assert collapsed_row["gridPos"]["y"] == 17


def test_apply_to_dashboard_expands_nav_and_reclaims_first_window(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dashboard = tmp_path / "dashboard.json"
    payload = {
        "templating": {"list": []},
        "panels": [
            _panel(1000, "text", y=0, height=2),
            _panel(1001, "text", y=2, height=5),
            _panel(1002, "table", y=7, height=10),
        ],
    }
    dashboard.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(nav_bus, "DASH_DIR", tmp_path)

    assert nav_bus.apply_to_dashboard(
        dashboard,
        current_uid="bioetl-provider-health-v2",
    )

    rendered = json.loads(dashboard.read_text(encoding="utf-8"))
    nav, slack, first_window, evidence_row = rendered["panels"]
    assert evidence_row["id"] == 9450
    assert evidence_row["type"] == "row"
    assert nav["gridPos"] == {"x": 0, "y": 0, "w": 24, "h": 2}
    assert slack["gridPos"]["h"] == 5
    assert first_window["gridPos"]["y"] + first_window["gridPos"]["h"] == 17
    assert len(nav["links"]) == 5
    assert "bioetl-panel-title" not in nav["options"]["content"]
    before_check = dashboard.read_bytes()
    assert nav_bus.apply_to_dashboard(
        dashboard, current_uid="bioetl-provider-health-v2", check=True
    )
    assert dashboard.read_bytes() == before_check
