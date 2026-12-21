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
"""Mandatory DASH-FIT-004 gate: no internal scroll on any first-window panel.

Required on every code, test, or documentation change (dedicated CI workflow
``dashboard-first-window-noscroll.yml``, Tests semantic gate, and pre-push).
Applies to every root non-row panel with ``gridPos.y < FIRST_WINDOW_Y``, not
only text/stat/table. Overflow-clip is not a fix. Allowlist must stay empty.
"""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

from tests.integration._dashboard_layout_budgets import (
    FIRST_LOAD_Y_MAX,
    FIRST_WINDOW_CONTAINMENT_TYPES,
    FIRST_WINDOW_OVERFLOW_ALLOWLIST,
    FIRST_WINDOW_Y,
    LAYOUT_PROFILES,
    HORIZONTAL_SCROLL_ALLOWLIST,
    STRADDLE_ALLOWLIST,
    is_first_window_panel,
    layout_dashboard_files,
    load_layout_dashboard,
    select_first_window_panels,
)
from tests.integration._grafana_test_support import (
    get_dashboard_files,
    load_dashboard,
)

pytestmark = pytest.mark.integration

_OVERFLOW_RE = re.compile(r"overflow(?:-[xy])?\s*:\s*(auto|scroll|hidden)", re.I)
_NAV_MARKERS = ("bioetl-nav", "Navigate Dashboards")
_WORKFLOW = Path(".github/workflows/dashboard-first-window-noscroll.yml")
_TESTS_WORKFLOW = Path(".github/workflows/tests.yml")
_PRE_COMMIT = Path(".pre-commit-config.yaml")
_THIS_TEST = "tests/integration/test_dashboard_first_window_noscroll.py"


