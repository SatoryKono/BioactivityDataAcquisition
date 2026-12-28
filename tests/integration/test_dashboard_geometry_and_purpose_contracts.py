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
"""Geometry & purpose regression locks for shipped Grafana dashboards.

Enforced: DASH-LAYOUT-003/004, DASH-FIT-001/002/003/004/005, DASH-COPY-003/004/005/006/007,
DASH-PERF-003.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

import pytest
import yaml

from tests.integration._dashboard_layout_budgets import (
    BANNED_TITLE_TOKENS,
    CANONICAL_ACTION_VERBS,
    DATA_PANEL_TYPES,
    FIRST_LOAD_Y_MAX,
    FIRST_SCREEN_MAX_PANELS,
    FIRST_SCREEN_SHELL_PANELS,
    FIRST_WINDOW_Y,
    LAYOUT_PROFILES,
    MIN_HEIGHT_ALLOWLIST,
    PENDING_ACTION_VERBS,
    PERFORMANCE_BUDGETS_PATH,
    SCALAR_DENSITY_ALLOWLIST,
    SCALAR_DENSITY_ENFORCED_UIDS,
    SCALAR_DENSITY_TYPES,
    SHELL_TITLES,
    STRADDLE_ALLOWLIST,
    VIEWPORT_ROWS,
    answer_panels,
    first_window_summary_tables,
    is_first_screen_budget_panel,
    is_first_window_panel,
    is_first_window_verdict_card,
    layout_dashboard_files,
    load_layout_dashboard,
    root_panel_geometry,
    min_height_for,
    select_first_screen_budget_panels,
    service_files,
    title_leading_verb,
    trust_gate_keys,
)
from tests.integration._dashboard_requirement_coverage import (
    SECTION_71_TITLE_LOCK_PANEL_IDS,
    section_7_1_answer_panel_tuples,
    section_71_title_parity_violations,
)
from tests.integration._grafana_test_support import (
    panel_title_without_clock,
    get_dashboard_files,
    get_dashboard_panels,
    load_dashboard,
    panel_base_title,
)

from scripts.engineering.qa import report_dashboard_scalar_density as scalar_report
from scripts.engineering.qa.dashboard_data_bearing import (
    classify_data_bearing,
    index_panels_by_id,
    iter_promql_expressions,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("panel_id, query_count", [(9102, 4), (9491, 5)])
def test_incident_coverage_reduction_survives_current_profile_projection(
    panel_id: int, query_count: int
) -> None:
    path = next(p for p in get_dashboard_files() if p.stem == "bioetl-incident-v1")
    native = next(
        p for p in get_dashboard_panels(load_dashboard(path)) if p["id"] == panel_id
    )
    reduction = [
        {
            "id": "reduce",
            "options": {"reducers": ["lastNotNull"], "mode": "reduceFields"},
        }
    ]
    assert native["type"] == "stat"
    assert native["gridPos"]["h"] == 8
    assert len(native["targets"]) == query_count
    assert all(t["instant"] is True and not t.get("hide") for t in native["targets"])
    # Preserve one lastNotNull result per field, including NaN and empty fields,
    # before displaying individual rows; do not rewrite the status mappings.
    assert native["transformations"] == reduction
    assert native["options"]["reduceOptions"] == {
        "calcs": ["lastNotNull"],
        "fields": "",
        "values": True,
    }
    assert native["fieldConfig"]["defaults"]["noValue"] == "UNKNOWN"
    adaptive = load_dashboard(path.parent.parent / "dashboards-adaptive" / path.name)
    current = next(p for p in get_dashboard_panels(adaptive) if p["id"] == panel_id)
    assert current["type"] == "bioetl-selectorshell-panel"
    assert current["options"]["viewMode"] == "current"
    view = current["options"]["currentView"]
    assert view["pluginId"] == "stat"
    assert view["queries"] == native["targets"]
    assert view["transformations"] == reduction
    assert view["options"] == {
        key: value
        for key, value in native["options"].items()
        if key != "bioetlCurrentPresentation"
    }
    assert current["fieldConfig"] == native["fieldConfig"]
    assert current["targets"] == []
    assert current["transformations"] == []


_RANGE_RE = re.compile(r"\$__range|\$\{__range")


def _grid(panel: dict[str, Any]) -> dict[str, Any]:
    grid = panel.get("gridPos")
    return grid if isinstance(grid, dict) else {}


def _walk_with_parent(panels: list[Any], parent: dict[str, Any] | None = None):
    for panel in panels or []:
        if not isinstance(panel, dict):
            continue
        yield panel, parent
        if panel.get("type") == "row":
            nested = panel.get("panels") or []
            if isinstance(nested, list):
                yield from _walk_with_parent(nested, panel)


# --- DASH-LAYOUT-003: row header height is exactly 1 -----------------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_row_headers_are_single_grid_unit(profile: str) -> None:
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") != "row":
                continue
            height = _grid(panel).get("h")
            assert height == 1, (
                f"{dashboard_path.name}: row {panel.get('title')!r} must have "
                f"gridPos.h == 1 (Grafana row header), got {height!r}"
            )


# --- DASH-LAYOUT-004: type-aware minimum height ----------------------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_panels_meet_type_aware_minimum_height(profile: str) -> None:
    summary_heights = {
        (item["dashboard"], item["id"]): item["min_height"]
        for item in first_window_summary_tables()
        if "min_height" in item
    }
    violations: list[str] = []
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        for panel, parent in _walk_with_parent(dashboard.get("panels") or []):
            panel_type = panel.get("type")
            if not isinstance(panel_type, str):
                continue
            nested = parent is not None
            minimum = min_height_for(panel_type, nested=nested)
            if minimum is None:
                continue
            key = (dashboard_path.name, panel.get("id"))
            if panel_type == "table" and not nested and is_first_window_panel(panel):
                minimum = summary_heights.get(key, minimum)
            if key in MIN_HEIGHT_ALLOWLIST:
                continue
            height = _grid(panel).get("h")
            if not isinstance(height, int) or height < minimum:
                scope = "nested" if nested else "root"
                violations.append(
                    f"{dashboard_path.name}: {panel.get('title')!r} "
                    f"(id={panel.get('id')}, type={panel_type}, {scope}) "
                    f"h={height!r} < {minimum}"
                )
    assert not violations, "type-aware minimum height failures:\n" + "\n".join(
        violations
    )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_matching_slot_cannot_lower_stat_minimum(
    profile: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A matching two-row slot passes geometry but must fail DASH-LAYOUT-004."""
    path = next(
        path
        for path in layout_dashboard_files(profile)
        if path.name == "bioetl-dq-v2.json"
    )
    slot = {"x": 0, "y": 0, "w": 16, "h": 2}
    panel = {"id": 9400, "type": "stat", "title": "Status", "gridPos": slot}
    monkeypatch.setattr(f"{__name__}.layout_dashboard_files", lambda _: [path])
    monkeypatch.setattr(
        f"{__name__}.load_layout_dashboard", lambda _: {"panels": [panel]}
    )
    monkeypatch.setattr(
        f"{__name__}.root_panel_geometry", lambda _: {path.name: {9400: slot}}
    )
    test_contracted_root_panel_geometry(profile)
    with pytest.raises(AssertionError, match=r"id=9400, type=stat, root.*h=2 < 3"):
        test_panels_meet_type_aware_minimum_height(profile)


