"""Cross-board design-coherence gate for the shipped Grafana fleet (#14308).

Every invariant of ``design-consistency.yaml`` compares the five shipped
boards with each other, so a divergence between boards cannot hide behind a
single-board gate.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.integration._dashboard_design_consistency import (
    addressee_of,
    allowed_first_window_cell_gaps,
    first_window_cell_gaps,
    fleet_uids,
    invariant,
    iter_panels,
    link_label_allowlist,
    panel_links,
)
from tests.integration._dashboard_layout_budgets import (
    FIRST_WINDOW_Y,
    LAYOUT_PROFILES,
    allowed_root_gaps,
    layout_dashboard_files,
    load_layout_dashboard,
    mapping_texts,
    root_empty_segments,
    row_children,
    row_expanded_height,
)

pytestmark = pytest.mark.integration

_THIS_TEST = "tests/integration/test_dashboard_design_consistency.py"


def _fleet_dashboards(profile: str) -> list[tuple[str, dict[str, Any]]]:
    """Return the fleet boards of one layout profile."""
    files = {path.name: path for path in layout_dashboard_files(profile)}
    boards: list[tuple[str, dict[str, Any]]] = []
    for uid in fleet_uids():
        name = f"{uid}.json"
        path = files.get(name)
        assert path is not None, f"{profile}: {name} is not shipped"
        boards.append((name, load_layout_dashboard(path)))
    return boards


def _panels_by_id(dashboard: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        int(panel["id"]): panel
        for panel in iter_panels(dashboard.get("panels"))
        if isinstance(panel.get("id"), int)
    }


def test_design_consistency_gate_is_required_in_ci() -> None:
    """The coherence gate must run with the mandatory dashboard checks."""
    workflow = Path(".github/workflows/dashboard-first-window-noscroll.yml").read_text(
        encoding="utf-8"
    )
    tests_workflow = Path(".github/workflows/tests.yml").read_text(encoding="utf-8")
    pre_commit = Path(".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert _THIS_TEST in workflow, (
        "the coherence gate must run in the dashboard workflow"
    )
    assert _THIS_TEST in tests_workflow, "the coherence gate must run in the test lane"
    assert "check-dashboard-design-consistency" in pre_commit
    assert _THIS_TEST in pre_commit


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_state_color_is_a_named_theme_token(profile: str) -> None:
    """DASH-DC-001: a state color never uses a hex literal."""
    from scripts.engineering.qa.check_dashboard_visual_semantics import (
        _state_color_errors,
    )

    errors: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        for panel in iter_panels(dashboard.get("panels")):
            errors.extend(_state_color_errors(Path(name), panel))
    assert not errors, "state color is not a named theme token:\n" + "\n".join(errors)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_verdict_card_declares_its_complete_scale(profile: str) -> None:
    """DASH-DC-002: a verdict card carries every state of its scale."""
    entries = invariant("verdict_scale").get("panels") or []
    assert entries, "the contract must declare the verdict cards"
    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        panels = _panels_by_id(dashboard)
        for entry in entries:
            if entry.get("dashboard") != name:
                continue
            panel = panels.get(int(entry["id"]))
            if panel is None:
                problems.append(f"{name}:id={entry['id']} verdict card is missing")
                continue
            texts = set(mapping_texts(panel))
            for state in entry.get("required_states") or []:
                if str(state) not in texts:
                    problems.append(f"{name}:id={entry['id']} misses state {state!r}")
    assert not problems, "verdict cards with an incomplete scale:\n" + "\n".join(
        problems
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_fleet_shares_one_timezone(profile: str) -> None:
    """DASH-DC-003: one dashboard timezone across the whole fleet."""
    expected = str(invariant("fleet_timezone").get("timezone") or "browser")
    seen: dict[str, Any] = {
        name: dashboard.get("timezone")
        for name, dashboard in _fleet_dashboards(profile)
    }
    wrong = {name: value for name, value in seen.items() if value != expected}
    assert not wrong, f"fleet timezone differs from {expected!r}: {wrong}"


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_panel_title_is_owned_by_one_board(profile: str) -> None:
    """DASH-DC-004: two boards never publish the same panel title."""
    owners: dict[str, set[str]] = {}
    for name, dashboard in _fleet_dashboards(profile):
        for panel in iter_panels(dashboard.get("panels")):
            title = str(panel.get("title") or "").strip()
            if not title:
                continue
            owners.setdefault(title, set()).add(name)
    shared = {
        title: sorted(boards) for title, boards in owners.items() if len(boards) > 1
    }
    assert not shared, "panel titles shared between boards:\n" + "\n".join(
        f"{title} -> {boards}" for title, boards in sorted(shared.items())
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_one_addressee_has_one_canonical_label(profile: str) -> None:
    """DASH-DC-005: one addressee carries one label inside a board."""
    spec = invariant("canonical_link_labels")
    navigation_ids = {
        int(panel_id) for panel_id in spec.get("navigation_surface_panel_ids") or []
    }
    uids = set(fleet_uids())
    allowed = link_label_allowlist()
    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        own_uid = name.removesuffix(".json")
        labels: dict[tuple[str, int, str], set[str]] = {}
        for panel in iter_panels(dashboard.get("panels")):
            if panel.get("id") in navigation_ids:
                continue
            for link in panel_links(panel):
                url = str(link.get("url") or "")
                addressee = addressee_of(url)
                if addressee is None or addressee[0] not in uids:
                    continue
                uid, panel_id = addressee
                if panel_id == 0 and uid == own_uid:
                    # A board-root link to its own board is a row action.
                    continue
                destination = (uid, panel_id, url)
                labels.setdefault(destination, set()).add(str(link.get("title") or ""))
        for (uid, panel_id, _url), titles in sorted(labels.items()):
            if len(titles) <= 1:
                continue
            key = (name, uid, panel_id)
            if key in allowed:
                if sorted(titles) != allowed[key]:
                    problems.append(
                        f"{name} -> {uid}:{panel_id} labels {sorted(titles)} "
                        f"differ from the declared {allowed[key]}"
                    )
                continue
            problems.append(f"{name} -> {uid}:{panel_id} carries {sorted(titles)}")
    assert not problems, "addressees with more than one label:\n" + "\n".join(problems)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_first_window_has_no_empty_grid_band(profile: str) -> None:
    """DASH-DC-006: the first window has no unfilled cell band."""
    spec = invariant("first_window_grid")
    first_window_y = int(spec.get("first_window_y") or FIRST_WINDOW_Y)
    grid_columns = int(spec.get("grid_columns") or 24)
    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        panels = [
            panel
            for panel in dashboard.get("panels") or []
            if isinstance(panel, dict) and isinstance(panel.get("gridPos"), dict)
        ]
        gaps = root_empty_segments(panels)
        expected = allowed_root_gaps(profile, name)
        if gaps != expected:
            problems.append(f"{name}: empty root rows {gaps} differ from {expected}")
        allowed = allowed_first_window_cell_gaps(profile, name)
        for band in first_window_cell_gaps(
            panels,
            first_window_y=first_window_y,
            grid_columns=grid_columns,
        ):
            if band in allowed:
                continue
            problems.append(
                f"{name}: unfilled cells row={band[0]} x={band[1]}..{band[2]}"
            )
    assert not problems, "empty first-window bands:\n" + "\n".join(problems)


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_row_stays_inside_the_ia_budget(profile: str) -> None:
    """DASH-DC-007: a collapsed row stays inside the IA budget."""
    from tests.integration._dashboard_layout_budgets import ia_budget

    budget = ia_budget()
    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        for panel in iter_panels(dashboard.get("panels")):
            if panel.get("type") != "row":
                continue
            children = row_children(panel)
            if len(children) > budget["max_children_per_row"]:
                problems.append(
                    f"{name}:id={panel.get('id')} children={len(children)} "
                    f"> {budget['max_children_per_row']}"
                )
            height = row_expanded_height(panel)
            if height > budget["max_expanded_row_height"]:
                problems.append(
                    f"{name}:id={panel.get('id')} height={height} "
                    f"> {budget['max_expanded_row_height']}"
                )
    assert not problems, (
        "rows outside the information-architecture budget:\n" + "\n".join(problems)
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_answer_panel_has_a_visible_next_step(profile: str) -> None:
    """DASH-DC-008: an answer panel exposes a visible next step."""
    from scripts.ops.observability.grafana._action_affordances import (
        load_action_affordances,
    )

    answer_panels = load_action_affordances().get("answer_panels") or {}
    assert answer_panels, "the action-affordance contract must declare the answers"
    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        panels = _panels_by_id(dashboard)
        for panel_id in answer_panels.get(name) or []:
            panel = panels.get(int(panel_id))
            if panel is None:
                problems.append(f"{name}:id={panel_id} answer panel is missing")
                continue
            visible = [
                str(link.get("title") or "").strip() for link in panel_links(panel)
            ]
            if not any(visible):
                problems.append(
                    f"{name}:id={panel_id} answer panel has no visible link"
                )
    assert not problems, "answer panels without a visible next step:\n" + "\n".join(
        problems
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_operator_header_keeps_shared_navigation_panel(profile: str) -> None:
    """#14704: every shipped board keeps the shared navigation rail and header geometry."""
    header_spec = invariant("first_window_grid").get("header") or {}
    expected_nav = header_spec.get("navigation")
    expected_explorer_scope = (header_spec.get("explorer") or {}).get("scope")
    detail_spec = header_spec.get("detail") or {}
    expected_primary = detail_spec.get("primary")
    expected_right = detail_spec.get("right")
    assert expected_nav, "design-consistency.yaml must declare header.navigation"
    assert expected_explorer_scope, (
        "design-consistency.yaml must declare header.explorer.scope"
    )
    assert expected_primary and expected_right, (
        "design-consistency.yaml must declare header.detail.primary and header.detail.right"
    )

    problems: list[str] = []
    for name, dashboard in _fleet_dashboards(profile):
        panels = _panels_by_id(dashboard)
        nav = panels.get(1000)
        if nav is None:
            problems.append(f"{name}: missing navigation panel 1000")
            continue
        if nav.get("gridPos") != expected_nav:
            problems.append(
                f"{name}: panel 1000 gridPos {nav.get('gridPos')} != {expected_nav}"
            )
        root_grids = [
            panel.get("gridPos")
            for panel in dashboard.get("panels") or []
            if isinstance(panel, dict) and panel.get("id") != 1000
        ]
        if name == "bioetl-run-explorer-v1.json":
            if expected_explorer_scope not in root_grids:
                problems.append(
                    f"{name}: missing explorer scope band {expected_explorer_scope}"
                )
        else:
            if expected_primary not in root_grids:
                problems.append(
                    f"{name}: missing detail primary header band {expected_primary}"
                )
            if expected_right not in root_grids:
                problems.append(
                    f"{name}: missing detail right header band {expected_right}"
                )
    assert not problems, f"{profile} operator header geometry drift:\n" + "\n".join(
        problems
    )
