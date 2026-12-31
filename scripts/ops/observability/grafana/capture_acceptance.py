"""Compute separate, fail-closed layout and accessibility capture verdicts."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

# layout-budgets.yaml:first_window_y, also used by selectFirstWindowPanels in JS.
_FIRST_WINDOW_Y = 16


def contrast_summary(pairs: list[dict]) -> dict:
    """Recompute thresholds; an absent denominator is unknown, never passing."""
    counts: Counter = Counter()
    for pair in pairs:
        if pair.get("status") == "EXEMPT_DISABLED" and pair.get("disabled") is True:
            counts["EXEMPT_DISABLED"] += 1
            continue
        ratio, threshold = pair.get("ratio"), pair.get("threshold")
        if (
            not isinstance(ratio, (float, int))
            or not math.isfinite(ratio)
            or threshold not in (3, 4.5)
        ):
            counts["NOT_VERIFIABLE"] += 1
        else:
            counts["PASS" if ratio >= threshold else "FAIL"] += 1
    measured = counts["PASS"] + counts["FAIL"]
    return {
        "numerator": counts["PASS"],
        "denominator": measured,
        "value": counts["PASS"] / measured if measured else None,
        "failed": counts["FAIL"],
        "unmeasured": counts["NOT_VERIFIABLE"],
        "exempt_disabled": counts["EXEMPT_DISABLED"],
        "status": "PASS"
        if measured and not counts["FAIL"] and not counts["NOT_VERIFIABLE"]
        else "NOT_PROVEN",
    }


def _panel_tree(dashboard: dict) -> Iterator[dict]:
    """Include row IDs when validating the absence of navigation."""
    before = dashboard.get("provisionedModel", {}).get("before", {})
    stack = list(before.get("panels", []))
    while stack:
        panel = stack.pop()
        stack.extend(panel.get("panels", []))
        yield panel


def model_panels(dashboard: dict) -> dict[int, dict]:
    """Derive required IDs from the provisioned model, not a reported count."""
    return {p["id"]: p for p in _panel_tree(dashboard) if p.get("type") != "row"}


def canvas_samples(dashboard: dict) -> list[dict]:
    """Include native frames observed during scroll and keyboard isolation."""
    samples = list(dashboard.get("canvasEvidence", []))
    for tile in dashboard.get("scrollCapture", {}).get("tiles", []):
        samples.extend(tile.get("evidence", {}).get("canvas", []))
    for control in dashboard.get("seriesControls", []):
        for entry in control.get("entries", []):
            samples.extend(entry.get("canvas", []))
    return samples


def canvas_pairs(dashboard: dict, kind: str) -> list[dict]:
    """A covered/occluded paint can be measured in its isolated native series."""
    groups = {}
    for canvas in canvas_samples(dashboard):
        for pair in canvas.get("measurements", {}).get("pairs", {}).get(kind, []):
            identity = {
                k: pair.get(k)
                for k in (
                    "panel",
                    "element",
                    "text",
                    "foreground",
                    "background",
                    "font",
                    "fontSizePx",
                    "fontWeight",
                    "threshold",
                    "method",
                )
            }
            groups.setdefault(json.dumps(identity, sort_keys=True), []).append(pair)
    results = []
    for observations in groups.values():
        measured = [
            p
            for p in observations
            if p.get("ratio") is not None and p.get("pixelWitness")
        ]
        chosen = (
            min(measured, key=lambda p: p["ratio"]) if measured else observations[0]
        )
        results.append(
            {
                **chosen,
                "observed_frames": len(observations),
                "measured_frames": len(measured),
            }
        )
    return results


def measurement_pairs(dashboard: dict, kind: str) -> list[dict]:
    """Include virtualized/scroll-tile evidence and deduplicate repeated pairs."""
    key = "accessibilityMeasurements" if kind == "text" else "graphicsMeasurements"
    pairs = list(dashboard.get(key, {}).get("pairs", [])) + canvas_pairs(
        dashboard, kind
    )
    for tile in dashboard.get("scrollCapture", {}).get("tiles", []):
        pairs.extend(tile.get("evidence", {}).get(kind, {}).get("pairs", []))
    unique = {}
    for pair in pairs:
        identity = {
            k: v
            for k, v in pair.items()
            if k
            not in {
                "bbox",
                "clientHeight",
                "clientWidth",
                "scrollHeight",
                "scrollWidth",
            }
        }
        unique[json.dumps(identity, sort_keys=True)] = pair
    return list(unique.values())


def _panel_number(value: object) -> int | None:
    try:
        return int(str(value).removeprefix("panel-"))
    except ValueError:
        return None


def _terminal_capture_reasons(dashboard: dict, first: set[int]) -> list[str]:
    reasons = []
    before = dashboard.get("preCaptureTerminalStateValidation", {})
    before_ids = {p.get("id") for p in before.get("panelStates", [])}
    if before.get("status") != "ok" or not first <= before_ids:
        reasons.append("terminal readiness was not proved before PNG capture")
    for tile in dashboard.get("scrollCapture", {}).get("tiles", []):
        ready = tile.get("evidence", {}).get("terminal", {})
        visible = {_panel_number(p.get("panel")) for p in tile.get("panels", [])}
        ready_ids = {p.get("id") for p in ready.get("panelStates", [])}
        if ready.get("status") != "ok" or not visible or not visible <= ready_ids:
            reasons.append(
                "scroll tile was captured without matching terminal readiness"
            )
    return reasons


def _observed_scroll_rectangle(tile: dict, scroller: dict, index: int) -> tuple | None:
    dimensions = ("clientWidth", "clientHeight", "scrollWidth", "scrollHeight")
    candidates = tile.get("scrollers", [])[index : index + 1]
    if not tile.get("file") or not tile.get("sha256") or not candidates:
        return None
    observed = candidates[0]
    if any(observed.get(k) != scroller.get(k) for k in dimensions):
        return None
    x, y = observed.get("scrollLeft"), observed.get("scrollTop")
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (x, y)):
        return None
    width, height, total_width, total_height = (scroller[k] for k in dimensions)
    if not (
        0 <= x <= max(0, total_width - width) + 2
        and 0 <= y <= max(0, total_height - height) + 2
    ):
        return None
    return x, y, min(x + width, total_width), min(y + height, total_height)


def _rectangles_cover(
    rectangles: list[tuple], total_width: float, total_height: float
) -> bool:
    edges = sorted(
        {0, total_width, *(r[0] for r in rectangles), *(r[2] for r in rectangles)}
    )
    for left, right in pairwise(edges):
        if right - left <= 2:
            continue
        intervals = sorted(
            (y, bottom)
            for x, y, end, bottom in rectangles
            if x <= left + 2 and end >= right - 2
        )
        covered = 0
        for top, bottom in intervals:
            if top > covered + 2:
                return False
            covered = max(covered, bottom)
        if covered < total_height - 2:
            return False
    return bool(rectangles)


def _scroll_covered(page: dict, scroller: dict, index: int) -> bool:
    """Prove two-dimensional coverage from observed offsets, not tile counts."""
    values = [
        scroller.get(k)
        for k in ("clientWidth", "clientHeight", "scrollWidth", "scrollHeight")
    ]
    if any(
        not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
        for v in values
    ):
        return False
    rectangles = [
        r
        for tile in page.get("scrollTiles", [])
        if (r := _observed_scroll_rectangle(tile, scroller, index)) is not None
    ]
    return _rectangles_cover(rectangles, values[2], values[3])


def _incomplete_inspect(page: dict) -> bool:
    return any(
        item.get("status") in {"CELL_NOT_MOUNTED", "INSPECT_UNAVAILABLE"}
        for item in page.get("inspectedValues", [])
    )


def _scroller_overflows(scroller: dict) -> bool:
    return any(
        scroller.get(f"scroll{axis}", 0) > scroller.get(f"client{axis}", 0) + 2
        for axis in ("Width", "Height")
    )


def _page_table_reasons(panel_id: object, page: dict) -> list[str]:
    page_id = page.get("page")
    reasons = []
    if _incomplete_inspect(page):
        reasons.append(f"incomplete table inspect: {panel_id}/{page_id}")
    if any(
        _scroller_overflows(scroller) and not _scroll_covered(page, scroller, index)
        for index, scroller in enumerate(page.get("scrollers", []))
    ):
        reasons.append(f"table page overflow: {panel_id}/{page_id}")
    return reasons


def _table_page_reasons(dashboard: dict) -> list[str]:
    reasons = []
    for table in dashboard.get("tablePagination", []):
        panel_id = table.get("panelId")
        if table.get("status") not in {"COMPLETE", "NOT_PAGINATED"}:
            reasons.append(f"incomplete table pagination: {panel_id}")
        for page in table.get("pages", []):
            reasons.extend(_page_table_reasons(panel_id, page))
    return reasons


def _service_without_navigation(dashboard: dict) -> bool:
    """Accept the renderer’s explicit absence probe only for stable service models."""
    uid = dashboard.get("uid")
    model = dashboard.get("provisionedModel", {})
    before = model.get("before", {})
    return (
        uid in ACTIVE_DASHBOARD_UIDS - SHIPPED_DASHBOARD_UIDS
        and before.get("uid") == uid
        and model.get("after") == before
        and bool(before.get("panels"))
        and all(p.get("id") != 1000 for p in _panel_tree(dashboard))
        and dashboard.get("navigationExpected") is False
        and dashboard.get("navigationLinkCount") == 0
        and dashboard.get("navigationHtml") == ""
        and dashboard.get("navigationValidation")
        == {
            "status": "not_applicable",
            "reason": "canonical_dashboard_has_no_navigation_panel",
        }
    )


def _layout_reasons(dashboard: dict, requested: dict, first: set[int]) -> list[str]:
    reasons = []
    reasons.extend(_terminal_capture_reasons(dashboard, first))
    containment = dashboard.get("panelContainment", {})
    measured = {p.get("id") for p in containment.get("panels", [])}
    screenshots = {
        p.get("panelId") for p in dashboard.get("criticalPanelScreenshots", [])
    }
    if not first or measured != first or screenshots != first:
        reasons.append("missing first-window DOM or critical-panel capture coverage")
    if containment.get("status") != "ok" or any(
        p.get("status") != "ok" for p in containment.get("panels", [])
    ):
        reasons.append("first-window containment failed or unavailable")
    if dashboard.get("browserState", {}).get("actualKiosk") != requested.get(
        "kiosk_mode"
    ):
        reasons.append("actual kiosk does not match requested profile")
    if dashboard.get("layoutGeometry", {}).get("horizontalOverflow") is not False:
        reasons.append("page horizontal overflow or missing measurement")
    if dashboard.get("typographyValidation", {}).get("status") != "ok":
        reasons.append("typographyValidation failed or unavailable")
    navigation = dashboard.get("navigationValidation", {})
    if dashboard.get("navigationExpected") is False:
        valid = _service_without_navigation(dashboard)
    else:
        valid = navigation.get("status") == "ok"
    if not valid:
        reasons.append("navigationValidation failed or unavailable")
    reasons.extend(_table_page_reasons(dashboard))
    return reasons


def _series_control_errors(dashboard: dict) -> list[str]:
    errors = []
    for control in dashboard.get("seriesControls", []):
        if (
            control.get("status") != "PASS"
            or [e.get("label") for e in control.get("entries", [])]
            != control.get("labels")
            or len(control.get("labels", [])) < 2
        ):
            errors.append(f"series keyboard control failed: {control.get('panel')}")
        for entry in control.get("entries", []):
            if (
                not entry.get("focused")
                or entry.get("active") != [entry.get("label")]
                or entry.get("restored") != control.get("labels")
            ):
                errors.append(
                    f"series isolation evidence disagrees: {control.get('panel')}"
                )
    return errors


def _observed_panel_texts(dashboard: dict) -> dict:
    """Collect measured and terminal-state text by model panel identifier."""
    texts = {}
    for p in measurement_pairs(dashboard, "text"):
        texts.setdefault(_panel_number(p.get("panel")), []).append(
            str(p.get("text") or "")
        )
    for p in dashboard.get("terminalStateValidation", {}).get("panelStates", []):
        texts.setdefault(p.get("id"), []).append(str(p.get("bodyText") or ""))
    return texts


def _panel_review_errors(dashboard: dict, by_id: dict, first: set[int]) -> list[str]:
    """Match panel review statuses and quotes against observed browser text."""
    texts = _observed_panel_texts(dashboard)
    errors = []
    for id_, review in by_id.items():
        if review.get("status") not in {"PASS", "NOT_VERIFIABLE", "COLOR_ONLY"}:
            errors.append(f"invalid review status: {id_}")
        if id_ in first:
            quote = str(review.get("evidence_text") or "").strip()
            if (
                review.get("status") != "PASS"
                or not quote
                or not any(quote in text for text in texts.get(id_, []))
            ):
                errors.append(f"critical non-color cue is not observed: {id_}")
    return errors


def validate_panel_cues(
    dashboard: dict, reviews: list[dict] | None, panels: set[int], first: set[int]
) -> dict:
    """Require an explicit review for each model panel and observed critical copy."""
    if reviews is None:
        return {
            "status": "NOT_PROVEN",
            "findings": None,
            "reason": "source-bound state/series review is missing",
        }
    by_id = {r.get("id"): r for r in reviews}
    if len(by_id) != len(reviews) or set(by_id) != panels:
        return {
            "status": "NOT_PROVEN",
            "findings": None,
            "reason": "panel review coverage differs from provisioned model",
        }
    findings = sum(r.get("status") == "COLOR_ONLY" for r in reviews)
    errors = _panel_review_errors(dashboard, by_id, first)
    errors.extend(_series_control_errors(dashboard))
    return {
        "status": "PASS" if not errors and findings == 0 else "NOT_PROVEN",
        "findings": findings,
        "reviewed": len(reviews),
        "not_verifiable": sum(r.get("status") == "NOT_VERIFIABLE" for r in reviews),
        "errors": errors,
        "scope": "reviewed observed states; unavailable scenarios are reported separately",
    }


def review_binding_errors(
    review: dict, manifests: list[dict], references: list[dict]
) -> list[str]:
    """Do not reuse a manual review across source/capture or scenario changes."""
    errors = []
    if not review.get("reviewer") or review.get("source_sha") not in {
        m.get("source", {}).get("commit_sha") for m in manifests
    }:
        errors.append("reviewer or matching source SHA missing")
    expected = {
        m.get("capture_id"): r["sha256"]
        for m, r in zip(manifests, references, strict=True)
    }
    if review.get("captures") != expected:
        errors.append("manual review does not bind the explicit immutable captures")
    required = {
        "normal_populated",
        "valid_zero",
        "expected_empty_or_selection",
        "error_or_anomaly",
    }
    scenarios = review.get("scenarios", {})
    if set(scenarios) != required or any(
        x.get("status") not in {"OBSERVED", "NOT_VERIFIABLE"} or not x.get("reason")
        for x in scenarios.values()
    ):
        errors.append("state scenario accounting is incomplete")
    return errors


def assess_dashboard(
    dashboard: dict, requested: dict, cue_review: list[dict] | None = None
) -> dict:
    """Keep critical measurement coverage distinct from the full inventory."""
    panels = model_panels(dashboard)
    # Only top-level panels participate in the first viewport. Expanded
    # children remain mandatory in model_panels and expanded_panel_errors.
    model = dashboard.get("provisionedModel", {}).get("before", {})
    first = {
        panel["id"]
        for panel in model.get("panels", [])
        if panel.get("type") != "row"
        and panel.get("gridPos", {}).get("y", _FIRST_WINDOW_Y) < _FIRST_WINDOW_Y
    }
    reasons = _layout_reasons(dashboard, requested, first)
    observed = {
        _panel_number(p.get("panel"))
        for tile in dashboard.get("scrollCapture", {}).get("tiles", [])
        for p in tile.get("panels", [])
    }
    if requested.get("capture_surface") == "full" and not set(panels).issubset(
        observed
    ):
        reasons.append("expanded panel-level scroll evidence incomplete")
    text, graphics = (
        measurement_pairs(dashboard, "text"),
        measurement_pairs(dashboard, "graphics"),
    )
    canvas_panels = {
        _panel_number(c.get("panel"))
        for c in dashboard.get("graphicsMeasurements", {}).get("canvases", [])
    }
    unmeasured_canvas = {
        id_
        for id_ in canvas_panels
        if contrast_summary(
            [
                p
                for p in canvas_pairs(dashboard, "text")
                + canvas_pairs(dashboard, "graphics")
                if _panel_number(p.get("panel")) == id_
            ]
        )["status"]
        != "PASS"
    }
    terminal = {
        p.get("id"): p
        for p in dashboard.get("terminalStateValidation", {}).get("panelStates", [])
    }
    statuses = []
    for id_, panel in sorted(panels.items()):
        pairs = [p for p in text + graphics if _panel_number(p.get("panel")) == id_]
        summary = contrast_summary(pairs)
        state = terminal.get(id_, {}).get("classification")
        reasons_panel = []
        if summary["failed"]:
            status = "DEFECT"
            reasons_panel.append("measured contrast below required threshold")
        elif (
            summary["unmeasured"]
            or not summary["denominator"]
            or id_ in unmeasured_canvas
        ):
            status = "NOT_VERIFIABLE"
            reasons_panel.append(
                "missing/unsupported text, graphic or canvas measurements"
            )
        elif state in {
            "valid-empty",
            "telemetry-absent",
            "not-applicable",
            "incomplete",
        }:
            status = "EXPECTED_EMPTY"
        else:
            status = "OK"
        statuses.append(
            {
                "id": id_,
                "title": panel.get("title"),
                "critical": id_ in first,
                "status": status,
                "reasons": reasons_panel,
                "terminal_state": state,
                "contrast": summary,
                "scroll_observed": id_ in observed,
            }
        )
    critical = [p for p in text + graphics if _panel_number(p.get("panel")) in first]
    critical_measured = {
        _panel_number(p.get("panel")) for p in critical if p.get("ratio") is not None
    }
    cues = validate_panel_cues(dashboard, cue_review, set(panels), first)
    critical_summary = contrast_summary(critical)
    mandatory_pass = (
        not reasons
        and bool(first)
        and first <= critical_measured
        and critical_summary["status"] == "PASS"
        and cues["status"] == "PASS"
        and not contrast_summary(text + graphics)["failed"]
    )
    return {
        "uid": dashboard.get("uid"),
        "layout": {
            "status": "FAIL" if reasons else "PASS",
            "reasons": reasons,
            "required_first_window_panels": sorted(first),
            "measured_first_window_panels": sorted(
                p.get("id")
                for p in dashboard.get("panelContainment", {}).get("panels", [])
            ),
        },
        "accessibility": {
            "status": "PASS" if mandatory_pass else "NOT_PROVEN",
            "scope": "mandatory critical elements; every remaining panel retains its measured status",
            "text": contrast_summary(text),
            "graphics": contrast_summary(graphics),
            "critical_contrast": contrast_summary(critical),
            "critical_coverage_complete": bool(first) and first <= critical_measured,
            "unmeasured_canvas_panels": sorted(unmeasured_canvas),
            "color_only_encoding_count": cues["findings"],
            "non_color_review": cues,
        },
        "panels": statuses,
    }


def assess_manifest(manifest: dict, cue_review: dict | None = None) -> dict:
    """Return scoped results; missing state/canvas evidence remains visible."""
    dashboards = [
        assess_dashboard(
            d, manifest.get("requested", {}), (cue_review or {}).get(d.get("uid"))
        )
        for d in manifest.get("dashboards", [])
    ]
    return {
        "capture_id": manifest.get("capture_id"),
        "requested": manifest.get("requested"),
        "dashboards": dashboards,
        "layout_status": "PASS"
        if dashboards and all(d["layout"]["status"] == "PASS" for d in dashboards)
        else "FAIL",
        "accessibility_status": "PASS"
        if dashboards
        and all(d["accessibility"]["status"] == "PASS" for d in dashboards)
        else "NOT_PROVEN",
    }


def native_zoom_matches(dashboard: dict, requested: dict) -> bool:
    """Require native browser API proof in addition to matching layout geometry."""
    proof = dashboard.get("nativeBrowserZoom", {})
    percent = requested.get("browser_zoom", 100)
    if not isinstance(proof, dict) or percent not in (100, 125, 150, 200):
        return False
    scale = percent / 100
    viewport = requested.get("viewport", {})
    actual = proof.get("actual", {})
    return (
        isinstance(actual, dict)
        and isinstance(viewport, dict)
        and isinstance(proof.get("method"), str)
        and proof["method"].startswith("chrome.tabs.setZoom/getZoom;")
        and proof.get("actualFactor") == scale
        and proof.get("physicalContentViewport") == viewport
        and actual.get("devicePixelRatio") == scale
        # Chromium reports the nearest integer CSS size after tab zoom.
        and actual.get("innerWidth") == round(viewport.get("width", 0) / scale)
        and actual.get("innerHeight") == round(viewport.get("height", 0) / scale)
        and actual.get("cssZoom") in {"1", "normal"}
        and bool(proof.get("browserVersion"))
    )


# First-screen narrow acceptance (F-10): both themes at 900×768 viewport.
NARROW_VIEWPORT_PROFILES = frozenset(
    (900, 768, theme, 100, "viewport") for theme in ("dark", "light")
)
SHIPPED_DASHBOARD_UIDS = frozenset(
    {
        "bioetl-control-plane-v1",
        "bioetl-dq-v2",
        "bioetl-incident-v1",
        "bioetl-overview-v2",
        "bioetl-run-explorer-v1",
    }
)


ACTIVE_DASHBOARD_UIDS = SHIPPED_DASHBOARD_UIDS | {"isFoa0z7k", "UDdpyzz7z"}


def expanded_panel_errors(dashboard: dict, requested: dict) -> list[str]:
    """Require actual zoom and visible tiles for each non-row, including children."""
    errors = []
    if not native_zoom_matches(dashboard, requested):
        errors.append("unverified native zoom")
    required = set(model_panels(dashboard))
    observed = {
        _panel_number(item.get("panel"))
        for tile in dashboard.get("scrollCapture", {}).get("tiles", [])
        for item in tile.get("panels", [])
    }
    if not required or required - observed:
        errors.append(f"missing panel evidence: {sorted(required - observed)}")
    return errors


def _renders_table(panel: dict) -> bool:
    """Follow managedCaptureVisualization for native and Selector Shell tables."""
    if panel.get("type") != "bioetl-selectorshell-panel":
        return panel.get("type") == "table"
    options = panel.get("options", {})
    mode = options.get("viewMode")
    return mode in ("rows", "runs", "record") or (
        mode == "current" and options.get("currentView", {}).get("pluginId") == "table"
    )


def _active_table_errors(dashboard: dict) -> list[str]:
    expected = {
        key for key, panel in model_panels(dashboard).items() if _renders_table(panel)
    }
    tables = dashboard.get("tablePagination", [])
    observed = [table.get("panelId") for table in tables]
    errors = _table_page_reasons(dashboard)
    if set(observed) != expected or len(observed) != len(expected):
        errors.append("table coverage differs from model")
    for table in tables:
        if not table.get("pages"):
            errors.append(f"missing table pages: {table.get('panelId')}")
    return errors


def active_capture_errors(manifest: dict, profile: str, expected: tuple) -> list[str]:
    """Bind a measured full-surface group to one cell of the active matrix."""
    errors = []
    if manifest.get("source", {}).get("dashboard_profile") != profile:
        errors.append("wrong dashboard profile")
    requested = manifest.get("requested", {})
    if _requested_profile(requested) != expected:
        errors.append("wrong viewport, theme, zoom or surface")
    rows = manifest.get("capture_context", {}).get("row_state", {})
    if rows.get("expand_collapsed_rows") is not True:
        errors.append("collapsed rows not requested")
    dashboards = manifest.get("dashboards", [])
    if sorted(d.get("uid", "") for d in dashboards) != sorted(ACTIVE_DASHBOARD_UIDS):
        errors.append("expected seven distinct active UIDs")
    for dashboard in dashboards:
        uid = dashboard.get("uid", "?")
        issues = expanded_panel_errors(dashboard, requested)
        issues.extend(_active_table_errors(dashboard))
        errors.extend(f"{uid}: {error}" for error in issues)
    return errors


def _requested_profile(requested: dict) -> tuple:
    viewport = requested.get("viewport", {})
    return (
        viewport.get("width"),
        viewport.get("height"),
        requested.get("theme"),
        requested.get("browser_zoom"),
        requested.get("capture_surface"),
    )


def _capture_identity(manifest: dict, *, strip_row_state: bool = False) -> str:
    context = manifest.get("capture_context", {})
    if strip_row_state:
        context = dict(context)
        context.pop("row_state", None)
    return json.dumps(
        {
            "source": manifest.get("source", {}).get("commit_sha"),
            "context": context,
            "base": manifest.get("base_url"),
        },
        sort_keys=True,
    )


def _narrow_uid_errors(
    manifest: dict, profile: tuple, dashboards: list, expected_uids: frozenset[str]
) -> list[str]:
    if profile not in NARROW_VIEWPORT_PROFILES or not expected_uids:
        return []
    present_uids = {
        dashboard.get("uid")
        for dashboard in dashboards
        if isinstance(dashboard.get("uid"), str)
    }
    missing_uids = sorted(expected_uids - present_uids)
    if not missing_uids:
        return []
    return [
        "narrow profile missing dashboard uids "
        f"{manifest.get('capture_id')}: {missing_uids}"
    ]


def _dashboard_theme_zoom_ok(dashboard: dict, requested: dict, viewport: dict) -> bool:
    state = dashboard.get("browserState", {})
    zoom = requested.get("browser_zoom", 100)
    expected = {
        "width": int(viewport.get("width", 0) / (zoom / 100)),
        "height": int(viewport.get("height", 0) / (zoom / 100)),
    }
    return (
        dashboard.get("actualTheme") == requested.get("theme")
        and state.get("layoutViewport") == expected
        and state.get("devicePixelRatio") == zoom / 100
    )


def _narrow_overflow_error(
    manifest: dict, profile: tuple, dashboard: dict
) -> str | None:
    geometry = dashboard.get("layoutGeometry")
    if (
        profile not in NARROW_VIEWPORT_PROFILES
        or geometry is None
        or geometry.get("horizontalOverflow") is False
    ):
        return None
    return (
        "page horizontal overflow or missing measurement: "
        f"{manifest.get('capture_id')}/{dashboard.get('uid')}"
    )


def _manifest_dashboard_errors(
    manifest: dict,
    *,
    profile: tuple,
    require_native_zoom: bool,
    expected_uids: frozenset[str],
) -> list[str]:
    requested = manifest.get("requested", {})
    viewport = requested.get("viewport", {})
    dashboards = manifest.get("dashboards", [])
    errors = _narrow_uid_errors(manifest, profile, dashboards, expected_uids)
    capture_id = manifest.get("capture_id")
    for dashboard in dashboards:
        uid = dashboard.get("uid")
        if require_native_zoom and not native_zoom_matches(dashboard, requested):
            errors.append(f"native browser zoom not proved: {capture_id}/{uid}")
        if not _dashboard_theme_zoom_ok(dashboard, requested, viewport):
            errors.append(f"actual theme/zoom mismatch: {capture_id}/{uid}")
        overflow = _narrow_overflow_error(manifest, profile, dashboard)
        if overflow is not None:
            errors.append(overflow)
    return errors


def _required_matrix_profiles() -> set[tuple]:
    required = {
        (width, height, theme, 100, "full")
        for width, height in ((1366, 768), (1440, 900), (1920, 1080))
        for theme in ("dark", "light")
    }
    required |= {
        (1366, 768, theme, zoom, "viewport")
        for theme in ("dark", "light")
        for zoom in (100, 200)
    }
    required |= set(NARROW_VIEWPORT_PROFILES)
    return required


OPERATOR_HEADER_VIEWPORTS = ((1280, 800), (1440, 900), (1920, 1080), (2560, 1440))
OPERATOR_HEADER_ZOOMS = (100, 125, 150, 200)
OPERATOR_HEADER_THEMES = ("dark", "light")
OPERATOR_HEADER_DASHBOARD_PROFILES = ("native", "adaptive")


def operator_header_required_groups() -> set[tuple]:
    """Native/Adaptive × width × theme × zoom groups for the 320-cell matrix."""
    return {
        (profile, width, height, theme, zoom)
        for profile in OPERATOR_HEADER_DASHBOARD_PROFILES
        for width, height in OPERATOR_HEADER_VIEWPORTS
        for theme in OPERATOR_HEADER_THEMES
        for zoom in OPERATOR_HEADER_ZOOMS
    }


def _css_viewport(dashboard: dict) -> dict | None:
    layout = dashboard.get("layoutFit")
    if isinstance(layout, dict) and isinstance(layout.get("cssViewport"), dict):
        return layout["cssViewport"]
    browser = dashboard.get("browserState")
    if isinstance(browser, dict) and isinstance(browser.get("layoutViewport"), dict):
        return browser["layoutViewport"]
    return None


def _panel_bounds_present(dashboard: dict) -> bool:
    panels = dashboard.get("panelContainment", {}).get("panels")
    if not isinstance(panels, list) or not panels:
        return False
    return all(
        isinstance(panel, dict)
        and isinstance(panel.get("bbox"), dict)
        and all(key in panel["bbox"] for key in ("x", "y", "width", "height"))
        for panel in panels
    )


def _focus_evidence_present(dashboard: dict) -> bool:
    if "keyboardFocus" in dashboard:
        focus = dashboard["keyboardFocus"]
        return isinstance(focus, dict) and focus.get("status") in {"PASS", "ok"}
    # Viewport captures record the Tab probe in navigationValidation. Full
    # captures may also include focus observations for chart controls.
    if "navigationValidation" in dashboard:
        navigation = dashboard["navigationValidation"]
        return (
            isinstance(navigation, dict)
            and navigation.get("status") == "ok"
            and navigation.get("focusTargetFound") is True
            and navigation.get("focusInsideNavigation") is True
            and navigation.get("focusIndicatorVisible") is True
        )
    controls = dashboard.get("seriesControls")
    if isinstance(controls, list) and controls:
        return all(
            isinstance(control, dict)
            and control.get("status") == "PASS"
            and isinstance(control.get("entries"), list)
            and bool(control["entries"])
            and all(
                isinstance(entry, dict) and entry.get("focused") is True
                for entry in control["entries"]
            )
            for control in controls
        )
    focus = dashboard.get("focusChecks")
    return (
        isinstance(focus, list)
        and bool(focus)
        and all(
            isinstance(item, dict) and item.get("focused") is True for item in focus
        )
    )


def _operator_header_group(manifest: dict) -> tuple:
    requested = manifest.get("requested", {})
    viewport = requested.get("viewport", {})
    source = manifest.get("source", {})
    return (
        source.get("dashboard_profile"),
        viewport.get("width"),
        viewport.get("height"),
        requested.get("theme"),
        requested.get("browser_zoom"),
    )


def _operator_header_dashboard_errors(
    dashboard: dict,
    requested: dict,
    capture_id: object,
    *,
    require_native_zoom: bool,
) -> list[str]:
    uid = dashboard.get("uid")
    errors: list[str] = []
    if require_native_zoom and not native_zoom_matches(dashboard, requested):
        errors.append(f"native browser zoom not proved: {capture_id}/{uid}")
    if dashboard.get("actualTheme") != requested.get("theme"):
        errors.append(f"actual theme mismatch: {capture_id}/{uid}")
    css = _css_viewport(dashboard)
    if css is None:
        errors.append(f"css viewport missing: {capture_id}/{uid}")
    elif require_native_zoom:
        actual = dashboard.get("nativeBrowserZoom", {}).get("actual", {})
        if css != {
            "width": actual.get("innerWidth"),
            "height": actual.get("innerHeight"),
        }:
            errors.append(f"css viewport mismatch: {capture_id}/{uid}")
    if not _panel_bounds_present(dashboard):
        errors.append(f"panel bounds missing: {capture_id}/{uid}")
    geometry = dashboard.get("layoutGeometry")
    if not isinstance(geometry, dict) or "horizontalOverflow" not in geometry:
        errors.append(f"overflow measurement missing: {capture_id}/{uid}")
    elif geometry.get("horizontalOverflow") is not False:
        errors.append(f"page horizontal overflow: {capture_id}/{uid}")
    if not _focus_evidence_present(dashboard):
        errors.append(f"keyboard focus evidence missing: {capture_id}/{uid}")
    if not dashboard.get("screenshotEvidence"):
        errors.append(f"screenshot evidence missing: {capture_id}/{uid}")
    return errors


def _operator_header_manifest_errors(
    manifest: dict,
    expected_uids: frozenset[str],
    *,
    require_native_zoom: bool,
) -> tuple[int, list[str]]:
    requested = manifest.get("requested", {})
    dashboards = manifest.get("dashboards", [])
    capture_id = manifest.get("capture_id")
    present = {
        dashboard.get("uid")
        for dashboard in dashboards
        if isinstance(dashboard, dict) and isinstance(dashboard.get("uid"), str)
    }
    errors: list[str] = []
    missing_uids = sorted(expected_uids - present)
    if missing_uids:
        errors.append(f"operator-header missing uids {capture_id}: {missing_uids}")
    combinations = 0
    for dashboard in dashboards:
        if not isinstance(dashboard, dict):
            errors.append(
                f"operator-header dashboard row is not an object: {capture_id}"
            )
            continue
        combinations += 1
        errors.extend(
            _operator_header_dashboard_errors(
                dashboard,
                requested,
                capture_id,
                require_native_zoom=require_native_zoom,
            )
        )
    return combinations, errors


def operator_header_matrix_coverage(
    manifests: list[dict],
    *,
    require_native_zoom: bool = True,
    required_uids: frozenset[str] | None = None,
) -> dict:
    """Fail closed unless every #14704 group has viewport, bounds, overflow and focus."""
    expected_uids = (
        SHIPPED_DASHBOARD_UIDS if required_uids is None else frozenset(required_uids)
    )
    observed: set[tuple] = set()
    errors: list[str] = []
    combinations = 0
    revisions = {m.get("source", {}).get("commit_sha") for m in manifests}
    if len(revisions) != 1 or not all(
        isinstance(sha, str)
        and len(sha) == 40
        and all(c in "0123456789abcdef" for c in sha)
        for sha in revisions
    ):
        errors.append("operator-header matrix requires one source commit")
    for manifest in manifests:
        observed.add(_operator_header_group(manifest))
        counted, manifest_errors = _operator_header_manifest_errors(
            manifest,
            expected_uids,
            require_native_zoom=require_native_zoom,
        )
        combinations += counted
        errors.extend(manifest_errors)
    missing = sorted(operator_header_required_groups() - observed)
    expected_combinations = len(operator_header_required_groups()) * len(expected_uids)
    if combinations != expected_combinations and not missing:
        errors.append(
            f"operator-header combination count {combinations} != {expected_combinations}"
        )
    return {
        "status": "PASS" if not missing and not errors else "NOT_PROVEN",
        "missing_groups": missing,
        "errors": errors,
        "observed_combinations": combinations,
        "expected_combinations": expected_combinations,
    }