# --- DASH-COPY-005a: unique panel titles within a dashboard -----------------


def test_panel_titles_are_unique_within_each_dashboard() -> None:
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        seen: dict[str, int] = {}
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") == "row":
                continue
            title = panel.get("title")
            if not isinstance(title, str) or not title.strip():
                continue
            base = panel_base_title(panel)
            assert base not in seen, (
                f"{dashboard_path.name}: duplicate panel title {base!r} "
                f"(ids {seen.get(base)} and {panel.get('id')}) — ambiguous purpose"
            )
            seen[base] = panel.get("id")


# --- DASH-COPY-005b: non-empty, non-placeholder titles ----------------------


def test_content_panels_have_meaningful_titles() -> None:
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") in {"row", "text"}:
                continue
            title = panel.get("title")
            assert isinstance(title, str) and title.strip(), (
                f"{dashboard_path.name}: panel id={panel.get('id')} must have a "
                "non-empty title"
            )
            assert panel_base_title(panel).strip().lower() not in BANNED_TITLE_TOKENS, (
                f"{dashboard_path.name}: panel id={panel.get('id')} uses a generic "
                f"placeholder title {title!r}"
            )


# --- DASH-COPY-007: data-typed panels must carry a live target --------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_data_panels_declare_a_live_target(profile: str) -> None:
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        panel_map = index_panels_by_id(dashboard.get("panels"))
        for panel in get_dashboard_panels(dashboard):
            panel_type = panel.get("type")
            if (
                panel_type not in DATA_PANEL_TYPES
                and panel_type != "bioetl-selectorshell-panel"
            ):
                continue
            verdict = classify_data_bearing(panel, panels_by_id=panel_map)
            assert verdict.data_bearing, (
                f"{profile}:{dashboard_path.name}: {panel.get('title')!r} "
                f"(id={panel.get('id')}, type={panel_type}) must expose a valid "
                f"source for its active mode, got {verdict.bindings!r}"
            )
            for binding in verdict.bindings:
                if binding.donor_panel_id is not None:
                    assert binding.valid, binding
                    donor = panel_map[binding.donor_panel_id]
                    assert donor.get("datasource") != panel.get("datasource")


