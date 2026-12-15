# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
"""Load named layout/geometry budgets for dashboard geometry contracts.

SSOT: ``docs/03-guides/dashboards/contracts/layout-budgets.yaml``.
``first_load_y_max`` MUST stay equal to
``performance-budgets.yaml:first_screen_y_max``.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache, cache
from pathlib import Path
from typing import Any

import yaml

LAYOUT_BUDGETS_PATH = Path("docs/03-guides/dashboards/contracts/layout-budgets.yaml")
_TOPK_RE = re.compile(r"topk\(\s*(\d+)\s*,", re.IGNORECASE)
_LIMIT_RE = re.compile(r"[?&]limit=(\d+)")
PERFORMANCE_BUDGETS_PATH = Path(
    "docs/03-guides/dashboards/contracts/performance-budgets.yaml"
)

_REQUIRED_ALLOWLIST_KEYS = ("owner", "rationale", "retire_when")


@lru_cache(maxsize=1)
def load_layout_budgets() -> dict[str, Any]:
    payload = yaml.safe_load(LAYOUT_BUDGETS_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH} must be a mapping")
    return payload


def _require_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} must be an int")
    return value


def _optional_int(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} must be an int or null")
    return value


def _string_set(payload: dict[str, Any], key: str) -> frozenset[str]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} must be a list of strings")
    return frozenset(value)


def _named_panel_set(
    payload: dict[str, Any], key: str
) -> dict[tuple[str, int], dict[str, str]]:
    """Load a top-level dashboard+id list that requires governance metadata."""
    entries = payload.get(key)
    if not isinstance(entries, list):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} must be a list")
    out: dict[tuple[str, int], dict[str, str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} entries must be maps")
        dashboard = entry.get("dashboard")
        panel_id = entry.get("id")
        if not isinstance(dashboard, str) or not isinstance(panel_id, int):
            raise ValueError(f"{LAYOUT_BUDGETS_PATH}:{key} needs dashboard+int id")
        meta = {item: str(entry.get(item) or "") for item in _REQUIRED_ALLOWLIST_KEYS}
        if any(not meta[item].strip() for item in _REQUIRED_ALLOWLIST_KEYS):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:{key} {dashboard}:{panel_id} "
                "needs owner, rationale, and retire_when"
            )
        out[(dashboard, panel_id)] = meta
    return out


def _allowlist(
    payload: dict[str, Any], key: str
) -> dict[tuple[str, int], dict[str, str]]:
    allowlists = payload.get("allowlists")
    if not isinstance(allowlists, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:allowlists must be a mapping")
    entries = allowlists.get(key)
    if not isinstance(entries, list):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:allowlists.{key} must be a list")
    out: dict[tuple[str, int], dict[str, str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:allowlists.{key} entries must be maps"
            )
        dashboard = entry.get("dashboard")
        panel_id = entry.get("id")
        if not isinstance(dashboard, str) or not isinstance(panel_id, int):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:allowlists.{key} needs dashboard+int id"
            )
        meta = {item: str(entry.get(item) or "") for item in _REQUIRED_ALLOWLIST_KEYS}
        if any(not meta[item].strip() for item in _REQUIRED_ALLOWLIST_KEYS):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:allowlists.{key} {dashboard}:{panel_id} "
                "needs owner, rationale, and retire_when"
            )
        out[(dashboard, panel_id)] = meta
    return out


_PAYLOAD = load_layout_budgets()

LAYOUT_PROFILES = ("canonical", "adaptive")
ROOT_PANEL_GEOMETRY = _PAYLOAD["root_panel_geometry"]


def root_panel_geometry(profile: str) -> dict[str, Any]:
    """Combine the shared grid and the geometry unique to the given profile."""
    shared = ROOT_PANEL_GEOMETRY
    overrides = _PAYLOAD["profiles"][profile].get("root_panel_geometry", {})
    return {
        name: {**shared.get(name, {}), **overrides.get(name, {})}
        for name in shared.keys() | overrides.keys()
    }


@cache
def layout_dashboard_files(profile: str) -> tuple[Path, ...]:
    """Resolve the operator portfolio from each profile's file providers."""
    config = _PAYLOAD["profiles"][profile]
    directory = Path(config["directory"])
    provider = yaml.safe_load(Path(config["provider"]).read_text(encoding="utf-8"))
    mounted_directory = Path("/var/lib") / directory
    mounted_paths = tuple(
        Path(entry["options"]["path"]) for entry in provider["providers"]
    )
    assert {path.parent for path in mounted_paths} <= {
        mounted_directory,
        mounted_directory / "service",
    }, profile
    assert all(
        (directory / path.relative_to(mounted_directory)).is_file()
        for path in mounted_paths
    ), profile
    files = tuple(
        sorted(
            directory / path.name
            for path in mounted_paths
            if path.parent == mounted_directory
        )
    )
    assert files == tuple(sorted(directory.glob("bioetl-*.json"))), profile
    return files