def matrix_coverage(
    manifests: list[dict],
    *,
    require_native_zoom: bool = False,
    required_uids: frozenset[str] | None = None,
) -> dict:
    """Require fixed, matching source/context and every mandatory actual profile."""
    profiles = set()
    errors: list[str] = []
    expected_uids = (
        SHIPPED_DASHBOARD_UIDS if required_uids is None else frozenset(required_uids)
    )
    for manifest in manifests:
        profile = _requested_profile(manifest.get("requested", {}))
        profiles.add(profile)
        errors.extend(
            _manifest_dashboard_errors(
                manifest,
                profile=profile,
                require_native_zoom=require_native_zoom,
                expected_uids=expected_uids,
            )
        )
    # Row expansion belongs to the profile and does not change selected inputs.
    contexts = {
        _capture_identity(manifest, strip_row_state=True) for manifest in manifests
    }
    if len(contexts) != 1:
        errors.append("source/runtime/time/variable context differs across profiles")
    missing = sorted(_required_matrix_profiles() - profiles)
    return {
        "status": "PASS" if not missing and not errors else "NOT_PROVEN",
        "missing_profiles": missing,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    """Write an immutable assessment directory for explicit immutable manifests."""
    from scripts.engineering.common.repo_paths import (
        confined_io_path,
        read_bytes_confined,
        read_text_confined,
        write_text_confined,
    )
    from scripts.ops.observability.grafana.capture_provenance import verify_capture

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cue-review", type=Path)
    parser.add_argument("--require-native-browser-zoom", action="store_true")
    parser.add_argument(
        "--operator-header-matrix",
        action="store_true",
        help="Require the #14704 320-combination Native/Adaptive matrix.",
    )
    args = parser.parse_args(argv)
    # S8707: rebuild CLI/LLM paths under a trusted root before any filesystem sink.
    repo_root = confined_io_path(args.repo_root, allow_external_absolute=True)
    manifest_paths = [
        confined_io_path(path, root=repo_root, allow_external_absolute=True)
        for path in args.manifests
    ]
    output_dir = confined_io_path(
        args.output_dir, root=repo_root, allow_external_absolute=True
    )
    cue_review_path = (
        None
        if args.cue_review is None
        else confined_io_path(
            args.cue_review, root=repo_root, allow_external_absolute=True
        )
    )
    shipped = Path(__file__).resolve().parents[4] / "grafana" / "dashboards"
    if output_dir.is_relative_to(shipped) or shipped.is_relative_to(output_dir):
        raise ValueError("assessment output must not overwrite shipped dashboard JSON")
    output_dir.mkdir(parents=True, exist_ok=False)  # NOSONAR - confined_io_path
    manifests = [
        json.loads(
            read_text_confined(path, root=repo_root, allow_external_absolute=True)
        )
        for path in manifest_paths
    ]
    # RF-005 and header v3 explicitly select only the five operator models.
    # The seven-board matrix verifies the full set in its own runner.
    provenance = [
        verify_capture(path, repo_root=repo_root, operator_only=True)
        for path in manifest_paths
    ]
    references = [
        {
            "file": str(path),
            "sha256": hashlib.sha256(
                read_bytes_confined(path, root=repo_root, allow_external_absolute=True)
            ).hexdigest(),
        }
        for path in manifest_paths
    ]
    review = (
        json.loads(
            read_text_confined(
                cue_review_path, root=repo_root, allow_external_absolute=True
            )
        )
        if cue_review_path is not None
        else None
    )
    review_errors = (
        review_binding_errors(review, manifests, references)
        if review
        else ["source-bound review missing"]
    )
    assessments = [
        assess_manifest(
            m, review.get("panels") if review and not review_errors else None
        )
        for m in manifests
    ]
    common = {
        "review_errors": review_errors,
        "scenarios": review.get("scenarios") if review else None,
        "manifests": references,
        "provenance": provenance,
        "matrix": (
            operator_header_matrix_coverage(manifests)
            if args.operator_header_matrix
            else matrix_coverage(
                manifests, require_native_zoom=args.require_native_browser_zoom
            )
        ),
    }
    outputs = {
        "reflow-results.json": {**common, "profiles": assessments},
        "contrast-measurements.json": {
            "manifests": references,
            "profiles": [
                {
                    "capture_id": m.get("capture_id"),
                    "dashboards": [
                        {
                            "uid": d.get("uid"),
                            "text": measurement_pairs(d, "text"),
                            "graphics": measurement_pairs(d, "graphics"),
                        }
                        for d in m.get("dashboards", [])
                    ],
                }
                for m in manifests
            ],
        },
        "accessibility-status.json": {
            **common,
            "status": "PASS"
            if not review_errors
            and common["matrix"]["status"] == "PASS"
            and all(p["status"] == "PASS" for p in provenance)
            and all(a["accessibility_status"] == "PASS" for a in assessments)
            else "NOT_PROVEN",
            "profiles": assessments,
            "scope": "critical coverage is mandatory; unsupported remaining panels and unavailable scenarios remain explicit",
        },
    }
    for name, payload in outputs.items():
        write_text_confined(
            output_dir / name,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            root=output_dir,
            allow_external_absolute=True,
        )
    return 0 if outputs["accessibility-status.json"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
