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
"""First-window panel containment and summary-table row-cap contracts (#8896)."""

from __future__ import annotations

from pathlib import Path

from tests.integration._dashboard_layout_budgets import ROOT_PANEL_GEOMETRY
from typing import Any

import pytest

from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_CONTAINMENT_TYPES,
    FIRST_WINDOW_OVERFLOW_ALLOWLIST,
    FIRST_WINDOW_Y,
    HORIZONTAL_SCROLL_ALLOWLIST,
    PANEL_CONTAINMENT_TOLERANCE_PX,
    first_window_summary_tables,
    is_first_window_panel,
    panel_declared_row_cap,
    select_first_window_panels,
)
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    load_dashboard,
    get_dashboard_panels,
)


pytestmark = pytest.mark.integration


def _root_panels(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [panel for panel in dashboard.get("panels") or [] if isinstance(panel, dict)]


def test_first_window_panel_selection_is_root_non_row_below_fold() -> None:
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        root = _root_panels(dashboard)
        selected = select_first_window_panels(root)
        expected = [
            panel
            for panel in root
            if panel.get("type") != "row"
            and isinstance((panel.get("gridPos") or {}).get("y"), int)
            and int((panel.get("gridPos") or {})["y"]) < FIRST_WINDOW_Y
        ]
        assert [panel.get("id") for panel in selected] == [
            panel.get("id") for panel in expected
        ], dashboard_path.name
        assert all(is_first_window_panel(panel) for panel in selected)
        assert all(panel.get("type") != "row" for panel in selected)


def test_first_window_overflow_allowlist_stays_empty() -> None:
    assert FIRST_WINDOW_OVERFLOW_ALLOWLIST == {}
    assert PANEL_CONTAINMENT_TOLERANCE_PX == 2
    assert FIRST_WINDOW_CONTAINMENT_TYPES == frozenset(
        {"text", "stat", "table", "bioetl-selectorshell-panel"}
    )


def test_horizontal_scroll_allowlist_is_below_fold_only() -> None:
    assert HORIZONTAL_SCROLL_ALLOWLIST == {}
    by_name = {path.name: load_dashboard(path) for path in get_dashboard_files()}
    for (dashboard_name, panel_id), meta in HORIZONTAL_SCROLL_ALLOWLIST.items():
        dashboard = by_name[dashboard_name]
        panel = next(
            item for item in _root_panels(dashboard) if item.get("id") == panel_id
        )
        y = int((panel.get("gridPos") or {}).get("y") or 0)
        assert y >= FIRST_WINDOW_Y, (
            f"{dashboard_name}:{panel_id} horizontal-scroll allowlist is first-window"
        )
        assert meta.get("owner", "").strip()
        assert meta.get("rationale", "").strip()
        assert meta.get("retire_when", "").strip()


def test_every_first_window_table_owns_a_row_cap() -> None:
    contracts = first_window_summary_tables()
    owned = {(item["dashboard"], item["id"]): item for item in contracts}
    missing: list[str] = []
    unbound: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in select_first_window_panels(_root_panels(dashboard)):
            if panel.get("type") != "table":
                continue
            key = (dashboard_path.name, panel.get("id"))
            contract = owned.get(key)
            if contract is None:
                missing.append(f"{dashboard_path.name}:{panel.get('id')}")
                continue
            declared = panel_declared_row_cap(panel)
            if contract["bind"] == "paginate":
                # Pagination bounds the viewport, not the returned provider set.
                assert (
                    panel.get("options", {}).get("footer", {}).get("enablePagination")
                    is True
                ), key
                assert declared is None, (
                    f"{key}: pagination must retain every source row"
                )
                assert (
                    panel["gridPos"]["y"] + panel["gridPos"]["h"] <= FIRST_WINDOW_Y
                ), key
                continue
            if declared is None or declared > int(contract["max_rows"]):
                unbound.append(
                    f"{dashboard_path.name}:{panel.get('id')} "
                    f"declared={declared} max_rows={contract['max_rows']}"
                )
    extra = sorted(
        f"{item['dashboard']}:{item['id']}"
        for item in contracts
        if item["dashboard"] not in {path.name for path in get_dashboard_files()}
    )
    assert not missing, f"first-window tables missing row-cap ownership: {missing}"
    assert not unbound, f"first-window tables exceed or lack a declared cap: {unbound}"
    assert not extra, f"row-cap contract refers to missing dashboards: {extra}"


def test_trust_9418_keeps_verdict_and_reason_count_visible() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-control-plane-v1.json"))
    panel = next(p for p in dashboard["panels"] if p["id"] == 9418)
    props = {
        o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
        for o in panel["fieldConfig"]["overrides"]
    }
    # Accepted audit model: reasons stay inspectable/visible; count column stays shown.
    assert props["reasons_text"]["custom.hidden"] is False
    assert props["reasons_text"]["custom.inspect"] is True
    assert props["Assessed at"]["custom.hidden"] is False
    assert props["Assessed at"]["unit"].startswith("time:")
    assert "Processing result" in props
    assert "Saved trust verdict" in props
    assert props["Reason count"]["custom.hidden"] is False
    assert panel_declared_row_cap(panel) == 1
    assert panel["gridPos"]["y"] >= FIRST_WINDOW_Y
    readiness = next(p for p in dashboard["panels"] if p["id"] == 9422)
    assert readiness["gridPos"]["y"] + readiness["gridPos"]["h"] <= FIRST_WINDOW_Y


def test_trust_9416_hides_forensic_columns_without_wrapping_detail() -> None:
    """Retention disclosure keeps UNKNOWN-first, inspectable, unwrapped evidence."""
    dashboard_path = next(
        path
        for path in get_dashboard_files()
        if path.name == "bioetl-control-plane-v1.json"
    )
    dashboard = load_dashboard(dashboard_path)
    panel = next(
        item for item in get_dashboard_panels(dashboard) if item.get("id") == 9416
    )

    assert panel["gridPos"]["w"] == 24
    assert panel["gridPos"]["y"] >= FIRST_WINDOW_Y
    assert panel.get("options", {}).get("cellHeight") == "sm"
    assert panel.get("options", {}).get("sortBy") == [
        {"displayName": "Status", "desc": True}
    ]
    defaults = panel.get("fieldConfig", {}).get("defaults", {}).get("custom", {})
    assert defaults.get("inspect") is True
    assert defaults.get("cellOptions", {}).get("wrapText") is not True

    transforms = panel.get("transformations", [])
    transform_ids = [item.get("id") for item in transforms]
    assert "configFromData" not in transform_ids
    assert "filterByRefId" in transform_ids
    assert "sortBy" in transform_ids
    assert transform_ids.index("sortBy") < transform_ids.index("limit")
    sort = next(item for item in transforms if item.get("id") == "sortBy")
    assert (sort.get("options") or {}).get("sort") == [
        {"field": "status", "desc": True}
    ]
    filter_ref = next(item for item in transforms if item.get("id") == "filterByRefId")
    assert (filter_ref.get("options") or {}).get("include") == "A"

    limit = next(
        transform for transform in transforms if transform.get("id") == "limit"
    )
    assert limit.get("options", {}).get("limitField") == 5
    organize = next(
        transform for transform in transforms if transform.get("id") == "organize"
    ).get("options", {})
    assert organize.get("excludeByName") == {
        "Time": True,
        "detail": True,
        "endpoint": True,
        "retryable": True,
        "observed_at": True,
    }
    assert organize.get("indexByName") == {
        "check": 0,
        "status": 1,
        "reason": 2,
    }

    targets = panel.get("targets") or []
    assert [target.get("refId") for target in targets] == ["A"]
    rows_target = targets[0]
    assert rows_target.get("parser") == "backend"
    assert rows_target.get("root_selector") == "rows"
    assert "error_as_row=1" in str(rows_target.get("url") or "")

    override_properties = {
        override.get("matcher", {}).get("options"): {
            prop.get("id"): prop.get("value") for prop in override.get("properties", [])
        }
        for override in panel.get("fieldConfig", {}).get("overrides", [])
    }
    assert override_properties["check"]["custom.cellOptions"].get("wrapText") is False
    assert override_properties["status"]["custom.cellOptions"].get("wrapText") is False
    assert override_properties["reason"]["custom.cellOptions"].get("wrapText") is False
    assert override_properties["reason"]["custom.inspect"] is True
    assert "custom.width" not in override_properties["reason"]
    assert override_properties["status"]["custom.width"] == 110
    assert override_properties["check"]["custom.width"] == 125
    check_maps = override_properties["check"]["mappings"][0]["options"]
    assert check_maps["snapshot_evidence"]["text"] == "Snapshots"
    assert check_maps["archive"]["text"] == "Archive"
    assert check_maps["scope_resolution"]["text"] == "Scope"
    reason_maps = override_properties["reason"]["mappings"][0]["options"]
    assert reason_maps["snapshot_lifecycle_evidence_incomplete"]["text"] == (
        "Snapshot incomplete"
    )
    assert reason_maps["archive_evidence_not_recorded"]["text"] == "Archive missing"
    assert reason_maps["selected_run_id_not_found"]["text"] == "Run not found"
    # F-03: deadline maps to operator-facing SOURCE TIMEOUT (not raw QUERY ERROR).
    assert reason_maps["deadline_exceeded"]["text"] == "SOURCE TIMEOUT"
    assert reason_maps["archive_not_applicable"]["text"] == "N/A: policy"
    assert reason_maps["archive_restore_verified"]["text"] == "Archive verified"
    assert reason_maps["reproducibility_evidence_floor_satisfied"]["text"] == (
        "Evidence floor met"
    )
    assert reason_maps["snapshot_evidence_not_required"]["text"] == ("Not required")
    status_maps = override_properties["status"]["mappings"][0]["options"]
    assert status_maps["INCOMPLETE"]["color"] == "text"
    assert status_maps["UNKNOWN"]["color"] == "text"
    assert status_maps["ERROR"]["color"] == "red"
    assert status_maps["OK"]["color"] == "semi-dark-green"
    for hidden in ("detail", "endpoint", "retryable", "observed_at"):
        assert override_properties[hidden]["custom.hidden"] is True
    y = int((panel.get("gridPos") or {})["y"])
    h = int((panel.get("gridPos") or {})["h"])
    assert y >= FIRST_WINDOW_Y
    assert h >= 9


def test_first_window_forced_widths_fit_200pct_css_budget() -> None:
    """#8986: custom.width sums must fit DASH-REFLOW-001 200% half-viewport CSS."""
    layout_width = 1366 // 2
    chrome_px = 40
    over: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in select_first_window_panels(_root_panels(dashboard)):
            if panel.get("type") != "table":
                continue
            grid_w = int((panel.get("gridPos") or {}).get("w") or 0)
            budget = layout_width * grid_w // 24 - chrome_px
            fields = panel.get("fieldConfig") or {}
            default_hidden = fields.get("defaults", {}).get("custom", {}).get("hidden")
            hidden: dict[str, bool] = {}
            widths: dict[str, int] = {}
            for override in fields.get("overrides") or []:
                field = str((override.get("matcher") or {}).get("options"))
                props = {
                    item.get("id"): item.get("value")
                    for item in override.get("properties") or []
                }
                if "custom.hidden" in props:
                    hidden[field] = props["custom.hidden"] is True
                if "custom.width" in props:
                    widths[field] = int(props["custom.width"])
            visible_sum = sum(
                width
                for field, width in widths.items()
                if not hidden.get(field, default_hidden)
            )
            if visible_sum > budget:
                over.append(
                    f"{dashboard_path.name}:{panel.get('id')} "
                    f"w={grid_w} sum={visible_sum} budget={budget}"
                )
    assert not over, "first-window 200% width overflow:\n" + "\n".join(over)


def test_row_cap_contracts_are_unique_and_owned() -> None:
    seen: set[tuple[str, int]] = set()
    for item in first_window_summary_tables():
        key = (str(item["dashboard"]), int(item["id"]))
        assert key not in seen, f"duplicate row-cap contract {key}"
        seen.add(key)
        assert str(item["owner"]).startswith("@")
        assert item["bind"] in {"topk", "limit", "filter", "paginate"}
        max_rows = int(item["max_rows"])
        cap = {3010: 20, 9002: 6, 9423: 9}.get(int(item["id"]), 5)
        assert 1 <= max_rows <= cap


def test_first_window_scope_banners_name_current_range_and_selected_run() -> None:
    """#8923: first-window scope copy must not conflate CURRENT / RANGE / SELECTED RUN."""
    required = {
        "bioetl-overview-v2.json": (
            "SELECT RUN prompts for an exact Run ID",
            "EXPLICIT keeps the requested Run ID",
        ),
        "bioetl-dq-v2.json": ("SELECTED RUN", "TIME RANGE", "never proves this run"),
        "bioetl-incident-v1.json": (
            "PERIOD END SNAPSHOT",
            "TIME RANGE SNAPSHOT",
            "SELECTED SCOPE",
            "GLOBAL Ranked Suspects",
            "Run ID does not filter",
        ),
        "bioetl-run-explorer-v1.json": (
            "Last 20 launches",
            "independent of the time range",
        ),
        "bioetl-control-plane-v1.json": ("Run ID", "Replay Checks"),
    }
    by_name = {path.name: load_dashboard(path) for path in get_dashboard_files()}
    missing: list[str] = []
    for dashboard_name, tokens in required.items():
        dashboard = by_name[dashboard_name]
        first_window = select_first_window_panels(_root_panels(dashboard))
        blob = "\n".join(
            f"{panel.get('title', '')}\n{panel.get('description', '')}\n"
            f"{((panel.get('options') or {}).get('content') or '')}"
            for panel in first_window
            if panel.get("type") in {"text", "table", "stat"}
        )
        for token in tokens:
            if token not in blob:
                missing.append(f"{dashboard_name} missing {token}")
    assert not missing, "first-window scope banners:\n" + "\n".join(missing)
    overview_blob = "\n".join(
        f"{panel.get('title', '')}\n{panel.get('description', '')}\n"
        f"{((panel.get('options') or {}).get('content') or '')}"
        for panel in select_first_window_panels(
            _root_panels(by_name["bioetl-overview-v2.json"])
        )
        if panel.get("type") in {"text", "table"}
    )
    assert "TIME RANGE = Domain Status" not in overview_blob
    assert "SELECT RUN prompts for an exact Run ID" in overview_blob


def test_overview_215_9002_fit_first_window_without_raising_fold() -> None:
    dashboard = load_dashboard(Path("grafana/dashboards/bioetl-overview-v2.json"))
    panels = {p["id"]: p for p in dashboard["panels"]}
    assert 214 not in panels
    assert 215 not in panels
    domains = panels[9002]["gridPos"]
    nav = panels[1000]["gridPos"]
    summary = panels[9603]["gridPos"]
    assert nav == {"x": 0, "y": 0, "w": 24, "h": 2}
    assert summary["y"] == nav["y"] + nav["h"]
    assert domains["y"] == summary["y"] + summary["h"]
    assert 1001 not in panels
    assert "bioetl-nav-subtitle" not in panels[1000]["options"]["content"]
    assert (
        panels[9603]["gridPos"] == ROOT_PANEL_GEOMETRY["bioetl-overview-v2.json"][9603]
    )
    panel = panels[9002]
    assert panel_declared_row_cap(panel) == 6
    assert panel["gridPos"]["y"] + panel["gridPos"]["h"] <= FIRST_WINDOW_Y
    assert panel["options"]["cellHeight"] == "sm"
    assert "presentation_domains" in panels[9002]["targets"][0]["root_selector"]
    assert "/selected-run-status?" in panels[9002]["targets"][0]["url"]
    assert panels[9603]["targets"] == [
        {
            "panelId": 9002,
            "refId": "A",
            "withTransforms": False,
            "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
        }
    ]
    assert panels[9603]["datasource"]["uid"] == "-- Dashboard --"