@cache
def load_layout_dashboard(path: Path) -> dict[str, Any]:
    """Read shipped JSON or the served Grafana model with exact source parity."""
    from tests.integration._grafana_test_support import load_dashboard

    source = load_dashboard(path)
    url = os.getenv("BIOETL_GRAFANA_LAYOUT_URL")
    if not url:
        return source
    profile = os.environ["BIOETL_GRAFANA_LAYOUT_PROFILE"]
    if path not in layout_dashboard_files(profile):
        return source
    from scripts.engineering.qa.report_dashboard_inventory import (
        _normalize_dashboard_payload,
    )
    from scripts.ops.observability.validate_live_observability import (
        _auth_header,
        _fetch_json,
        resolve_grafana_password,
        resolve_grafana_username,
    )

    uid = source["uid"]
    headers = {
        "Authorization": _auth_header(
            resolve_grafana_username(), resolve_grafana_password()
        )
    }
    response = _fetch_json(f"{url.rstrip('/')}/api/dashboards/uid/{uid}", 10, headers)
    assert response["meta"]["provisioned"] is True, f"{profile}:{uid}"
    dashboard = response["dashboard"]
    assert _normalize_dashboard_payload(source) == _normalize_dashboard_payload(
        dashboard
    ), f"{profile}:{uid} served model differs from {path}"
    return dashboard


def allowed_root_gaps(profile: str, dashboard: str) -> list[tuple[int, int]]:
    """Return the documented gaps for this profile and dashboard."""
    entries = [
        item
        for item in _PAYLOAD["root_gap_exceptions"]
        if item["dashboard"] == dashboard and profile in item["profiles"]
    ]
    assert len(entries) <= 1, (profile, dashboard)
    if not entries:
        return []
    entry = entries[0]
    assert all(entry[key].strip() for key in _REQUIRED_ALLOWLIST_KEYS), entry
    return [(first, last) for first, last in entry["rows"]]


FIRST_WINDOW_Y = _require_int(_PAYLOAD, "first_window_y")
FIRST_LOAD_Y_MAX = _require_int(_PAYLOAD, "first_load_y_max")
VIEWPORT_ROWS = _optional_int(_PAYLOAD, "viewport_rows")
FIRST_SCREEN_MAX_PANELS = _require_int(_PAYLOAD, "first_screen_max_panels")
FIRST_SCREEN_SHELL_PANELS = _named_panel_set(_PAYLOAD, "first_screen_shell_panels")

CANONICAL_ACTION_VERBS = _string_set(_PAYLOAD, "canonical_action_verbs")
PENDING_ACTION_VERBS = _string_set(_PAYLOAD, "pending_action_verbs")
SHELL_TITLES = _string_set(_PAYLOAD, "shell_titles")
BANNED_TITLE_TOKENS = frozenset(
    token.lower() for token in _string_set(_PAYLOAD, "banned_title_tokens")
)
DATA_PANEL_TYPES = _string_set(_PAYLOAD, "data_panel_types")

# DASH-IA-001: collapsed-row information architecture budget (#14307).
IA_BUDGET = _PAYLOAD["ia_budget"]
IA_ROW_CHILDREN_ALLOWLIST = _allowlist(_PAYLOAD, "ia_row_children")
IA_ROW_HEIGHT_ALLOWLIST = _allowlist(_PAYLOAD, "ia_row_height")