# --- DASH-FIT-002: no root panel straddles the first-window fold ------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_no_root_panel_straddles_the_fold(profile: str) -> None:
    """Strict straddle: ``y < FIRST_WINDOW_Y < y + h`` (bottom == fold is allowed)."""
    violations: list[str] = []
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        for panel in dashboard.get("panels", []):
            if not isinstance(panel, dict) or panel.get("type") == "row":
                continue
            grid = _grid(panel)
            y = grid.get("y")
            h = grid.get("h")
            if not isinstance(y, int) or not isinstance(h, int):
                continue
            if not (y < FIRST_WINDOW_Y < y + h):
                continue
            key = (dashboard_path.name, panel.get("id"))
            if key in STRADDLE_ALLOWLIST:
                continue
            violations.append(
                f"{dashboard_path.name}: {panel.get('title')!r} (id={panel.get('id')}) "
                f"straddles the fold (y={y}, h={h}, bottom={y + h} > {FIRST_WINDOW_Y})"
            )
    assert not violations, "first-window fold straddles:\n" + "\n".join(violations)


# --- DASH-FIT-003: canonical answer panels are root + first-window ----------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_canonical_answer_panels_are_root_first_window(profile: str) -> None:
    expected = answer_panels()
    files = layout_dashboard_files(profile)
    shipped = {path.name for path in files}
    missing_maps = sorted(name for name in expected if name not in shipped)
    assert not missing_maps, f"answer map refers to missing dashboards: {missing_maps}"

    for dashboard_path in files:
        specs = expected.get(dashboard_path.name)
        assert specs, f"{dashboard_path.name} missing from answer-panel map"
        dashboard = load_layout_dashboard(dashboard_path)
        root_by_id = {
            panel.get("id"): panel
            for panel in dashboard.get("panels") or []
            if isinstance(panel, dict)
        }
        for spec in specs:
            panel_id = spec.get("id")
            title = spec.get("title")
            panel = root_by_id.get(panel_id)
            assert panel is not None, (
                f"{dashboard_path.name}: answer panel id={panel_id} "
                f"({title!r}) must be a root panel"
            )
            assert panel.get("type") != "row", (
                f"{dashboard_path.name}: answer panel id={panel_id} must not be a row"
            )
            assert panel_title_without_clock(panel) == title, (
                f"{dashboard_path.name}: answer panel id={panel_id} title "
                f"{panel.get('title')!r} != {title!r}"
            )
            y = _grid(panel).get("y")
            assert isinstance(y, int) and y < FIRST_WINDOW_Y, (
                f"{dashboard_path.name}: {title!r} (id={panel_id}) must sit in "
                f"the first window (y < {FIRST_WINDOW_Y}), got y={y!r}"
            )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_contracted_root_panel_geometry(profile: str) -> None:
    files = {path.name: path for path in layout_dashboard_files(profile)}
    geometry = root_panel_geometry(profile)
    assert geometry.keys() <= files.keys()
    for filename, expected in geometry.items():
        dashboard = load_layout_dashboard(files[filename])
        actual = {panel["id"]: panel["gridPos"] for panel in dashboard["panels"]}
        for panel_id, grid_pos in expected.items():
            assert actual.get(panel_id) == grid_pos, f"{profile}:{filename}:{panel_id}"


