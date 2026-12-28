#!/usr/bin/env python3
"""Validate Grafana dashboard visual-semantics invariants."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

DASHBOARDS_DIR = Path("grafana/dashboards")
ADAPTIVE_DASHBOARDS_DIR = Path("grafana/dashboards-adaptive")
VERDICT_COLORS = frozenset(
    {"green", "orange", "red", "yellow", "dark-orange", "semi-dark-green"}
)

# Grafana payloads are recursively heterogeneous JSON.  Keep the dynamic type
# at this file-format boundary while exposing precise panel collections to the
# validation helpers below.
type JsonObject = dict[str, Any]

# Dashboard / panel title identities (python:S1192).
DASHBOARD_RUNTIME = "bioetl-runtime.json"
DASHBOARD_INCIDENT_V1 = "bioetl-incident-v1.json"
DASHBOARD_DQ_V2 = "bioetl-dq-v2.json"
DASHBOARD_CONTROL_PLANE_V1 = "bioetl-control-plane-v1.json"
DASHBOARD_OVERVIEW_V2 = "bioetl-overview-v2.json"
NEUTRAL_CONTEXT_PANELS = {
    (DASHBOARD_DQ_V2, 9400),
    (DASHBOARD_OVERVIEW_V2, 9603),
    (DASHBOARD_OVERVIEW_V2, 9604),
    (DASHBOARD_CONTROL_PLANE_V1, 9422),
}
PANEL_MONITOR_RUNTIME_BLOCKERS = "Monitor Active Blocker Count"
PANEL_RUNTIME_ERROR_RATE = "Monitor Runtime Error Rate"
PANEL_WORST_STAGE_LAG = "Monitor Worst Stage Lag"
PANEL_METRICS_EVIDENCE = "Monitor Coverage"
UNKNOWN_NO_SAMPLES = "UNKNOWN · no samples"
PANEL_SCOPE_STATUS = "Monitor Scope Status"
PANEL_PIPELINE_STATUS = "Monitor Pipeline Status"
PANEL_MONITOR_REPLAY = "Monitor Replay"
PANEL_MONITOR_LEDGER = "Monitor Ledger"
PANEL_MONITOR_MEMORY_PRESSURE = "Monitor Memory Pressure"
PANEL_INSPECT_TELEMETRY_MISSING = "Monitor Telemetry"
UNTITLED_PANEL_TITLE = "<untitled>"

# DASH-COLOR-002: state color is expressed with named Grafana theme tokens only.
# A hex literal is frozen to one theme's value and never follows a theme switch,
# so a literal and a token for the same state can disagree on screen.
NAMED_STATE_COLORS = (
    "blue",
    "dark-orange",
    "gray",
    "green",
    "orange",
    "purple",
    "red",
    "semi-dark-green",
    "text",
    "transparent",
    "yellow",
)

EXPECTED_STEPS: list[JsonObject] = [
    {"color": "green", "value": None},
    {"color": "orange", "value": 1},
    {"color": "red", "value": 2},
]
# Fleet triage stats moved from bioetl-runtime to the incident workspace's
# collapsed fleet row; the expected steps follow the shipped panels.
EXPECTED_STEPS_BY_PANEL: dict[tuple[str, str], list[JsonObject]] = {
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_RUNTIME_BLOCKERS): [
        {"color": "green", "value": None},
        {"color": "red", "value": 1},
    ],
    (DASHBOARD_INCIDENT_V1, PANEL_RUNTIME_ERROR_RATE): [
        {"color": "green", "value": None},
        {"color": "orange", "value": 0.05},
        {"color": "red", "value": 0.2},
    ],
    (DASHBOARD_INCIDENT_V1, PANEL_WORST_STAGE_LAG): [
        {"color": "green", "value": None},
        {"color": "orange", "value": 300},
        {"color": "red", "value": 900},
    ],
}
EXPECTED_UNKNOWN_MAPPING: JsonObject = {
    "type": "special",
    "options": {"match": "null", "result": {"text": "UNKNOWN", "color": "gray"}},
}
L0_DASHBOARD_FILES = {
    DASHBOARD_OVERVIEW_V2,
}
FORBIDDEN_L0_TERMS = {"DEGRADED", "BROKEN", "HEALTHY"}
STATUS_PANEL_TOKENS = ("status", "state", "severity", "health")
STANDARD_SEVERITY_TITLE_TOKENS = (
    "Current Status",
    PANEL_METRICS_EVIDENCE,
    "Threshold State",
)
BACKGROUND_SEVERITY_STAT_PANELS = {
    (DASHBOARD_INCIDENT_V1, PANEL_SCOPE_STATUS),
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_REPLAY),
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_LEDGER),
    (DASHBOARD_INCIDENT_V1, PANEL_INSPECT_TELEMETRY_MISSING),
}
SCALAR_TREND_TIMESERIES_PANELS: set[tuple[str, str]] = set()
ALLOWED_TABLE_CELL_OPTION_TYPES = {"auto", "color-background", "color-text", "markdown"}
_SEVERITY_012_VALUE_MAPPING: JsonObject = {
    "0": {"text": "OK", "color": "green"},
    "1": {"text": "WARN", "color": "orange"},
    "2": {"text": "CRIT", "color": "red"},
}
_SCOPE_0123_VALUE_MAPPING: JsonObject = {
    "0": {"text": "OK", "color": "green"},
    "1": {"text": "UNKNOWN", "color": "gray"},
    "2": {"text": "WARN", "color": "orange"},
    "3": {"text": "CRIT", "color": "red"},
}
EXPLICIT_VALUE_MAPPING_STAT_PANELS: dict[tuple[str, str], JsonObject] = {
    (DASHBOARD_INCIDENT_V1, PANEL_SCOPE_STATUS): _SCOPE_0123_VALUE_MAPPING,
    (DASHBOARD_INCIDENT_V1, PANEL_PIPELINE_STATUS): _SCOPE_0123_VALUE_MAPPING,
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_MEMORY_PRESSURE): (
        _SEVERITY_012_VALUE_MAPPING
    ),
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_REPLAY): _SEVERITY_012_VALUE_MAPPING,
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_LEDGER): _SEVERITY_012_VALUE_MAPPING,
    (DASHBOARD_INCIDENT_V1, PANEL_INSPECT_TELEMETRY_MISSING): (
        _SEVERITY_012_VALUE_MAPPING
    ),
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_RUNTIME_BLOCKERS): {
        "0": {"text": "0 blockers", "color": "gray"},
        "1": {"text": "1 blocker · CRIT", "color": "red"},
    },
}
FAIL_CLOSED_NO_ZERO_FALLBACK_PANELS = {
    (DASHBOARD_INCIDENT_V1, PANEL_SCOPE_STATUS): "UNKNOWN",
    (DASHBOARD_INCIDENT_V1, PANEL_PIPELINE_STATUS): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_METRICS_EVIDENCE): "UNKNOWN",
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_RUNTIME_BLOCKERS): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_RUNTIME_ERROR_RATE): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_WORST_STAGE_LAG): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_MEMORY_PRESSURE): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_REPLAY): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_LEDGER): UNKNOWN_NO_SAMPLES,
    (DASHBOARD_INCIDENT_V1, PANEL_INSPECT_TELEMETRY_MISSING): "UNKNOWN",
}
# Telemetry trust markers moved with the fleet evidence into the incident
# workspace's collapsed "Pipeline fleet and range, not this Run ID" row, so
# presence is required but the first-screen placement rule is retired.
REQUIRED_TRUST_MARKER_PANELS = {
    DASHBOARD_INCIDENT_V1: {PANEL_METRICS_EVIDENCE, PANEL_INSPECT_TELEMETRY_MISSING},
}

# DASH-STATE-001/003 (#10246): operator copy must confirm one empty state.
# Offering UNKNOWN and VALID EMPTY as alternatives for the same render leaves
# the operator unable to choose between "restore telemetry" and "nothing to do".
# A negation list ("not a healthy zero or VALID EMPTY") teaches the taxonomy and
# stays allowed; only alternatives offered for the same render are rejected.
HEDGED_EMPTY_STATE_PATTERNS = (
    re.compile(r"\bor\s+VALID\s+EMPTY\s+if\b", re.IGNORECASE),
    re.compile(r"\bor\s+UNKNOWN\s+if\b", re.IGNORECASE),
    re.compile(r"\bor\s+TELEMETRY\s+MISSING\s+if\b", re.IGNORECASE),
    re.compile(r"\bUNKNOWN\b[^.;]{0,80}?\bor\s+VALID\s+EMPTY\b", re.IGNORECASE),
    re.compile(
        r"\bTELEMETRY\s+MISSING\b[^.;]{0,80}?\bor\s+VALID\s+EMPTY\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bVALID\s+EMPTY\b[^.;]{0,80}?\bor\s+UNKNOWN\b", re.IGNORECASE),
    re.compile(r"\bUNKNOWN\s*/\s*VALID\s+EMPTY\b", re.IGNORECASE),
    re.compile(r"\bVALID\s+EMPTY\s*/\s*UNKNOWN\b", re.IGNORECASE),
)


def _grid_pos(panel: JsonObject) -> JsonObject:
    grid_pos = panel.get("gridPos", {})
    return grid_pos if isinstance(grid_pos, dict) else {}


def _grid_rectangles_overlap(left: JsonObject, right: JsonObject) -> bool:
    left_grid = _grid_pos(left)
    right_grid = _grid_pos(right)
    left_x = int(left_grid.get("x", 0))
    left_y = int(left_grid.get("y", 0))
    left_w = int(left_grid.get("w", 0))
    left_h = int(left_grid.get("h", 0))
    right_x = int(right_grid.get("x", 0))
    right_y = int(right_grid.get("y", 0))
    right_w = int(right_grid.get("w", 0))
    right_h = int(right_grid.get("h", 0))
    x_overlap = left_x < right_x + right_w and right_x < left_x + left_w
    y_overlap = left_y < right_y + right_h and right_y < left_y + left_h
    return x_overlap and y_overlap


def _collapsed_row_grid_overlap_errors(
    dashboard_path: Path, row_panel: JsonObject
) -> list[str]:
    nested_panels = [
        panel for panel in row_panel.get("panels", []) if isinstance(panel, dict)
    ]
    errors: list[str] = []
    for index, left in enumerate(nested_panels):
        for right in nested_panels[index + 1 :]:
            if _grid_rectangles_overlap(left, right):
                errors.append(
                    f"{dashboard_path}: collapsed row '{row_panel.get('title')}' "
                    f"has overlapping nested panels "
                    f"{left.get('id')}:{left.get('title')} and "
                    f"{right.get('id')}:{right.get('title')}"
                )
    return errors


def iter_panels(panels: list[JsonObject]) -> list[JsonObject]:
    collected: list[JsonObject] = []
    for panel in panels:
        if panel.get("type") == "row" and isinstance(panel.get("panels"), list):
            collected.extend(iter_panels(panel["panels"]))
        else:
            collected.append(panel)
    return collected


def _semantic_palette(value: object) -> object:
    """Compare state hues, including the exact shades qualified for text contrast."""
    if isinstance(value, list):
        return [_semantic_palette(item) for item in value]
    if isinstance(value, dict):
        return {
            key: {
                "text": "orange" if value.get("text") == "WARN" else "gray",
                "semi-dark-green": "green",
                "dark-orange": "orange",
            }.get(item, item)
            if key == "color" and isinstance(item, str)
            else _semantic_palette(item)
            for key, item in value.items()
        }
    return value


def _iter_color_literals(node: Any, path: str = "panel") -> list[tuple[str, str]]:
    """Collect every string color literal of a panel with its JSON path."""
    found: list[tuple[str, str]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "color" and isinstance(value, str):
                found.append((f"{path}.{key}", value))
            found.extend(_iter_color_literals(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_iter_color_literals(value, f"{path}[{index}]"))
    return found


def _stat_warning_colors(panel: JsonObject) -> list[tuple[str, str]]:
    """Explicit value mappings take precedence at the matching threshold."""
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    mappings = defaults.get("mappings", [])
    mapped = {
        key
        for mapping in mappings
        if mapping.get("type") == "value"
        for key, item in mapping["options"].items()
        if item.get("color") and item.get("text")
    }
    colors = _iter_color_literals(mappings, "mappings")
    for step in defaults.get("thresholds", {}).get("steps", []):
        if str(step.get("value")) not in mapped:
            colors.append((f"threshold {step.get('value')}", step.get("color")))
    return colors


def _table_warning_colors(panel: JsonObject) -> list[tuple[str, str]]:
    config = panel.get("fieldConfig", {})
    defaults = config.get("defaults", {})
    default_mode = defaults.get("custom", {}).get("cellOptions", {}).get("type")
    colors = []
    if default_mode == "color-text":
        colors.extend(_iter_color_literals(defaults, "defaults"))
    for entry in config.get("overrides", []):
        props = {prop["id"]: prop["value"] for prop in entry["properties"]}
        mode = props.get("custom.cellOptions", {}).get("type", default_mode)
        if mode == "color-text" and not props.get("custom.hidden"):
            field = entry["matcher"].get("options", entry["matcher"]["id"])
            colors.extend(_iter_color_literals(props, str(field)))
    return colors


def _warning_text_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    """DASH-COLOR-001. Check foregrounds only. Actual WCAG ratios require a browser."""
    options = panel.get("options", {})
    disallowed = {"orange", "dark-orange"}
    if panel.get("type") == "stat" and options.get("colorMode") == "value":
        defaults = panel.get("fieldConfig", {}).get("defaults", {})
        unit = defaults.get("unit", "")
        has_suffix = unit in {"s", "percentunit"} or unit.startswith("suffix:")
        if options.get("text", {}).get("valueSize", 0) >= (40 if has_suffix else 24):
            disallowed.remove("dark-orange")
        colors = _stat_warning_colors(panel)
    elif panel.get("type") == "table":
        colors = _table_warning_colors(panel)
    else:
        return []
    return [
        f"{dashboard_path}: panel id={panel.get('id')} low-contrast {token} at {field}"
        for field, token in colors
        if token in disallowed
    ]


def _state_color_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    """State colors must be named theme tokens (DASH-COLOR-002)."""
    title = str(panel.get("title", UNTITLED_PANEL_TITLE))
    errors: list[str] = []
    for color_path, value in _iter_color_literals(panel):
        if value.startswith("#"):
            errors.append(
                f"{dashboard_path}: panel '{title}' must express state color as a "
                f"named theme token, found literal {value!r} at {color_path}"
            )
        elif value not in NAMED_STATE_COLORS:
            errors.append(
                f"{dashboard_path}: panel '{title}' uses unknown color token "
                f"{value!r} at {color_path}"
            )
    return errors


def _redundant_threshold_step_errors(
    dashboard_path: Path, panel: JsonObject
) -> list[str]:
    """A step that repeats the color already in force can never change the color."""
    title = str(panel.get("title", UNTITLED_PANEL_TITLE))
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    thresholds = defaults.get("thresholds", {})
    steps = thresholds.get("steps") if isinstance(thresholds, dict) else None
    if not isinstance(steps, list) or len(steps) < 2:
        return []

    errors: list[str] = []
    effective = steps[0].get("color")
    for step in steps[1:]:
        color = step.get("color")
        if color == effective:
            errors.append(
                f"{dashboard_path}: panel '{title}' has an unreachable threshold "
                f"step at value {step.get('value')!r} repeating color {color!r}"
            )
        else:
            effective = color
    return errors


def _stat_color_mode_error(
    dashboard_path: Path, title: str, defaults: JsonObject
) -> str | None:
    if defaults.get("color", {}).get("mode") == "thresholds":
        return None
    return f"{dashboard_path}: panel '{title}' must use color.mode=thresholds"


def _stat_threshold_steps_error(
    dashboard_path: Path, title: str, defaults: JsonObject
) -> str | None:
    expected_steps = _expected_threshold_steps(dashboard_path, str(title))
    steps = _semantic_palette(defaults.get("thresholds", {}).get("steps"))
    if expected_steps is None or steps == expected_steps:
        return None
    return f"{dashboard_path}: panel '{title}' must use standardized threshold steps"


def _stat_unknown_mapping_error(
    dashboard_path: Path,
    title: str,
    panel: JsonObject,
    mappings: list[JsonObject],
) -> str | None:
    if not _requires_unknown_mapping(panel):
        return None
    if EXPECTED_UNKNOWN_MAPPING in _semantic_palette(mappings):
        return None
    return f"{dashboard_path}: panel '{title}' must map null to UNKNOWN/gray"


def _stat_background_color_mode_error(
    dashboard_path: Path, title: str, panel: JsonObject
) -> str | None:
    if (dashboard_path.name, str(title)) not in BACKGROUND_SEVERITY_STAT_PANELS:
        return None
    if panel.get("options", {}).get("colorMode") == "background":
        return None
    return f"{dashboard_path}: panel '{title}' must use options.colorMode=background"


def _stat_blocker_range_is_critical(mappings: list[JsonObject]) -> bool:
    ranges = [mapping for mapping in mappings if mapping.get("type") == "range"]
    return _semantic_palette(ranges) == [
        {
            "type": "range",
            "options": {
                "from": 2,
                "to": 2**53 - 1,
                "result": {"text": "2+ blockers · CRIT", "color": "red"},
            },
        }
    ]


def _stat_value_mapping_error(
    dashboard_path: Path, title: str, mappings: list[JsonObject]
) -> str | None:
    expected_value_mapping = EXPLICIT_VALUE_MAPPING_STAT_PANELS.get(
        (dashboard_path.name, str(title))
    )
    if expected_value_mapping is None:
        return None
    value_mapping = next(
        (mapping for mapping in mappings if mapping.get("type") == "value"),
        None,
    )
    if (
        value_mapping is not None
        and _semantic_palette(value_mapping.get("options")) == expected_value_mapping
        and (
            (dashboard_path.name, str(title))
            != (DASHBOARD_INCIDENT_V1, PANEL_MONITOR_RUNTIME_BLOCKERS)
            or _stat_blocker_range_is_critical(mappings)
        )
    ):
        return None
    return (
        f"{dashboard_path}: panel '{title}' must use explicit canonical value mappings"
    )


def _stat_panel_visual_semantics_errors(
    dashboard_path: Path, panel: JsonObject
) -> list[str]:
    title = panel.get("title", UNTITLED_PANEL_TITLE)
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    mappings = defaults.get("mappings", [])
    candidates = (
        _stat_color_mode_error(dashboard_path, title, defaults),
        _stat_threshold_steps_error(dashboard_path, title, defaults),
        _stat_unknown_mapping_error(dashboard_path, title, panel, mappings),
        _stat_background_color_mode_error(dashboard_path, title, panel),
        _stat_value_mapping_error(dashboard_path, title, mappings),
    )
    return [error for error in candidates if error is not None]


def _gauge_panel_visual_semantics_errors(
    dashboard_path: Path, panel: JsonObject
) -> list[str]:
    title = panel.get("title", UNTITLED_PANEL_TITLE)
    options = panel.get("options", {})
    errors: list[str] = []

    if options.get("showThresholdMarkers") is not True:
        errors.append(
            f"{dashboard_path}: gauge panel '{title}' must show threshold markers"
        )
    if options.get("showThresholdLabels") is not False:
        errors.append(
            f"{dashboard_path}: gauge panel '{title}' must hide threshold labels"
        )

    return errors


def _table_panel_visual_semantics_errors(
    dashboard_path: Path, panel: JsonObject
) -> list[str]:
    title = panel.get("title", UNTITLED_PANEL_TITLE)
    field_config = panel.get("fieldConfig", {})
    errors: list[str] = []

    default_cell_options = (
        field_config.get("defaults", {}).get("custom", {}).get("cellOptions")
    )
    if isinstance(default_cell_options, dict):
        cell_type = default_cell_options.get("type")
        if cell_type not in ALLOWED_TABLE_CELL_OPTION_TYPES:
            errors.append(
                f"{dashboard_path}: table panel '{title}' has unsupported default cellOptions.type={cell_type!r}"
            )

    for override in field_config.get("overrides", []):
        matcher = override.get("matcher", {}).get("options", "<unknown>")
        for prop in override.get("properties", []):
            if prop.get("id") != "custom.cellOptions":
                continue
            value = prop.get("value")
            cell_type = value.get("type") if isinstance(value, dict) else None
            if cell_type not in ALLOWED_TABLE_CELL_OPTION_TYPES:
                errors.append(
                    f"{dashboard_path}: table panel '{title}' override {matcher!r} "
                    f"has unsupported cellOptions.type={cell_type!r}"
                )

    return errors


def _timeseries_panel_visual_semantics_errors(
    dashboard_path: Path, panel: JsonObject
) -> list[str]:
    title = str(panel.get("title", UNTITLED_PANEL_TITLE))
    tooltip = panel.get("options", {}).get("tooltip", {})
    is_scalar_trend = (dashboard_path.name, title) in SCALAR_TREND_TIMESERIES_PANELS
    expected_mode = "single" if is_scalar_trend else "multi"
    expected_sort = "none" if is_scalar_trend else "desc"
    actual_sort = tooltip.get("sort", "none")
    errors: list[str] = []

    if tooltip.get("mode") != expected_mode:
        errors.append(
            f"{dashboard_path}: timeseries panel '{title}' must use tooltip.mode={expected_mode!r}"
        )
    if actual_sort != expected_sort:
        errors.append(
            f"{dashboard_path}: timeseries panel '{title}' must use tooltip.sort={expected_sort!r}"
        )

    return errors


def _expected_threshold_steps(
    dashboard_path: Path, title: str
) -> list[JsonObject] | None:
    custom_steps = EXPECTED_STEPS_BY_PANEL.get((dashboard_path.name, title))
    if custom_steps is not None:
        return custom_steps
    if any(token in title for token in STANDARD_SEVERITY_TITLE_TOKENS):
        return EXPECTED_STEPS
    return None


def _requires_unknown_mapping(panel: JsonObject) -> bool:
    title = str(panel.get("title", ""))
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    return defaults.get("noValue") in {"UNKNOWN", UNKNOWN_NO_SAMPLES} or any(
        token in title for token in STANDARD_SEVERITY_TITLE_TOKENS
    )


def _l0_terminology_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    if dashboard_path.name not in L0_DASHBOARD_FILES:
        return []

    title = panel.get("title", UNTITLED_PANEL_TITLE)
    text_fields = [str(title), str(panel.get("description", ""))]
    return [
        f"{dashboard_path}: panel '{title}' uses '{term}' in L0 dashboard; "
        "use OK/WARN/CRIT/UNKNOWN terminology"
        for term in FORBIDDEN_L0_TERMS
        if any(term in text.upper() for text in text_fields)
    ]


def _is_status_like_panel(panel: JsonObject) -> bool:
    title = str(panel.get("title", "")).lower()
    description = str(panel.get("description", "")).lower()
    return any(token in title or token in description for token in STATUS_PANEL_TOKENS)


def _stat_threshold_color_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    if panel.get("type") != "stat":
        return []

    title = str(panel.get("title", ""))
    color_mode = (
        panel.get("fieldConfig", {}).get("defaults", {}).get("color", {}).get("mode")
    )
    if color_mode == "thresholds":
        return []
    return [f"{dashboard_path}: stat panel '{title}' must use color.mode=thresholds"]


def _status_panel_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    if panel.get("type") not in {"stat", "gauge"} or not _is_status_like_panel(panel):
        return []
    return _stat_panel_visual_semantics_errors(
        dashboard_path, panel
    ) + _l0_terminology_errors(dashboard_path, panel)


def _panel_type_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    panel_type = panel.get("type")
    if panel_type == "gauge":
        return _gauge_panel_visual_semantics_errors(dashboard_path, panel)
    if panel_type == "table":
        return _table_panel_visual_semantics_errors(dashboard_path, panel)
    if panel_type == "timeseries":
        return _timeseries_panel_visual_semantics_errors(dashboard_path, panel)
    return []


def _panel_expressions(panel: JsonObject) -> list[str]:
    return [
        str(target.get("expr", ""))
        for target in panel.get("targets", [])
        if isinstance(target, dict) and isinstance(target.get("expr"), str)
    ]


def _fail_closed_panel_errors(
    dashboard_path: Path, panel: JsonObject, expected_no_value: str | None
) -> list[str]:
    if expected_no_value is None:
        return []

    title = str(panel.get("title", ""))
    errors: list[str] = []
    if any("or vector(0)" in expr for expr in _panel_expressions(panel)):
        errors.append(
            f"{dashboard_path}: panel '{title}' must preserve UNKNOWN instead of zero fallback"
        )

    no_value = panel.get("fieldConfig", {}).get("defaults", {}).get("noValue")
    if no_value != expected_no_value:
        errors.append(
            f"{dashboard_path}: panel '{title}' must use noValue={expected_no_value!r}"
        )
    return errors


def _telemetry_evidence_errors(panel: JsonObject) -> list[str]:
    """Endpoint/baseline evidence is neutral and cannot masquerade as health."""
    errors: list[str] = []
    if panel.get("options", {}).get("colorMode") != "value":
        errors.append("Metrics Coverage must use neutral value-only evidence")
    fields = {
        item.get("matcher", {}).get("options"): {
            prop.get("id"): prop.get("value") for prop in item.get("properties", [])
        }
        for item in panel.get("fieldConfig", {}).get("overrides", [])
    }
    expected = {
        "Endpoint": {
            "1": {"text": "SCRAPING", "color": "text"},
            "0": {"text": "UNAVAILABLE", "color": "text"},
        },
    }
    for name, values in expected.items():
        if fields.get(name, {}).get("mappings") != [
            {"type": "value", "options": values}
        ]:
            errors.append(
                f"Metrics Coverage {name} must use explicit evidence mappings"
            )
    coverage = fields.get("stages", {})
    if (
        coverage.get("unit") != "percentunit"
        or coverage.get("color")
        != {
            "mode": "fixed",
            "fixedColor": "text",
        }
        or coverage.get("displayName") != "Expected stage signals"
    ):
        errors.append("Metrics Coverage stage presence must be a neutral percentage")
    if fields.get("Rule age", {}).get("unit") != "s":
        errors.append("Metrics Coverage must show rule evaluation age in seconds")
    return errors


def _override_no_value_texts(panel: JsonObject) -> list[str]:
    return [
        prop["value"]
        for override in panel.get("fieldConfig", {}).get("overrides", [])
        if isinstance(override, dict)
        for prop in override.get("properties", [])
        if isinstance(prop, dict)
        and prop.get("id") == "noValue"
        and isinstance(prop.get("value"), str)
    ]


def _empty_state_copy_texts(panel: JsonObject) -> list[tuple[str, str]]:
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    texts: list[tuple[str, str]] = []
    for field, value in (
        ("noValue", defaults.get("noValue")),
        ("description", panel.get("description")),
    ):
        if isinstance(value, str):
            texts.append((field, value))
    texts.extend(("override noValue", text) for text in _override_no_value_texts(panel))
    return texts


def _empty_state_hedge_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    """Reject copy that offers two empty states as alternatives (DASH-STATE-001)."""
    title = str(panel.get("title", UNTITLED_PANEL_TITLE))
    errors: list[str] = []
    for field, text in _empty_state_copy_texts(panel):
        hedge = next(
            (
                pattern.pattern
                for pattern in HEDGED_EMPTY_STATE_PATTERNS
                if pattern.search(text)
            ),
            None,
        )
        if hedge is not None:
            errors.append(
                f"{dashboard_path}: panel '{title}' {field} must confirm one empty "
                f"state, not offer alternatives (matched {hedge!r})"
            )
    return errors


def _panel_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    title = str(panel.get("title", ""))
    panel_key = (dashboard_path.name, title)
    expected_no_value = FAIL_CLOSED_NO_ZERO_FALLBACK_PANELS.get(panel_key)
    evidence_errors = (
        _telemetry_evidence_errors(panel)
        if panel_key == (DASHBOARD_INCIDENT_V1, PANEL_METRICS_EVIDENCE)
        else []
    )
    return (
        evidence_errors
        + _stat_threshold_color_errors(dashboard_path, panel)
        + _status_panel_errors(dashboard_path, panel)
        + _panel_type_errors(dashboard_path, panel)
        + _fail_closed_panel_errors(dashboard_path, panel, expected_no_value)
        + _empty_state_hedge_errors(dashboard_path, panel)
        + _state_color_errors(dashboard_path, panel)
        + _warning_text_errors(dashboard_path, panel)
        + _redundant_threshold_step_errors(dashboard_path, panel)
    )


def _collapsed_row_errors(dashboard_path: Path, panels: list[JsonObject]) -> list[str]:
    return [
        error
        for panel in panels
        if panel.get("type") == "row" and isinstance(panel.get("panels"), list)
        for error in _collapsed_row_grid_overlap_errors(dashboard_path, panel)
    ]


def _trust_marker_is_above_fold(panel: JsonObject) -> bool:
    grid_pos = panel.get("gridPos", {})
    # Trust markers must stay on the first screen, including the dedicated
    # first-screen evidence row used by the Runtime dashboard at y=23.
    return isinstance(grid_pos, dict) and int(grid_pos.get("y", 999)) <= 23


def _trust_marker_panel_errors(
    dashboard_path: Path, panels: list[JsonObject]
) -> list[str]:
    required_panels = REQUIRED_TRUST_MARKER_PANELS.get(dashboard_path.name, set())
    if not required_panels:
        return []
    from scripts.ops.observability.grafana._audit_presentation import (
        PERIOD_END_TITLE_SUFFIX,
    )

    def marker_title(panel: JsonObject) -> str:
        return str(panel.get("title", "")).removesuffix(PERIOD_END_TITLE_SUFFIX)

    top_level_panels = {marker_title(panel): panel for panel in panels}
    all_panels = {marker_title(panel): panel for panel in iter_panels(panels)}
    errors: list[str] = []
    for title in required_panels:
        panel = all_panels.get(title)
        if panel is None:
            errors.append(
                f"{dashboard_path}: required trust marker panel '{title}' is missing"
            )
            continue
        if title in top_level_panels and not _trust_marker_is_above_fold(panel):
            errors.append(
                f"{dashboard_path}: trust marker panel '{title}' must stay above fold"
            )
    return errors


def _threshold_colors(panel: JsonObject) -> list[str]:
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    thresholds = defaults.get("thresholds") if isinstance(defaults, dict) else None
    steps = thresholds.get("steps") if isinstance(thresholds, dict) else None
    if not isinstance(steps, list):
        return []
    return [
        str(step.get("color"))
        for step in steps
        if isinstance(step, dict) and step.get("color")
    ]


def _neutral_context_errors(dashboard_path: Path, panel: JsonObject) -> list[str]:
    """Context, identity and saved-age cards stay neutral; they are not verdicts."""
    panel_id = panel.get("id")
    if not isinstance(panel_id, int):
        return []
    if (dashboard_path.name, panel_id) not in NEUTRAL_CONTEXT_PANELS:
        return []
    colors = _threshold_colors(panel)
    painted = [color for color in colors if color in VERDICT_COLORS]
    if painted:
        return [
            f"{dashboard_path}: panel id={panel_id} treats context/age as a verdict "
            f"via colors {painted}"
        ]
    if colors and set(colors) - {"text", "gray", "transparent"}:
        return [
            f"{dashboard_path}: panel id={panel_id} context/age colors must stay "
            f"neutral, got {colors}"
        ]
    return []


def _scope_label_errors(dashboard_path: Path, panels: list[JsonObject]) -> list[str]:
    """Incident scope status and global suspects must keep distinct titles."""
    if dashboard_path.name != DASHBOARD_INCIDENT_V1:
        return []
    by_id = {
        panel.get("id"): panel
        for panel in iter_panels(panels)
        if isinstance(panel.get("id"), int)
    }
    errors: list[str] = []
    scope = by_id.get(9401)
    suspects = by_id.get(2010)
    if scope is None or "Scope Status" not in str(scope.get("title") or ""):
        errors.append(f"{dashboard_path}: panel 9401 must keep the Scope Status label")
    if suspects is None or "Ranked Suspects" not in str(suspects.get("title") or ""):
        errors.append(
            f"{dashboard_path}: panel 2010 must keep the Ranked Suspects label"
        )
    if (
        scope is not None
        and suspects is not None
        and str(scope.get("title")) == str(suspects.get("title"))
    ):
        errors.append(
            f"{dashboard_path}: scope status and global suspects share a title"
        )
    return errors


def _dashboard_errors(dashboard_path: Path) -> list[str]:
    payload = cast(JsonObject, json.loads(dashboard_path.read_text(encoding="utf-8")))
    panels = cast(list[JsonObject], payload.get("panels", []))
    errors = [
        error
        for panel in iter_panels(panels)
        for error in (
            _panel_errors(dashboard_path, panel)
            + _neutral_context_errors(dashboard_path, panel)
        )
    ]
    errors.extend(_collapsed_row_errors(dashboard_path, panels))
    errors.extend(_trust_marker_panel_errors(dashboard_path, panels))
    errors.extend(_scope_label_errors(dashboard_path, panels))
    return errors


def _report_errors(errors: list[str]) -> int:
    if not errors:
        print("Dashboard visual semantics check passed.")
        return 0

    print("Dashboard visual semantics check failed:")
    for error in errors:
        print(f"- {error}")
    return 1


def main(argv: list[str] | None = None) -> int:
    del argv
    errors = [
        error
        for dashboard_path in sorted(DASHBOARDS_DIR.glob("*.json"))
        for error in _dashboard_errors(dashboard_path)
    ]
    for dashboard_path in sorted(ADAPTIVE_DASHBOARDS_DIR.glob("bioetl-*.json")):
        payload = cast(
            JsonObject, json.loads(dashboard_path.read_text(encoding="utf-8"))
        )
        panels = cast(list[JsonObject], payload.get("panels", []))
        errors.extend(
            error
            for panel in iter_panels(panels)
            for error in _neutral_context_errors(dashboard_path, panel)
        )
        errors.extend(_scope_label_errors(dashboard_path, panels))
    return _report_errors(errors)


if __name__ == "__main__":
    raise SystemExit(main())