STRADDLE_ALLOWLIST = _allowlist(_PAYLOAD, "straddle")
MIN_HEIGHT_ALLOWLIST = _allowlist(_PAYLOAD, "min_height")
FIRST_WINDOW_OVERFLOW_ALLOWLIST = _allowlist(_PAYLOAD, "first_window_overflow")
HORIZONTAL_SCROLL_ALLOWLIST = _allowlist(_PAYLOAD, "horizontal_scroll")
PANEL_CONTAINMENT_TOLERANCE_PX = _require_int(
    _PAYLOAD, "panel_containment_tolerance_px"
)
FIRST_WINDOW_CONTAINMENT_TYPES = _string_set(_PAYLOAD, "first_window_containment_types")

# DASH-DENSITY-002: scalar information density (values/area).
SCALAR_DENSITY_TYPES = _string_set(_PAYLOAD, "scalar_density_types")
SCALAR_DENSITY_ENFORCED_UIDS = _string_set(_PAYLOAD, "scalar_density_enforced_uids")
SCALAR_DENSITY_ALLOWLIST = _allowlist(_PAYLOAD, "scalar_density")
SYNTHETIC_ZERO_ALLOWLIST = _allowlist(_PAYLOAD, "synthetic_zero")


def root_empty_segments(panels: list[Any]) -> list[tuple[int, int]]:
    """Return the grid bands that no root panel occupies.

    A collapsed row keeps the space of its children, so a row counts as
    occupied up to the last child band. The first-window contract and the
    cross-board design-coherence gate share this one implementation.
    """
    spans: list[tuple[int, int]] = []
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        grid_pos = panel.get("gridPos", {})
        if not isinstance(grid_pos, dict):
            continue
        y = int(grid_pos.get("y", 0))
        h = int(grid_pos.get("h", 0))
        if h <= 0:
            continue
        end = y + h - 1
        nested = panel.get("panels")
        if panel.get("type") == "row" and isinstance(nested, list):
            nested_ends = []
            for child in nested:
                if not isinstance(child, dict):
                    continue
                child_grid = child.get("gridPos")
                if not isinstance(child_grid, dict):
                    continue
                child_y = int(child_grid.get("y", 0))
                child_h = int(child_grid.get("h", 0))
                if child_h > 0:
                    nested_ends.append(child_y + child_h - 1)
            if nested_ends:
                end = max(end, max(nested_ends))
        spans.append((y, end))

    if not spans:
        return []

    occupied: set[int] = set()
    for start, end in spans:
        occupied.update(range(start, end + 1))

    min_y = min(start for start, _ in spans)
    max_y = max(end for _, end in spans)
    gaps: list[tuple[int, int]] = []
    gap_start: int | None = None
    for row in range(min_y, max_y + 1):
        if row not in occupied:
            if gap_start is None:
                gap_start = row
        elif gap_start is not None:
            gaps.append((gap_start, row - 1))
            gap_start = None
    if gap_start is not None:
        gaps.append((gap_start, max_y))
    return gaps