def _answer_panel_titles_from_json() -> dict[tuple[str, int], str]:
    titles: dict[tuple[str, int], str] = {}
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        uid = str(dashboard.get("uid") or "")
        for panel in dashboard.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            panel_id = panel.get("id")
            if not isinstance(panel_id, int):
                continue
            titles[(uid, panel_id)] = str(panel.get("title") or "")
    return titles


def _answer_panel_titles_from_layout_budgets() -> dict[tuple[str, int], str]:
    titles: dict[tuple[str, int], str] = {}
    for dashboard_name, specs in answer_panels().items():
        uid = dashboard_name.removesuffix(".json")
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            panel_id = spec.get("id")
            title = spec.get("title")
            if isinstance(panel_id, int) and isinstance(title, str):
                titles[(uid, panel_id)] = title
    return titles


def test_section_71_locked_titles_match_json_and_layout_budgets() -> None:
    """F-11 / DASH-FIT-003: §7.1 titles for 9603/9002/3010 == JSON == layout-budgets."""
    violations = section_71_title_parity_violations(
        section_tuples=section_7_1_answer_panel_tuples(),
        json_titles=_answer_panel_titles_from_json(),
        contract_titles=_answer_panel_titles_from_layout_budgets(),
        locked_ids=SECTION_71_TITLE_LOCK_PANEL_IDS,
    )
    assert not violations, "§7.1 / JSON / layout-budgets title drift:\n" + "\n".join(
        violations
    )


def test_section_71_title_drift_fails_closed() -> None:
    """Negative: drifted §7.1 title for a locked panel must fail closed."""
    drifted = [
        (uid, panel_id, ("DRIFTED " + title) if panel_id == 9603 else title)
        for uid, panel_id, title in section_7_1_answer_panel_tuples()
    ]
    violations = section_71_title_parity_violations(
        section_tuples=drifted,
        json_titles=_answer_panel_titles_from_json(),
        contract_titles=_answer_panel_titles_from_layout_budgets(),
        locked_ids=SECTION_71_TITLE_LOCK_PANEL_IDS,
    )
    assert violations, "expected §7.1 title drift to be detected"
    assert any("9603" in item and "DRIFTED" in item for item in violations)


# --- DASH-COPY-004: first-window Monitor* must not use $__range -------------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_first_window_monitor_panels_do_not_use_grafana_range(profile: str) -> None:
    violations: list[str] = []
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        panel_map = index_panels_by_id(dashboard.get("panels"))
        for panel in dashboard.get("panels") or []:
            if not isinstance(panel, dict) or panel.get("type") == "row":
                continue
            y = _grid(panel).get("y")
            if not isinstance(y, int) or y >= FIRST_WINDOW_Y:
                continue
            title = str(panel.get("title") or "")
            if title_leading_verb(title) != "Monitor":
                continue
            if any(
                _RANGE_RE.search(expr)
                for _, expr in iter_promql_expressions(panel, panels_by_id=panel_map)
            ):
                violations.append(
                    f"{dashboard_path.name}: {title!r} (id={panel.get('id')}) "
                    "is a first-window Monitor panel and must not use $__range"
                )
    assert not violations, "Monitor+$__range on first window:\n" + "\n".join(violations)