def _root_panels(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [panel for panel in dashboard.get("panels") or [] if isinstance(panel, dict)]


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_visual_fold_and_first_load_have_distinct_boundaries(profile: str) -> None:
    """#15091: area fills and first-window fit both end at y=16."""
    for y in (15, 16, 17, 18, 27, 28):
        panel = {"type": "table", "gridPos": {"y": y}}
        assert is_first_window_panel(panel) == (y == 15)
        assert is_first_window_panel(panel, first_window_y=FIRST_LOAD_Y_MAX) == (y < 28)
        assert not is_first_window_panel({**panel, "type": "row"})
    for path in layout_dashboard_files(profile):
        panels = _root_panels(load_layout_dashboard(path))
        assert select_first_window_panels(panels) == [
            p for p in panels if p.get("type") != "row" and p["gridPos"]["y"] < 16
        ]
    rules = Path("docs/00-project/RULES.md").read_text(encoding="utf-8")
    audit_prompt = Path(
        "docs/00-project/ai/prompts/library/audit/grafana-layout.md"
    ).read_text(encoding="utf-8")
    assert "`gridPos.y < FIRST_WINDOW_Y` = `16`" in rules
    assert "`FIRST_LOAD_Y_MAX` = `28`" in rules
    assert "`y < FIRST_WINDOW_Y` (`16`)" in audit_prompt


def test_bounded_incident_comparisons_show_three_rows_without_pagination() -> None:
    """The overview presents the first three rows without moving through pages."""
    source = next(
        path for path in get_dashboard_files() if path.stem == "bioetl-incident-v1"
    )
    incident = load_dashboard(source)
    for panel in (panel for panel in incident["panels"] if panel["id"] in {2005, 2010}):
        assert panel["options"]["footer"]["enablePagination"] is False
        assert panel["options"]["cellHeight"] == "sm"
        assert panel["transformations"][-1] == {
            "id": "limit",
            "options": {"limitField": 3},
        }


def _html_content(panel: dict[str, Any]) -> str:
    options = panel.get("options")
    if not isinstance(options, dict):
        return ""
    content = options.get("content")
    return content if isinstance(content, str) else ""


def _is_nav_panel(panel: dict[str, Any]) -> bool:
    html = _html_content(panel)
    title = str(panel.get("title") or "")
    return any(marker in html or marker in title for marker in _NAV_MARKERS)


def _is_nav_spacer(kind: str, html: str, match_start: int, match_end: int) -> bool:
    window = html[max(0, match_start - 120) : match_end + 80]
    compact = re.sub(r"\s+", "", window)
    return (
        kind == "hidden"
        and "height:0" in compact
        and ("aria-hidden" in window or "flex:11 100%" in compact)
    )


def _json_overflow_hits(payload: object, prefix: str) -> list[str]:
    hits: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            path = f"{prefix}.{key}"
            key_l = str(key).lower()
            if "overflow" in key_l and str(value).lower() in {
                "auto",
                "scroll",
                "hidden",
            }:
                hits.append(f"{path}={value}")
            hits.extend(_json_overflow_hits(value, path))
    elif isinstance(payload, list):
        for index, item in enumerate(payload):
            hits.extend(_json_overflow_hits(item, f"{prefix}[{index}]"))
    return hits


def _first_window_scroll_violations(path: Path, dashboard: dict[str, Any]) -> list[str]:
    violations: list[str] = []
    first_window = select_first_window_panels(_root_panels(dashboard))
    if not first_window:
        return [f"{path.name}: no first-window panels"]
    for panel in first_window:
        panel_id = panel.get("id")
        grid = panel.get("gridPos") or {}
        bottom = int(grid.get("y", 0)) + int(grid.get("h", 0))
        if bottom > FIRST_WINDOW_Y and (path.name, panel_id) not in STRADDLE_ALLOWLIST:
            violations.append(
                f"{path.name}:id={panel_id} first-window bottom "
                f"{bottom} > FIRST_WINDOW_Y={FIRST_WINDOW_Y}"
            )
        html = _html_content(panel)
        for match in _OVERFLOW_RE.finditer(html):
            kind = match.group(1).lower()
            if _is_nav_spacer(kind, html, match.start(), match.end()):
                continue
            violations.append(
                f"{path.name}:id={panel_id} first-window overflow:{kind} "
                f"at html[{match.start()}]"
            )
        if html and "white-space:nowrap" in html and not _is_nav_panel(panel):
            violations.append(
                f"{path.name}:id={panel_id} first-window nowrap risks scroll"
            )
        for hit in _json_overflow_hits(
            {
                "options": panel.get("options"),
                "fieldConfig": panel.get("fieldConfig"),
            },
            "panel",
        ):
            if "overflow" in hit and "hidden" in hit.lower():
                violations.append(
                    f"{path.name}:id={panel_id} overflow-clip is not a FIT-004 fix: {hit}"
                )
            elif "overflow" in hit:
                violations.append(
                    f"{path.name}:id={panel_id} first-window JSON overflow: {hit}"
                )
    return violations


@pytest.mark.parametrize(
    "dashboard_path",
    tuple(
        path for profile in LAYOUT_PROFILES for path in layout_dashboard_files(profile)
    ),
    ids=lambda path: f"{path.parent.name}/{path.stem}",
)
def test_first_window_has_no_internal_scroll(dashboard_path: Path) -> None:
    """Every first-window panel on this dashboard must not declare internal scroll."""
    dashboard = load_layout_dashboard(dashboard_path)
    first_window = select_first_window_panels(_root_panels(dashboard))
    assert first_window, f"{dashboard_path.name} has no first-window panels"
    assert all(is_first_window_panel(panel) for panel in first_window)
    violations = _first_window_scroll_violations(dashboard_path, dashboard)
    assert not violations, "first-window scroll:\n" + "\n".join(violations)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_catalog_retry_wraps_with_status_and_preserves_scope(profile: str) -> None:
    """#14370: keep the timestamp and its action together even without a browser."""
    for path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(path)
        panel = next(p for p in dashboard["panels"] if p.get("id") == 1000)
        nav = ElementTree.fromstring(_html_content(panel))
        (group,) = nav.findall("./*[@class='bioetl-run-catalog']")
        (badge,) = group.findall("./*[@class='bioetl-run-catalog-status']")
        (retry,) = group.findall("./a[@class='bioetl-run-catalog-retry']")
        assert badge.text == "${selector_catalog_availability:text}", path.name
        assert retry.text == "Retry" and retry.get("tabindex", "0") == "0", path.name
        assert "margin-left:auto" in group.attrib["style"], path.name


def test_first_window_overflow_allowlists_stay_empty() -> None:
    assert FIRST_WINDOW_OVERFLOW_ALLOWLIST == {}
    assert HORIZONTAL_SCROLL_ALLOWLIST == {}


def test_page_scroll_catalog_still_rejects_internal_overflow() -> None:
    """The operator's page-scroll decision does not permit inner scroll/clip."""
    path = Path("grafana/dashboards/bioetl-run-explorer-v1.json")
    dashboard = deepcopy(load_dashboard(path))
    panel = next(p for p in dashboard["panels"] if p["id"] == 3010)
    assert not _first_window_scroll_violations(path, dashboard)
    panel["options"]["overflowY"] = "scroll"
    assert any(
        "JSON overflow" in hit
        for hit in _first_window_scroll_violations(path, dashboard)
    )


@pytest.mark.parametrize("profile", ("dashboards", "dashboards-adaptive"))
def test_service_dashboard_rows_fit_the_first_window(profile: str) -> None:
    for name in ("grafana-metrics.json", "prometheus-2-0-stats.json"):
        path = Path("grafana") / profile / "service" / name
        dashboard = load_dashboard(path)
        for panel in select_first_window_panels(_root_panels(dashboard)):
            grid = panel["gridPos"]
            assert grid["y"] + grid["h"] <= FIRST_WINDOW_Y, (name, panel["id"])


def test_twenty_row_catalog_has_native_row_capacity_without_pagination() -> None:
    """36px Grafana small rows need actual panel space, not just a limit=20 URL."""
    from tests.integration._dashboard_layout_budgets import panel_declared_row_cap

    for profile in ("dashboards", "dashboards-adaptive"):
        path = Path(f"grafana/{profile}/bioetl-run-explorer-v1.json")
        panel = next(p for p in load_dashboard(path)["panels"] if p["id"] == 3010)
        assert panel_declared_row_cap(panel) == 20
        assert panel["options"]["cellHeight"] == "sm"
        assert not panel["options"].get("enablePagination", False)
        assert not panel["options"].get("footer", {}).get("enablePagination", False)
        # Grafana grid: 30px row + 8px gutter, no trailing gutter. Reserve
        # 64px for a wrapped header and 40px for panel title/body chrome.
        panel_px = panel["gridPos"]["h"] * 38 - 8
        assert panel_px >= 20 * 36 + 64 + 40


def test_containment_types_cover_every_shipped_first_window_panel() -> None:
    present: set[str] = set()
    for path in get_dashboard_files():
        dashboard = load_dashboard(path)
        for panel in select_first_window_panels(_root_panels(dashboard)):
            present.add(str(panel.get("type") or ""))
    missing = sorted(present.difference(FIRST_WINDOW_CONTAINMENT_TYPES))
    assert not missing, (
        "first_window_containment_types must include every first-window panel "
        f"type: {missing}"
    )


def test_first_window_noscroll_gate_is_required_on_code_tests_and_docs() -> None:
    """The gate must run on code, test, and documentation changes — not only JSON."""
    workflow = _WORKFLOW.read_text(encoding="utf-8")
    tests_workflow = _TESTS_WORKFLOW.read_text(encoding="utf-8")
    pre_commit = _PRE_COMMIT.read_text(encoding="utf-8")
    assert _WORKFLOW.is_file(), "dedicated no-scroll workflow is missing"
    assert "paths-ignore:" not in workflow
    assert "paths:" not in workflow.split("jobs:", maxsplit=1)[0]
    assert _THIS_TEST.replace("\\", "/") in workflow
    assert "test_dashboard_first_window_noscroll.py" in tests_workflow
    assert "check-dashboard-first-window-noscroll" in pre_commit
    assert "test_dashboard_first_window_noscroll.py" in pre_commit
    hook = pre_commit[pre_commit.index("check-dashboard-first-window-noscroll") :]
    hook = hook.split("- id:", maxsplit=1)[0]
    assert "src/" in hook
    assert "tests/" in hook
    assert "docs/" in hook