def row_children(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the child panels a collapsed row hides."""
    return [child for child in row.get("panels") or [] if isinstance(child, dict)]


def row_expanded_height(row: dict[str, Any]) -> int:
    """Grid rows the row occupies once the operator expands it."""
    spans: list[tuple[int, int]] = []
    for child in row_children(row):
        grid = child.get("gridPos")
        y = grid.get("y") if isinstance(grid, dict) else None
        height = grid.get("h") if isinstance(grid, dict) else None
        assert type(y) is int and type(height) is int and height > 0, (
            f"row id={row.get('id')}, panel id={child.get('id')}: "
            "gridPos requires integer y and positive integer h"
        )
        spans.append((y, y + height))
    if not spans:
        return 0
    return max(end for _, end in spans) - min(start for start, _ in spans)


def ia_budget() -> dict[str, int]:
    """Return the collapsed-row IA budget (children per row, expanded height)."""
    if not isinstance(IA_BUDGET, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:ia_budget must be a mapping")
    budget: dict[str, int] = {}
    for key in ("max_children_per_row", "max_expanded_row_height"):
        value = IA_BUDGET.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:ia_budget.{key} must be a positive int"
            )
        budget[key] = value
    return budget


def root_empty_segments(panels: list[Any]) -> list[tuple[int, int]]:
    """Return the grid bands that no root panel occupies.

    A collapsed row keeps the space of its children, so a row counts as
    occupied up to the last child band. The first-window contract and the
    cross-board design-coherence gate share this one implementation.
    """
    spans: list[tuple[int, int]] = []
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        grid_pos = panel.get("gridPos", {})
        if not isinstance(grid_pos, dict):
            continue
        y = int(grid_pos.get("y", 0))
        h = int(grid_pos.get("h", 0))
        if h <= 0:
            continue
        end = y + h - 1
        nested = panel.get("panels")
        if panel.get("type") == "row" and isinstance(nested, list):
            nested_ends = []
            for child in nested:
                if not isinstance(child, dict):
                    continue
                child_grid = child.get("gridPos")
                if not isinstance(child_grid, dict):
                    continue
                child_y = int(child_grid.get("y", 0))
                child_h = int(child_grid.get("h", 0))
                if child_h > 0:
                    nested_ends.append(child_y + child_h - 1)
            if nested_ends:
                end = max(end, max(nested_ends))
        spans.append((y, end))

    if not spans:
        return []

    occupied: set[int] = set()
    for start, end in spans:
        occupied.update(range(start, end + 1))

    min_y = min(start for start, _ in spans)
    max_y = max(end for _, end in spans)
    gaps: list[tuple[int, int]] = []
    gap_start: int | None = None
    for row in range(min_y, max_y + 1):
        if row not in occupied:
            if gap_start is None:
                gap_start = row
        elif gap_start is not None:
            gaps.append((gap_start, row - 1))
            gap_start = None
    if gap_start is not None:
        gaps.append((gap_start, max_y))
    return gaps


def row_children(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the child panels a collapsed row hides."""
    return [child for child in row.get("panels") or [] if isinstance(child, dict)]


def row_expanded_height(row: dict[str, Any]) -> int:
    """Return the grid rows a collapsed row occupies once it is expanded."""
    spans = [
        (
            int(child["gridPos"]["y"]),
            int(child["gridPos"]["y"]) + int(child["gridPos"]["h"]),
        )
        for child in row_children(row)
        if isinstance(child.get("gridPos"), dict)
    ]
    if not spans:
        return 0
    return max(end for _, end in spans) - min(start for start, _ in spans)


def min_height_for(panel_type: str, *, nested: bool) -> int | None:
    floors = _PAYLOAD.get("min_height")
    if not isinstance(floors, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:min_height must be a mapping")
    scope = floors.get("nested" if nested else "root")
    if not isinstance(scope, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:min_height scope missing")
    value = scope.get(panel_type)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:min_height.{panel_type} must be int")
    return value


def first_window_summary_tables() -> tuple[dict[str, Any], ...]:
    entries = _PAYLOAD.get("first_window_summary_tables")
    if not isinstance(entries, list):
        raise ValueError(
            f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables must be a list"
        )
    out: list[dict[str, Any]] = []
    required = ("dashboard", "id", "max_rows", "owner", "bind")
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables entries must be maps"
            )
        missing = [key for key in required if entry.get(key) in (None, "")]
        if missing:
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables missing {missing}"
            )
        dashboard = entry.get("dashboard")
        panel_id = entry.get("id")
        max_rows = entry.get("max_rows")
        bind = entry.get("bind")
        owner = entry.get("owner")
        if not isinstance(dashboard, str) or not isinstance(panel_id, int):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables needs dashboard+int id"
            )
        if not isinstance(max_rows, int) or isinstance(max_rows, bool) or max_rows < 1:
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables {dashboard}:{panel_id} "
                "max_rows must be a positive int"
            )
        if not isinstance(bind, str) or not isinstance(owner, str):
            raise ValueError(
                f"{LAYOUT_BUDGETS_PATH}:first_window_summary_tables {dashboard}:{panel_id} "
                "needs bind and owner"
            )
        summary = {
            "dashboard": dashboard,
            "id": panel_id,
            "max_rows": max_rows,
            "owner": owner,
            "bind": bind,
        }
        minimum = _optional_int(entry, "min_height")
        if minimum is not None:
            if max_rows != 1 or minimum < 3:
                raise ValueError(
                    f"{LAYOUT_BUDGETS_PATH}:{dashboard}:{panel_id} "
                    "compact table height requires a one-row cap and at least three grid rows"
                )
            summary["min_height"] = minimum
        out.append(summary)
    return tuple(out)


