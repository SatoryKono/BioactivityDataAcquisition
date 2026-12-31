"""Information-architecture gates for the shipped Grafana fleet (#14307, DES-011).

1. A collapsed row never hides more child panels than the contracted budget.
2. A collapsed row never expands beyond the contracted height.
3. The Incident fleet shelf keeps every panel across its themed rows, and each
   themed row owns exactly the panels its theme contract lists.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import pytest

from scripts.ops.observability.grafana._incident_fleet_rows import FLEET_ROW_THEMES
from tests.integration._dashboard_layout_budgets import (
    IA_ROW_CHILDREN_ALLOWLIST,
    IA_ROW_HEIGHT_ALLOWLIST,
    LAYOUT_PROFILES,
    ia_budget,
    layout_dashboard_files,
    load_layout_dashboard,
    row_children,
    row_expanded_height,
)

pytestmark = pytest.mark.integration

INCIDENT_DASHBOARD = "bioetl-incident-v1.json"
# The audit measured 69 fleet panels behind one collapsed header; the split
# keeps the same set, so the count is the regression anchor.
EXPECTED_FLEET_PANELS = 69


def _rows(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        panel
        for panel in dashboard.get("panels") or []
        if isinstance(panel, dict) and panel.get("type") == "row"
    ]


def _collapsed_rows(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in _rows(dashboard) if row.get("collapsed") is True]


@pytest.mark.parametrize("grid", [None, {"h": 3}, {"y": 1}, {"y": 1, "h": 0}])
def test_expanded_height_reports_missing_or_invalid_geometry(
    grid: dict[str, int] | None,
) -> None:
    row = {"id": 8808, "panels": [{"id": 8217, "gridPos": grid}]}
    with pytest.raises(AssertionError, match="row id=8808, panel id=8217"):
        row_expanded_height(row)


def _incident_dashboard(profile: str) -> dict[str, Any]:
    path = next(
        path
        for path in layout_dashboard_files(profile)
        if path.name == INCIDENT_DASHBOARD
    )
    return load_layout_dashboard(path)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_stage_progress_reserves_space_for_comparison(profile: str) -> None:
    """At 1366x768 and 200% zoom, h=7 showed one of 126 stages at a time."""
    row = next(
        r for r in _collapsed_rows(_incident_dashboard(profile)) if r["id"] == 8813
    )
    panel = next(p for p in row_children(row) if p["id"] == 2460)
    assert panel["gridPos"]["h"] >= 9


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_incident_detail_rows_fill_each_grid_band(profile: str) -> None:
    """Expanded incident rows should leave no internal gaps or overlaps."""
    for row in _collapsed_rows(_incident_dashboard(profile)):
        grids = [panel["gridPos"] for panel in row_children(row)]
        top = min(grid["y"] for grid in grids)
        bottom = max(grid["y"] + grid["h"] for grid in grids)
        for y in range(top, bottom):
            columns = [
                x
                for grid in grids
                if grid["y"] <= y < grid["y"] + grid["h"]
                for x in range(grid["x"], grid["x"] + grid["w"])
            ]
            assert sorted(columns) == list(range(24)), (profile, row["id"], y)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_no_row_hides_more_panels_than_the_ia_budget(profile: str) -> None:
    """DASH-IA-001: a collapsed row stays inside the child-panel budget."""
    budget = ia_budget()["max_children_per_row"]
    offenders: list[str] = []
    for path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(path)
        for row in _collapsed_rows(dashboard):
            children = len(row_children(row))
            if children <= budget:
                continue
            key = (path.name, int(row.get("id") or -1))
            if key in IA_ROW_CHILDREN_ALLOWLIST:
                continue
            offenders.append(f"{path.name}:id={row.get('id')} children={children}")
    assert not offenders, "rows above the child-panel budget:\n" + "\n".join(offenders)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_no_row_expands_beyond_the_ia_budget(profile: str) -> None:
    """DASH-IA-001: expanding one theme stays inside the height budget."""
    budget = ia_budget()["max_expanded_row_height"]
    offenders: list[str] = []
    for path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(path)
        for row in _collapsed_rows(dashboard):
            height = row_expanded_height(row)
            if height <= budget:
                continue
            key = (path.name, int(row.get("id") or -1))
            if key in IA_ROW_HEIGHT_ALLOWLIST:
                continue
            offenders.append(f"{path.name}:id={row.get('id')} height={height}")
    assert not offenders, "rows above the expanded-height budget:\n" + "\n".join(
        offenders
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_ia_allowlist_entries_are_still_needed(profile: str) -> None:
    """An allowlist entry that no longer exceeds its budget is stale."""
    budget = ia_budget()
    stale: list[str] = []
    for path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(path)
        for row in _collapsed_rows(dashboard):
            key = (path.name, int(row.get("id") or -1))
            if key in IA_ROW_CHILDREN_ALLOWLIST and (
                len(row_children(row)) <= budget["max_children_per_row"]
            ):
                stale.append(f"{path.name}:id={row.get('id')} children")
            if key in IA_ROW_HEIGHT_ALLOWLIST and (
                row_expanded_height(row) <= budget["max_expanded_row_height"]
            ):
                stale.append(f"{path.name}:id={row.get('id')} height")
    assert not stale, "stale IA allowlist entries:\n" + "\n".join(stale)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_ia_allowlist_entries_name_existing_rows(profile: str) -> None:
    """Every IA allowlist key must name a row that exists in the profile."""
    known = {
        (path.name, int(row.get("id") or -1))
        for path in layout_dashboard_files(profile)
        for row in _collapsed_rows(load_layout_dashboard(path))
    }
    orphans = sorted(
        (IA_ROW_CHILDREN_ALLOWLIST.keys() | IA_ROW_HEIGHT_ALLOWLIST.keys()) - known
    )
    assert not orphans, f"IA allowlist keys match no row: {orphans}"


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_incident_fleet_keeps_every_panel_across_the_themed_rows(
    profile: str,
) -> None:
    """DASH-IA-001: the split preserves the fleet panel set exactly."""
    dashboard = _incident_dashboard(profile)
    rows = {int(row["id"]): row for row in _rows(dashboard)}
    panels: list[int] = []
    for theme in FLEET_ROW_THEMES:
        row = rows.get(theme.row_id)
        assert row is not None, f"row {theme.row_id} is missing"
        assert row.get("collapsed") is True, f"row {theme.row_id} must be collapsed"
        children = row_children(row)
        owned = {int(child["id"]) for child in children}
        assert owned == set(theme.panel_ids), (
            f"row {theme.row_id} owns {sorted(owned)} "
            f"instead of {sorted(theme.panel_ids)}"
        )
        panels.extend(int(child["id"]) for child in children)
    assert len(panels) == EXPECTED_FLEET_PANELS
    assert len(set(panels)) == EXPECTED_FLEET_PANELS


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_incident_fleet_bands_fill_the_24_column_grid(profile: str) -> None:
    """DASH-IA-001: every themed fleet row keeps the F-24 width-fill rule."""
    dashboard = _incident_dashboard(profile)
    rows = {int(row["id"]): row for row in _rows(dashboard)}
    offenders: list[str] = []
    for theme in FLEET_ROW_THEMES:
        row = rows.get(theme.row_id)
        assert row is not None, f"row {theme.row_id} is missing"
        bands: dict[int, int] = defaultdict(int)
        for child in row_children(row):
            grid = child.get("gridPos") or {}
            bands[int(grid.get("y") or 0)] += int(grid.get("w") or 0)
        assert bands, f"row {theme.row_id} has no children"
        for y, width in sorted(bands.items()):
            if width != 24:
                offenders.append(
                    f"{INCIDENT_DASHBOARD}:id={theme.row_id} y={y} width={width}"
                )
    assert not offenders, "fleet bands that do not sum to 24:\n" + "\n".join(offenders)