# --- DASH-COPY-006: first-window verdict cards state the palette ------------


def test_first_window_verdict_cards_state_interpretation() -> None:
    required = ("OK", "WARN", "CRIT", "UNKNOWN")
    gates = trust_gate_keys()
    violations: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in dashboard.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            y = _grid(panel).get("y")
            if not isinstance(y, int) or y >= FIRST_WINDOW_Y:
                continue
            if not is_first_window_verdict_card(panel):
                continue
            description = str(panel.get("description") or "").upper()
            missing = [token for token in required if token not in description]
            if (dashboard_path.name, panel.get("id")) in gates:
                if "INCOMPLETE" not in description:
                    missing.append("INCOMPLETE")
            if missing:
                violations.append(
                    f"{dashboard_path.name}: {panel.get('title')!r} "
                    f"(id={panel.get('id')}) description missing {missing}"
                )
    assert not violations, "verdict-card description gaps:\n" + "\n".join(violations)


# --- DASH-FIT-001: always-visible non-row stack fits the viewport -----------


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_always_visible_nonrow_stack_fits_viewport(profile: str) -> None:
    """DASH-FIT-001: max(y+h) of first-window root non-row panels <= VIEWPORT_ROWS.

    Below-fold evidence may be root panels; canonical answers must stay first-window (DASH-FIT-003).
    """
    assert VIEWPORT_ROWS is not None
    violations: list[str] = []
    for dashboard_path in layout_dashboard_files(profile):
        dashboard = load_layout_dashboard(dashboard_path)
        bottoms: list[int] = []
        for panel in dashboard.get("panels") or []:
            if not isinstance(panel, dict) or panel.get("type") == "row":
                continue
            if (dashboard_path.name, panel.get("id")) in STRADDLE_ALLOWLIST:
                continue
            grid = _grid(panel)
            y = grid.get("y")
            h = grid.get("h")
            if isinstance(y, int) and isinstance(h, int) and y < FIRST_WINDOW_Y:
                bottoms.append(y + h)
        bottom = max(bottoms, default=0)
        if bottom > VIEWPORT_ROWS:
            violations.append(
                f"{dashboard_path.name}: always-visible non-row bottom "
                f"{bottom} > VIEWPORT_ROWS={VIEWPORT_ROWS}"
            )
    assert not violations, "DASH-FIT-001 viewport overflows:\n" + "\n".join(violations)


# --- DASH-COPY-003 exclusive: canonical action-first verbs ------------------


def test_content_panel_titles_use_canonical_action_verbs() -> None:
    """Exclusive allowlist. Text, row, and shared-shell titles are exempt."""
    assert not PENDING_ACTION_VERBS
    violations: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        for panel in get_dashboard_panels(dashboard):
            if panel.get("type") in {"row", "text"}:
                continue
            title = panel_base_title(panel).strip()
            if not title or title in SHELL_TITLES:
                continue
            verb = title_leading_verb(title)
            if verb not in CANONICAL_ACTION_VERBS:
                violations.append(
                    f"{dashboard_path.name}: {title!r} (id={panel.get('id')}) "
                    f"starts with {verb!r}, not a canonical action verb"
                )
    assert not violations, "DASH-COPY-003 exclusive verb failures:\n" + "\n".join(
        violations
    )


# --- DASH-PERF-003: the two folds stay distinct and named -------------------


