"""AUD-GF-001: profile-aware data-bearing classification and density report."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.engineering.qa.dashboard_data_bearing import (
    classify_data_bearing,
    index_panels_by_id,
    is_data_bearing,
    iter_panels,
    nonstandard_mechanisms,
)
from tests.integration._dashboard_layout_budgets import (
    LAYOUT_PROFILES,
    layout_dashboard_files,
)
from tests.integration.test_dashboard_presentation_requirements import (
    EXPECTED_OPERATOR_GROUPS,
    MIN_DATA_AREA_DENSITY,
    MIN_DATA_COUNT_DENSITY,
    _panel_area,
    _row_density,
)

pytestmark = pytest.mark.integration

# Tip-locked Adaptive nonstandard surfaces (empty host targets; plugin sources).
EXPECTED_ADAPTIVE_NONSTANDARD = {
    ("bioetl-control-plane-v1.json", 9422, "replayVerdict.requestHref"),
    ("bioetl-incident-v1.json", 9401, "currentView.queries"),
    ("bioetl-incident-v1.json", 2010, "currentView.queries"),
    ("bioetl-incident-v1.json", 2005, "currentView.queries"),
    ("bioetl-incident-v1.json", 9102, "currentView.queries"),
    ("bioetl-incident-v1.json", 907, "currentView.queries"),
    ("bioetl-incident-v1.json", 9491, "currentView.queries"),
    ("bioetl-incident-v1.json", 22010, "currentView.queries"),
    ("bioetl-incident-v1.json", 22005, "currentView.queries"),
    ("bioetl-incident-v1.json", 22011, "currentView.queries"),
    ("bioetl-incident-v1.json", 22012, "currentView.queries"),
    ("bioetl-incident-v1.json", 9701, "currentView.queries"),
    ("bioetl-incident-v1.json", 18940, "currentView.queries"),
    ("bioetl-incident-v1.json", 9101, "currentView.queries"),
    ("bioetl-incident-v1.json", 2460, "currentView.queries"),
    ("bioetl-incident-v1.json", 16, "currentView.queries"),
    ("bioetl-incident-v1.json", 891, "currentView.queries"),
    ("bioetl-incident-v1.json", 892, "currentView.queries"),
    ("bioetl-incident-v1.json", 893, "currentView.queries"),
    ("bioetl-incident-v1.json", 2461, "currentView.queries"),
    ("bioetl-overview-v2.json", 9605, "currentView.queries"),
    ("bioetl-overview-v2.json", 9606, "currentView.queries"),
    ("bioetl-overview-v2.json", 2005, "currentView.queries"),
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_operator_groups_cover_both_profiles_with_unweakened_floors() -> None:
    rows: list[str] = []
    for profile in LAYOUT_PROFILES:
        for path in layout_dashboard_files(profile):
            dashboard = _load(path)
            panels_by_id = index_panels_by_id(dashboard.get("panels"))
            for row in dashboard.get("panels") or []:
                if not isinstance(row, dict) or row.get("type") != "row":
                    continue
                area_density, count_density = _row_density(
                    row, panels_by_id=panels_by_id
                )
                assert area_density >= MIN_DATA_AREA_DENSITY
                assert count_density >= MIN_DATA_COUNT_DENSITY
                assert MIN_DATA_AREA_DENSITY == 0.60
                assert MIN_DATA_COUNT_DENSITY == 0.50
                rows.append(
                    f"{profile}\t{path.name}\t{row.get('id')}\t{row.get('title')}\t"
                    f"{area_density:.3f}\t{count_density:.3f}"
                )
    assert len(rows) == EXPECTED_OPERATOR_GROUPS


def test_adaptive_nonstandard_panels_use_plugin_mechanisms() -> None:
    observed: set[tuple[str, int, str]] = set()
    effective = 0
    for path in layout_dashboard_files("adaptive"):
        dashboard = _load(path)
        panels_by_id = index_panels_by_id(dashboard.get("panels"))
        panels = [
            panel
            for panel in iter_panels(dashboard.get("panels"))
            if panel.get("type") != "row"
        ]
        for panel in panels:
            if is_data_bearing(panel, panels_by_id=panels_by_id):
                effective += 1
        for panel, mechanisms in nonstandard_mechanisms(
            panels, panels_by_id=panels_by_id
        ):
            panel_id = panel.get("id")
            assert isinstance(panel_id, int)
            assert len(mechanisms) == 1
            observed.add((path.name, panel_id, mechanisms[0]))
    assert observed == EXPECTED_ADAPTIVE_NONSTANDARD
    assert len(observed) == 23
    # Tip composition on current main: 112 effective data-bearing panels per
    # full profile (canonical and adaptive). The 17.12 audit figure of 141 was
    # measured on fea17d2; composition is unchanged by this control fix.
    assert effective == 112


def test_canonical_has_no_adaptive_only_mechanisms() -> None:
    for path in layout_dashboard_files("canonical"):
        dashboard = _load(path)
        panels_by_id = index_panels_by_id(dashboard.get("panels"))
        panels = [
            panel
            for panel in iter_panels(dashboard.get("panels"))
            if panel.get("type") != "row"
        ]
        assert nonstandard_mechanisms(panels, panels_by_id=panels_by_id) == []
        for panel in panels:
            verdict = classify_data_bearing(panel, panels_by_id=panels_by_id)
            assert "currentView.queries" not in verdict.mechanisms
            assert "replayVerdict.requestHref" not in verdict.mechanisms


def test_density_group_report_lists_all_operator_groups() -> None:
    """Acceptance evidence helper: 38 groups with area/count densities."""
    report_lines = [
        "profile\tdashboard\trow_id\ttitle\tarea\tcount\tdata_children\tchildren"
    ]
    for profile in LAYOUT_PROFILES:
        for path in layout_dashboard_files(profile):
            dashboard = _load(path)
            panels_by_id = index_panels_by_id(dashboard.get("panels"))
            for row in dashboard.get("panels") or []:
                if not isinstance(row, dict) or row.get("type") != "row":
                    continue
                children = [
                    panel
                    for panel in row.get("panels", [])
                    if isinstance(panel, dict) and panel.get("type") != "row"
                ]
                data_children = [
                    panel
                    for panel in children
                    if is_data_bearing(panel, panels_by_id=panels_by_id)
                ]
                total_area = sum(_panel_area(panel) for panel in children)
                data_area = sum(_panel_area(panel) for panel in data_children)
                area = data_area / total_area if total_area else 0.0
                count = (
                    len(data_children) / len(children) if children else 0.0
                )
                report_lines.append(
                    f"{profile}\t{path.name}\t{row.get('id')}\t{row.get('title')}\t"
                    f"{area:.3f}\t{count:.3f}\t{len(data_children)}\t{len(children)}"
                )
    assert len(report_lines) == EXPECTED_OPERATOR_GROUPS + 1
    artifact = Path("/opt/cursor/artifacts/aud-gf-001-density-groups.tsv")
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    assert artifact.is_file()