def is_first_window_panel(
    panel: dict[str, Any], *, first_window_y: int | None = None
) -> bool:
    """Root-style first-window test: non-row and ``gridPos.y < FIRST_WINDOW_Y``."""
    if panel.get("type") == "row":
        return False
    fold = FIRST_WINDOW_Y if first_window_y is None else first_window_y
    grid = panel.get("gridPos")
    if not isinstance(grid, dict):
        return False
    y = grid.get("y")
    return isinstance(y, int) and y < fold


def is_navigation_panel(panel: dict[str, Any]) -> bool:
    """Navigation bus: panel id 1000 or a Navigate* title."""
    if panel.get("id") == 1000:
        return True
    title = panel.get("title")
    return isinstance(title, str) and title.startswith("Navigate")


def is_first_screen_shell_panel(dashboard: str, panel: dict[str, Any]) -> bool:
    """Named empty-title text rail excluded from first_screen_max_panels."""
    panel_id = panel.get("id")
    if not isinstance(panel_id, int):
        return False
    return (dashboard, panel_id) in FIRST_SCREEN_SHELL_PANELS


def is_first_screen_budget_panel(
    dashboard: str, panel: dict[str, Any], *, first_window_y: int | None = None
) -> bool:
    """Root first-window panel that counts toward first_screen_max_panels."""
    if not is_first_window_panel(panel, first_window_y=first_window_y):
        return False
    if is_navigation_panel(panel):
        return False
    return not is_first_screen_shell_panel(dashboard, panel)


def select_first_screen_budget_panels(
    dashboard: str,
    panels: list[Any],
    *,
    first_window_y: int | None = None,
) -> list[dict[str, Any]]:
    """Select root panels counted by first_screen_max_panels."""
    selected: list[dict[str, Any]] = []
    for panel in panels or []:
        if isinstance(panel, dict) and is_first_screen_budget_panel(
            dashboard, panel, first_window_y=first_window_y
        ):
            selected.append(panel)
    return selected


def collapsed_row_above_fold(
    panel: dict[str, Any], *, first_window_y: int | None = None
) -> bool:
    """True when a collapsed row would introduce detail data above the fold.

    A one-unit row header can occupy y=17; its first child starts at y=18.
    The first-window data-panel and physical DOM limits remain unchanged.
    """
    if panel.get("type") != "row" or panel.get("collapsed") is not True:
        return False
    fold = FIRST_WINDOW_Y if first_window_y is None else first_window_y
    grid = panel.get("gridPos")
    if not isinstance(grid, dict):
        return False
    y = grid.get("y")
    height = grid.get("h")
    return isinstance(y, int) and isinstance(height, int) and y + height < fold


def select_first_window_panels(
    panels: list[Any], *, first_window_y: int | None = None
) -> list[dict[str, Any]]:
    """Select root non-row panels that intersect the first window."""
    selected: list[dict[str, Any]] = []
    for panel in panels or []:
        if isinstance(panel, dict) and is_first_window_panel(
            panel, first_window_y=first_window_y
        ):
            selected.append(panel)
    return selected