def test_fold_constants_are_distinct_and_named() -> None:
    assert FIRST_WINDOW_Y == 16
    assert FIRST_LOAD_Y_MAX == 28
    assert FIRST_WINDOW_Y != FIRST_LOAD_Y_MAX, (
        "answer fold (FIRST_WINDOW_Y) and PromQL/HTTP budget window "
        "(FIRST_LOAD_Y_MAX) are different concepts and must remain separate"
    )
    perf = yaml.safe_load(PERFORMANCE_BUDGETS_PATH.read_text(encoding="utf-8"))
    assert int(perf["first_screen_y_max"]) == FIRST_LOAD_Y_MAX, (
        "layout-budgets.yaml:first_load_y_max must equal "
        "performance-budgets.yaml:first_screen_y_max"
    )
    assert VIEWPORT_ROWS == FIRST_WINDOW_Y
    assert 1 <= VIEWPORT_ROWS <= FIRST_LOAD_Y_MAX
    assert FIRST_SCREEN_MAX_PANELS == 8
    assert FIRST_SCREEN_SHELL_PANELS, "first_screen_shell_panels must stay explicit"


def test_first_screen_max_panels_is_enforced() -> None:
    """#8980: first_screen_max_panels counts non-nav, non-shell first-window panels."""
    over: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        counted = select_first_screen_budget_panels(
            dashboard_path.name, list(dashboard.get("panels") or [])
        )
        if len(counted) > FIRST_SCREEN_MAX_PANELS:
            titles = [f"{panel.get('id')}:{panel.get('title')!r}" for panel in counted]
            over.append(
                f"{dashboard_path.name} counted={len(counted)} "
                f"budget={FIRST_SCREEN_MAX_PANELS} panels={titles}"
            )
    assert not over, "first_screen_max_panels exceeded:\n" + "\n".join(over)


def test_first_screen_budget_excludes_nav_and_named_shell() -> None:
    """Nav bus and named empty-title rails are outside the #8980 count set."""
    extra_nav = {
        "id": 1000,
        "type": "text",
        "title": "",
        "gridPos": {"x": 0, "y": 0, "w": 24, "h": 4},
    }
    extra_shell = {
        "id": 9400,
        "type": "text",
        "title": "",
        "gridPos": {"x": 0, "y": 2, "w": 15, "h": 3},
    }
    data = {
        "id": 9401,
        "type": "stat",
        "title": "Monitor Readiness",
        "gridPos": {"x": 18, "y": 4, "w": 6, "h": 4},
    }
    assert (
        is_first_screen_budget_panel("bioetl-control-plane-v1.json", extra_nav) is False
    )
    assert is_first_screen_budget_panel("bioetl-incident-v1.json", extra_shell) is False
    assert is_first_screen_budget_panel("bioetl-control-plane-v1.json", data) is True


def test_allowlists_carry_governance_metadata() -> None:
    for name, allowlist in (
        ("straddle", STRADDLE_ALLOWLIST),
        ("min_height", MIN_HEIGHT_ALLOWLIST),
    ):
        for key, meta in allowlist.items():
            for field in ("owner", "rationale", "retire_when"):
                assert meta.get(field, "").strip(), f"{name} {key} missing {field}"


# --- REQ-DASH-004 / DASH-DENSITY-002: scalar information density (values/area) ---


def test_scalar_density_types_match_contract() -> None:
    """The survey tool and the layout contract must agree on scalar types + fold."""
    assert scalar_report.SCALAR_TYPES == SCALAR_DENSITY_TYPES
    assert scalar_report.FIRST_WINDOW_Y == FIRST_WINDOW_Y


def test_scalar_density_survey_runs_on_shipped_dashboards() -> None:
    """Report-only smoke: REQ-DASH-004 / DASH-DENSITY-002 machinery runs on the real suite."""
    surveyed = 0
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        result = scalar_report.survey_dashboard(dashboard)
        assert isinstance(result.get("groups"), list)
        surveyed += 1
    assert surveyed == 5


