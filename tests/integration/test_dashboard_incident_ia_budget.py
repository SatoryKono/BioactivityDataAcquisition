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


def _child_panels(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [child for child in row.get("panels") or [] if isinstance(child, dict)]


def _expanded_height(row: dict[str, Any]) -> int:
    """Grid rows the row occupies once the operator expands it."""
    spans: list[tuple[int, int]] = []
    for child in _child_panels(row):
        grid = child.get("gridPos")
        if not isinstance(grid, dict):
            continue
        y = grid.get("y")
        h = grid.get("h")
        if y is None or h is None:
            continue
        try:
            y_int = int(y)
            h_int = int(h)
        except (TypeError, ValueError):
            continue
        spans.append((y_int, y_int + h_int))
    if not spans:
        return 0
    return max(end for _, end in spans) - min(start for start, _ in spans)


def _incident_dashboard(profile: str) -> dict[str, Any]:
    path = next(
        path
        for path in layout_dashboard_files(profile)
        if path.name == INCIDENT_DASHBOARD
    )
    return load_layout_dashboard(path)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_no_row_hides_more_panels_than_the_ia_budget(profile: str) -> None:
    """DASH-IA-001: a collapsed row stays inside the child-panel budget."""
    budget = ia_budget()["max_children_per_row"]
    offenders: list[str] = []
    for path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(path)
        for row in _rows(dashboard):
            if row.get("collapsed") is not True:
                continue
            children = len(_child_panels(row))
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
        for row in _rows(dashboard):
            if row.get("collapsed") is not True:
                continue
            height = _expanded_height(row)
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
        for row in _rows(dashboard):
            key = (path.name, int(row.get("id") or -1))
            if key in IA_ROW_CHILDREN_ALLOWLIST and (
                len(_child_panels(row)) <= budget["max_children_per_row"]
            ):
                stale.append(f"{path.name}:id={row.get('id')} children")
            if key in IA_ROW_HEIGHT_ALLOWLIST and (
                _expanded_height(row) <= budget["max_expanded_row_height"]
            ):
                stale.append(f"{path.name}:id={row.get('id')} height")
    assert not stale, "stale IA allowlist entries:\n" + "\n".join(stale)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_ia_allowlist_entries_name_existing_rows(profile: str) -> None:
    """Every IA allowlist key must name a row that exists in the profile."""
    known = {
        (path.name, int(row.get("id") or -1))
        for path in layout_dashboard_files(profile)
        for row in _rows(load_layout_dashboard(path))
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
        children = _child_panels(row)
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
        for child in _child_panels(row):
            grid = child.get("gridPos") or {}
            bands[int(grid.get("y") or 0)] += int(grid.get("w") or 0)
        assert bands, f"row {theme.row_id} has no children"
        for y, width in sorted(bands.items()):
            if width != 24:
                offenders.append(
                    f"{INCIDENT_DASHBOARD}:id={theme.row_id} y={y} width={width}"
                )
    assert not offenders, "fleet bands that do not sum to 24:\n" + "\n".join(offenders)