def panel_declared_row_cap(panel: dict[str, Any]) -> int | None:
    """Return the tightest declared first-screen row cap, if any."""
    caps: list[int] = []
    options = panel.get("options") or {}
    per_page = options.get("perPage")
    if isinstance(per_page, int) and not isinstance(per_page, bool) and per_page > 0:
        caps.append(per_page)
    for target in panel.get("targets") or []:
        if not isinstance(target, dict):
            continue
        expr = target.get("expr")
        if isinstance(expr, str):
            caps.extend(int(match.group(1)) for match in _TOPK_RE.finditer(expr))
        url = target.get("url")
        if isinstance(url, str):
            caps.extend(int(match.group(1)) for match in _LIMIT_RE.finditer(url))
    for transform in panel.get("transformations") or []:
        if not isinstance(transform, dict):
            continue
        transform_id = transform.get("id")
        options = transform.get("options")
        if not isinstance(options, dict):
            continue
        if transform_id == "limit":
            for key in ("limitField", "limit"):
                value = options.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    caps.append(value)
        if transform_id == "filterByValue" and options.get("type") == "include":
            filters = options.get("filters")
            if isinstance(filters, list) and filters:
                regex_values = []
                equal_count = 0
                for item in filters:
                    if not isinstance(item, dict):
                        continue
                    if item.get("fieldName") == "_bioetl_frame":
                        # A donor frame label selects a section, not a single
                        # row; shared-donor tables can contain many rows per frame.
                        continue
                    config = item.get("config")
                    if not isinstance(config, dict):
                        continue
                    config_options = config.get("options")
                    if not isinstance(config_options, dict):
                        continue
                    value = config_options.get("value")
                    if config.get("id") == "regex" and isinstance(value, str):
                        regex_values.append(value)
                    elif config.get("id") == "equal":
                        equal_count += 1
                # A single equality often selects a frame (for example
                # ``_bioetl_frame == 'domains'``); it does not bound row count.
                if equal_count > 1:
                    caps.append(equal_count)
                for pattern in regex_values:
                    alternatives = [
                        part for part in pattern.strip("^$").split("|") if part
                    ]
                    if alternatives:
                        caps.append(len(alternatives))
    return min(caps) if caps else None


def answer_panels() -> dict[str, list[dict[str, Any]]]:
    mapping = _PAYLOAD.get("answer_panels")
    if not isinstance(mapping, dict):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:answer_panels must be a mapping")
    return mapping


def trust_gate_keys() -> frozenset[tuple[str, int]]:
    entries = _PAYLOAD.get("trust_gate_panels")
    if not isinstance(entries, list):
        raise ValueError(f"{LAYOUT_BUDGETS_PATH}:trust_gate_panels must be a list")
    keys: set[tuple[str, int]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        dashboard = entry.get("dashboard")
        panel_id = entry.get("id")
        if isinstance(dashboard, str) and isinstance(panel_id, int):
            keys.add((dashboard, panel_id))
    return frozenset(keys)


def title_leading_verb(title: str) -> str:
    """Colon-tolerant leading verb: ``Monitor: Foo`` and ``Monitor Foo``."""
    head = title.strip().split(":", 1)[0].strip()
    if not head:
        return ""
    return head.split()[0]


def mapping_texts(panel: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    defaults = (panel.get("fieldConfig") or {}).get("defaults") or {}
    mappings = defaults.get("mappings") or []
    if not isinstance(mappings, list):
        return texts
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        options = mapping.get("options")
        if isinstance(options, dict):
            for value in options.values():
                if isinstance(value, dict):
                    texts.append(str(value.get("text") or ""))
                else:
                    texts.append(str(value))
        elif isinstance(options, list):
            for value in options:
                if isinstance(value, dict):
                    result = value.get("result")
                    if isinstance(result, dict):
                        texts.append(str(result.get("text") or ""))
                    else:
                        texts.append(str(value.get("text") or ""))
    return texts


def is_first_window_verdict_card(panel: dict[str, Any]) -> bool:
    """Background stat whose mappings encode the OK/WARN/CRIT palette."""
    if panel.get("type") != "stat":
        return False
    if (panel.get("options") or {}).get("colorMode") != "background":
        return False
    blob = " ".join(mapping_texts(panel)).upper()
    return "OK" in blob and ("CRIT" in blob or "WARN" in blob)