def test_group_scalar_density_exceeds_first_screen_where_enforced() -> None:
    """REQ-DASH-004 / DASH-DENSITY-002 gate. Enforced per-uid (opt-in) after scalar remediation.

    The enforced set is intentionally empty until a dashboard's scalar groups are
    remediated to out-densify its first screen (see layout-budgets.yaml and
    ``report_dashboard_scalar_density --check``); the mechanism ships now.
    """
    shipped = {load_dashboard(path).get("uid") for path in get_dashboard_files()}
    assert SCALAR_DENSITY_ENFORCED_UIDS <= shipped, (
        "scalar_density_enforced_uids must reference shipped dashboards"
    )
    violations: list[str] = []
    for dashboard_path in get_dashboard_files():
        dashboard = load_dashboard(dashboard_path)
        uid = dashboard.get("uid")
        if uid not in SCALAR_DENSITY_ENFORCED_UIDS:
            continue
        result = scalar_report.survey_dashboard(dashboard)
        for group in result["groups"]:
            if (
                group["passes"] is False
                and (
                    dashboard_path.name,
                    group["row_id"],
                )
                not in SCALAR_DENSITY_ALLOWLIST
            ):
                violations.append(
                    f"{uid}::{group['row_title']} rho={group['density']} "
                    f"<= first-screen {result['first_screen_density']}"
                )
    assert not violations, (
        "DASH-DENSITY-002 group scalar density below first screen:\n"
        + "\n".join(violations)
    )


@pytest.mark.parametrize(
    "profile",
    [os.environ["BIOETL_GRAFANA_LAYOUT_PROFILE"]]
    if os.getenv("BIOETL_GRAFANA_LAYOUT_URL")
    else LAYOUT_PROFILES,
)
def test_service_models_follow_file_providers(
    profile: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Check both service UIDs on the same Grafana instance as the operator grid."""
    from scripts.engineering.qa.report_dashboard_inventory import (
        _normalize_dashboard_payload,
    )

    live = bool(os.getenv("BIOETL_GRAFANA_LAYOUT_URL"))
    expected = {
        "grafana-metrics.json": "isFoa0z7k",
        "prometheus-2-0-stats.json": "UDdpyzz7z",
    }
    for path in service_files(profile):
        dashboard = load_layout_dashboard(path)
        uid = dashboard["uid"]
        assert uid == expected[path.name]
        normalized = json.dumps(
            _normalize_dashboard_payload(dashboard),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if live:
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
            with capsys.disabled():
                print(
                    f"service profile={profile} uid={uid} version={dashboard['version']} "
                    f"provider=BioETL-Service-{path.stem} folder=bioetl-details "
                    f"provisioned=true sha256={digest}"
                )


@pytest.mark.parametrize("profile", LAYOUT_PROFILES)
def test_grafana_inventory_fits_one_row_with_room_for_the_build(profile: str) -> None:
    """Protect the four headings measured with the sidebar open at 1366 px."""
    path = next(p for p in service_files(profile) if p.name == "grafana-metrics.json")
    dashboard = load_layout_dashboard(path)
    row = next(panel for panel in dashboard["panels"] if panel["id"] == 42)
    assert row["collapsed"] is True
    items = sorted(row["panels"], key=lambda panel: panel["gridPos"]["x"])
    assert [(item["id"], item["title"]) for item in items] == [
        (8, "Dashboards"),
        (9, "Users"),
        (10, "Playlists"),
        (17, "Grafana build"),
    ]
    x = 0
    for item, width in zip(items, (7, 5, 5, 7), strict=True):
        pos = item["gridPos"]
        assert (pos["x"], pos["w"]) == (x, width)
        assert (pos["y"], pos["h"]) == (row["gridPos"]["y"] + 1, 5)
        x += width
    assert x == 24
    build = items[-1]
    assert "autoMigrateFrom" not in build
    assert build["targets"][0]["instant"] is True
    assert build["targets"][0]["legendFormat"] == "{{version}}"
    series, columns = build["transformations"]
    assert series["id"] == "seriesToRows"
    assert columns["id"] == "organize"
    assert columns["options"]["excludeByName"] == {"Time": True}
    assert columns["options"]["renameByName"] == {"Metric": "Version"}
    (value,) = build["fieldConfig"]["overrides"]
    assert value["matcher"] == {"id": "byName", "options": "Value"}
    assert value["properties"] == [{"id": "custom.width", "value": 80}]
