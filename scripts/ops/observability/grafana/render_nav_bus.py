#!/usr/bin/env python3
"""Render the canonical BioETL dashboard navigation bus (panel id=1000).

Generates sanitizer-safe HTML + machine-readable panel.links for every shipped
dashboard. Run from repo root:

    python scripts/ops/observability/grafana/render_nav_bus.py
"""

from __future__ import annotations

import argparse
import html
import hashlib
import os

import yaml
import json
import re
import sys
from pathlib import Path
from typing import Any, cast

from scripts.ops.observability.grafana._latest_complete_run_panel import (
    stamp_latest_complete_run_panel,
)
from scripts.ops.observability.grafana._selected_run_panels import (
    SELECTED_RUN_STATUS_TITLES,
    render_run_catalog_badge,
    stamp_selected_run_panels,
    stamp_selector_columns,
)
from scripts.ops.observability.grafana.action_target_routes import (
    ACTION_DASHBOARD_UID_BY_TARGET,
)
from scripts.ops.observability.grafana.dashboard_context_links import (
    DASHBOARD_TITLES,
    PATH_BY_UID,
    RUN_EXPLORER_RESET_URL,
    build_handoff_url,
)

_NATIVE_DASHBOARD_PATH = "grafana/dashboards"
ROOT = Path(__file__).resolve().parents[4]
if __package__ in {None, ""}:
    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
DASH_DIR = ROOT / "grafana" / "dashboards"
_SELECTOR_CONTRACT_PATH = (
    ROOT / "docs/03-guides/dashboards/contracts/selector-contracts.yaml"
)
# Grafana VariableHide.inControlsMenu.
_CONTROLS_MENU = 3
CUSTOM_WIDTH = "custom.width"
_SELECT_RUN_OR_SOURCE_UNAVAILABLE = (
    "SELECT RUN if no Run ID is selected. "
    "SOURCE TIMEOUT / SOURCE QUEUE / SOURCE ERROR if the source failed."
)
_LEGACY_HTTP_FAILURE_COPY = "Backend failure renders as QUERY ERROR and must not be interpreted as an empty successful response."
_HTTP_FAILURE_COPY = "Backend failure indicates an unavailable source and must not be interpreted as an empty successful response."
HTTP_EVIDENCE_STATES = (
    "VALID EMPTY means an empty successful response; it does not replace "
    f"UNKNOWN for missing required evidence. {_HTTP_FAILURE_COPY}"
)

# Full portfolio bus. Order is the five-dashboard numbering.
_BUS_UIDS: tuple[str, ...] = (
    # v2 is canonical. Isolated 100000 is legacy / «не использовать»
    "bioetl-run-explorer-v1",
    "bioetl-control-plane-v1",
    "bioetl-overview-v2",
    "bioetl-dq-v2",
    "bioetl-incident-v1",
)
BUS: list[dict[str, str]] = [
    {
        "uid": uid,
        "title": DASHBOARD_TITLES[uid],
        "path": PATH_BY_UID[uid],
    }
    for uid in _BUS_UIDS
]

FILE_BY_UID = {
    "bioetl-control-plane-v1": "bioetl-control-plane-v1.json",
    "bioetl-overview-v2": "bioetl-overview-v2.json",
    "bioetl-dq-v2": "bioetl-dq-v2.json",
    "bioetl-incident-v1": "bioetl-incident-v1.json",
    "bioetl-run-explorer-v1": "bioetl-run-explorer-v1.json",
}

# Phase 2 (rev7 §2.1): Data Quality is a first-class bus chip on all five boards.
_NAV_HIDDEN_UIDS: frozenset[str] = frozenset()


def _lf_normalized_sha256(path: Path) -> str:
    """SHA-256 of file bytes after CRLF/CR → LF normalisation (F-01)."""
    payload = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(payload).hexdigest()


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text via temp → os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


_ADAPTIVE_PROFILE_FIELDS = ("canonical_sha256", "module_sha256", "plugin_version")


def build_adaptive_profile_outputs(root: Path) -> dict[Path, str]:
    """Derive adaptive JSON, provisioning, and provenance profile from natives."""
    from scripts.ops.observability.grafana._audit_presentation import (
        project_adaptive_dashboard,
    )

    outputs: dict[Path, str] = {}
    hashes: dict[str, str] = {}
    for path in sorted((root / _NATIVE_DASHBOARD_PATH).glob("*.json")):
        raw = path.read_text(encoding="utf-8")
        hashes[path.name] = _lf_normalized_sha256(path)
        outputs[root / "grafana/dashboards-adaptive" / path.name] = (
            json.dumps(
                project_adaptive_dashboard(json.loads(raw)),
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    for path in sorted((root / _NATIVE_DASHBOARD_PATH / "service").glob("*.json")):
        relative = Path("service") / path.name
        hashes[relative.as_posix()] = _lf_normalized_sha256(path)
        outputs[root / "grafana/dashboards-adaptive" / relative] = path.read_text(
            encoding="utf-8"
        )
    provider = yaml.safe_load(
        (root / "grafana/provisioning/dashboards/bioetl.yaml").read_text(
            encoding="utf-8"
        )
    )
    for item in provider["providers"]:
        item["options"]["path"] = item["options"]["path"].replace(
            "/var/lib/grafana/dashboards/", "/var/lib/grafana/dashboards-adaptive/"
        )
    outputs[root / "grafana/provisioning/dashboards-adaptive/bioetl.yaml"] = (
        yaml.safe_dump(provider, sort_keys=False)
    )
    bundle = root / "grafana/plugins/bioetl-selectorshell-panel/dist-adaptive"
    outputs[root / "grafana/dashboards-adaptive/profile.json"] = (
        json.dumps(
            {
                "profile": "adaptive-table-v1",
                "selection": "explicit_local_only",
                "native_fallback": _NATIVE_DASHBOARD_PATH,
                "canonical_sha256": hashes,
                "plugin_version": json.loads(
                    (bundle / "plugin.json").read_text(encoding="utf-8")
                )["info"]["version"],
                "module_sha256": hashlib.sha256(
                    (bundle / "module.js").read_bytes()
                ).hexdigest(),
            },
            indent=2,
        )
        + "\n"
    )
    return outputs


def _profile_provenance_drift(
    *, expected: dict[str, Any], actual: dict[str, Any], rel: str
) -> list[str]:
    """Emit one token per drifted provenance field, else content drift."""
    field_hits = [
        f"{field}:{rel}"
        for field in _ADAPTIVE_PROFILE_FIELDS
        if actual.get(field) != expected.get(field)
    ]
    return field_hits or [f"content:{rel}"]


def _single_adaptive_path_drift(
    path: Path,
    content: str,
    *,
    root: Path,
    profile_path: Path,
) -> list[str]:
    """Classify drift for one derived adaptive artifact."""
    rel = path.relative_to(root).as_posix()
    if not path.is_file():
        return [f"missing:{rel}"]
    existing = path.read_text(encoding="utf-8")
    if existing == content:
        return []
    if path.resolve() != profile_path:
        return [f"content:{rel}"]
    expected = json.loads(content)
    try:
        actual = json.loads(existing)
    except json.JSONDecodeError:
        return [f"content:{rel}"]
    return _profile_provenance_drift(expected=expected, actual=actual, rel=rel)


def collect_adaptive_profile_drift(
    outputs: dict[Path, str], *, root: Path
) -> list[str]:
    """Return distinct drift tokens; profile provenance fields are separate."""
    profile_path = (root / "grafana/dashboards-adaptive/profile.json").resolve()
    drift: list[str] = []
    for path, content in outputs.items():
        drift.extend(
            _single_adaptive_path_drift(
                path, content, root=root, profile_path=profile_path
            )
        )
    return drift


def generate_adaptive_profile(*, check: bool = False, root: Path | None = None) -> int:
    """Project the optional profile behind the existing navigation renderer."""
    base = root if root is not None else ROOT
    outputs = build_adaptive_profile_outputs(base)
    if check:
        drift = collect_adaptive_profile_drift(outputs, root=base)
        if drift:
            print("Adaptive profile drift: " + ", ".join(drift))
            return 1
        print("Adaptive profile current")
        return 0
    for path, content in outputs.items():
        _atomic_write_text(path, content)
    print("Generated explicit adaptive profile; native fallbacks unchanged")
    return 0


def write_dashboard_source(path: Path, serialized: str, *, root: Path) -> None:
    """Persist generated JSON only within either canonical dashboard profile."""
    target = path.resolve()
    allowed = {
        (root / _NATIVE_DASHBOARD_PATH).resolve(),
        (root / "grafana/dashboards-prometheus-only").resolve(),
    }
    if target.parent not in allowed or target.suffix != ".json":
        raise ValueError("Dashboard generator output must stay in a canonical profile")
    payload = json.loads(serialized)
    if not isinstance(payload, dict):
        raise ValueError("Dashboard generator output must be a JSON object")
    from scripts.ops.observability.grafana._audit_presentation import (
        stamp_audit_presentation,
    )

    stamp_audit_presentation(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _validate_action_route_uids() -> None:
    """Fail closed when an action target points outside the shipped portfolio."""
    unknown = set(ACTION_DASHBOARD_UID_BY_TARGET.values()) - set(FILE_BY_UID)
    if unknown:
        raise SystemExit(
            f"action routes reference unknown dashboard UIDs: {sorted(unknown)}"
        )


NAV_DISPLAY_TITLE = "Navigate Dashboards"
NAV_HEIGHT = 2
# Visible v3 labels stay separate from numbered dashboard titles and URL slugs.
NAV_VISIBLE_LABELS: dict[str, str] = {
    "bioetl-run-explorer-v1": "Runs",
    "bioetl-control-plane-v1": "Replay",
    "bioetl-overview-v2": "Overview",
    "bioetl-dq-v2": "Quality",
    "bioetl-incident-v1": "Incidents",
}
# Unified Top Command Rail v4: portfolio numbering 1-5 in one top rail.
NAV_PRESENTATION_ROWS: tuple[tuple[str, ...], ...] = (_BUS_UIDS,)
# Header geometry (x, y, w, h): unified Top Command Rail (panel 1000) pinned at
# (0, 0, 24, 2) across all five operator dashboards.
_OPERATOR_HEADER_GEOMETRY: dict[str, dict[int, tuple[int, int, int, int]]] = {
    "bioetl-run-explorer-v1": {
        1000: (0, 0, 24, 2),
        1: (0, 2, 24, 2),
        3010: (0, 4, 24, 30),
    },
    "bioetl-control-plane-v1": {
        1000: (0, 0, 24, 2),
        9422: (0, 2, 14, 5),
        9400: (14, 2, 10, 5),
    },
    "bioetl-overview-v2": {
        1000: (0, 0, 24, 2),
        9603: (0, 2, 14, 5),
        9604: (14, 2, 10, 5),
    },
    "bioetl-dq-v2": {
        1000: (0, 0, 24, 2),
        9400: (0, 2, 14, 5),
        9402: (14, 2, 10, 5),
    },
    "bioetl-incident-v1": {
        1000: (0, 0, 24, 2),
        9401: (0, 2, 14, 5),
        9400: (14, 2, 10, 5),
    },
}
_OPERATOR_CONTENT_Y: dict[str, int] = {
    "bioetl-run-explorer-v1": 4,
    "bioetl-control-plane-v1": 7,
    "bioetl-overview-v2": 7,
    "bioetl-dq-v2": 7,
    "bioetl-incident-v1": 7,
}
_OPERATOR_PREVIOUS_CONTENT_Y: dict[str, int] = {
    "bioetl-run-explorer-v1": 2,
    "bioetl-control-plane-v1": 5,
    "bioetl-overview-v2": 7,
    "bioetl-dq-v2": 5,
    "bioetl-incident-v1": 5,
}
# Shared link-only band reserves two wrapped rows with native 16px links.
# Verify narrow/200% reflow in the browser after Grafana sanitization.
# Interim bounds for compacting the inherited navigation templates. Final
# dashboard geometry is stamped below and verified against layout-budgets.yaml.
VIEWPORT_ROWS = 18
FIRST_WINDOW_PANEL_BOTTOM = 17
# First-window copy that was explicitly designed and tested at h=3 must not be
# sacrificed when the shared navigation grows to its canonical h=4.
_MINIMUM_FIRST_WINDOW_HEIGHTS: dict[str, dict[int, int]] = {
    "bioetl-run-explorer-v1": {1: 3, 3010: 12},
    "bioetl-incident-v1": {2005: 4, 2010: 4},
    # GD-27: wrapping Reason on full-width DQ status needs h>=6.
    "bioetl-dq-v2": {9406: 6},
    "bioetl-control-plane-v1": {},
}
# Donors used when the provenance text rail is already at h=3. Values are the
# minimum height after reclaiming one native-zoom nav row.
_FALLBACK_COMPACTION_HEIGHTS: dict[str, dict[int, int]] = {
    "bioetl-run-explorer-v1": {3010: 10},
    "bioetl-overview-v2": {9002: 5},
}
_CONTROL_PLANE_FIRST_WINDOW_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    9400: (0, 3, 15, 3),
    9422: (15, 3, 9, 3),
    9418: (0, 6, 15, 8),
    9416: (15, 6, 9, 8),
}
_CONTROL_PLANE_FIRST_DETAIL_ROW_Y = 14
# Runtime already owns current readiness as 9401 Monitor Pipeline Status.
_TRUST_DROP_PANEL_IDS = frozenset({9401, 9404, 9452})
_TRUST_MOVE_PANEL_IDS = frozenset(
    {
        891,
        892,
        893,
        907,
        894,
        130,
        3,
        104,
        120,
        101,
        102,
        103,
        121,
        134,
        5,
        135,
        105,
        106,
        908,
        2,
        1,
        132,
        133,
        131,
        7,
        4,
        136,
        6,
        111,
        122,
        137,
        138,
        107,
        108,
        109,
        110,
        112,
        9491,
    }
)
_TRUST_DROP_EMPTY_ROW_IDS = frozenset({903, 904, 9490})
_RUNTIME_RANGE_ROW_ID = 8800
_RUNTIME_PANEL_ID_REMAP = {4: 8804, 5: 8805, 6: 8806, 7: 8807}
_MOVED_TRUST_RANGE_PANELS: list[dict[str, Any]] = []
_MOVED_RUNTIME_FLEET: list[dict[str, Any]] = []
_RUNTIME_SELECTED_IDS = (1000, 9400, 9998, 9402, 9403)
_RUNTIME_DROP_IDS = frozenset({22460, 9451, 9452, 9460})
_RUNTIME_FLEET_ID_REMAP = {9401: 18940}
_RUNTIME_FLEET_ROW_ID = 8808
_RUNTIME_SELECTED_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    9400: (0, 2, 14, 4),
    9998: (14, 2, 10, 5),
    9402: (0, 7, 12, 7),
    9403: (12, 7, 12, 7),
}
_INCIDENT_FIRST_WINDOW_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    2010: (0, 8, 24, 5),
    2005: (0, 13, 24, 4),
}
_DQ_SELECTED_RUN_IDS = (1000, 9400, 9406, 9402, 9403)
_DQ_SCOPE_DESCRIPTION = (
    "SELECTED RUN · This page assesses the selected Run ID from saved HTTP "
    "evidence. CURRENT pipeline status and TIME RANGE scores are not on "
    "this page. A time-range value never proves this run."
)
_DQ_SCOPE_HTML = (
    '<div style="padding:4px 10px;border-left:4px solid #6b7280;font-size:16px;'
    'line-height:1.2;white-space:normal;overflow-wrap:anywhere"><div style="max-width:96ch">'
    "SELECTED RUN · Saved evidence for the selected Run ID. "
    "CURRENT pipeline status and TIME RANGE scores are not on this page. "
    "A time-range value never proves this run."
    "</div></div>"
)
_OVERVIEW_FIRST_WINDOW_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    99: (0, 2, 17, 3),
    9604: (17, 2, 7, 3),
    9603: (0, 5, 12, 7),
    # Phase 4.3 / rev7 §4.3: h in 7–8 with limitField=6 (JSON authoring source).
    9002: (12, 5, 12, 8),
    9300: (0, 12, 24, 7),
}
# Keep saved-run context and domain assessment above the first-window fold.
_OVERVIEW_ANSWER_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    1000: (0, 0, 24, 2),
    9603: (0, 2, 14, 5),
    9604: (14, 2, 10, 5),
    99: (0, 7, 10, 9),
    9002: (10, 7, 14, 9),
    9300: (0, 16, 24, 6),
    9605: (0, 22, 12, 5),
    9606: (12, 22, 12, 5),
    9480: (0, 34, 15, 6),
    9481: (15, 34, 9, 6),
    9460: (0, 40, 15, 9),
    9482: (15, 40, 9, 9),
    9483: (0, 49, 24, 6),
}
_DQ_FIRST_WINDOW_GEOMETRY: dict[int, tuple[int, int, int, int]] = {
    9400: (0, 2, 24, 3),
    # GD-27: h=6 for wrapping Reason; later packers place 9403 under this.
    9406: (0, 5, 24, 6),
    9402: (0, 10, 12, 7),
    9403: (12, 10, 12, 7),
}
_RECOVERY_ACTION_HTML = (
    '<div style="padding:4px 10px;border-left:4px solid #6b7280;line-height:1.2;'
    'font-size:16px;white-space:normal;overflow-wrap:anywhere;max-width:96ch">'
    "Pipeline<br>${pipeline:text}<br>"
    'Run ID<br><code style="font:inherit;background:none;border:0;padding:0">${run_id}</code><br>'
    "Review the exact replay assessment for this Run ID.</div>"
)
_RUN_EXPLORER_UID = "bioetl-run-explorer-v1"
CHIP_BASE = (
    "box-sizing:border-box;flex:1 1 0;min-width:0;max-width:100%;"
    "text-align:center;padding:1px 4px;border-radius:4px;"
    "font:600 16px/18px Arial,Liberation Sans,sans-serif;"
    "font-weight:600;line-height:18px;overflow-wrap:anywhere;white-space:normal"
)
# Theme-safe fallback chips (WCAG AAA text >=7:1, AA non-text >=3:1 on dark and light);
# bioetl-compactchrome-app applies adaptive dark/light tokens, hover/active states, and markers.
LINK_STYLE = (
    f"{CHIP_BASE};color:#f8fafc;background:#1e293b;"
    "border:2px solid #718096;text-decoration:none"
)
# Current chip: light-sky fill + sky-600 border + bottom indicator bar (no link-like underline).
# Phase 2 (rev7 §2.1): non-link <span class="bioetl-nav-current"> — not <a>.
CURRENT_STYLE = (
    f"{CHIP_BASE};color:#0c4a6e;background:#e0f2fe;border:2px solid #0284c7;"
    "box-shadow:inset 0 -3px 0 #0284c7;font-weight:700;"
    "cursor:default;pointer-events:none;display:block"
)
# Unified Top Command Rail v4 (w=24, h=2 across all 5 operator dashboards):
# Single row on desktop (1280-2560px @ 100%); wraps cleanly to two rows (26px + 3px + 24px = 53px)
# within the h=2 content box at 200% zoom, keeping 100px right reserve for Grafana toolbar.
CONTAINER_STYLE = (
    "display:flex;flex-wrap:wrap;gap:3px 8px;align-items:center;"
    "box-sizing:border-box;padding:0 100px 0 2px;overflow:visible;"
    "white-space:normal;font-size:16px"
)
NAV_ROW_STYLE = (
    "display:flex;flex:1 1 390px;max-width:520px;min-width:0;"
    "gap:4px;align-items:stretch"
)
NAV_TOOLBAR_ROW_STYLE = NAV_ROW_STYLE
_PROVIDER_SELECTOR = "$provider"
_PROVIDER_VARIABLE_UIDS = {"bioetl-incident-v1"}
_PRESERVE_SCOPE_TOOLTIP = "Preserves selected scope and time range."

NAV_DESCRIPTION = (
    "Sanitizer-compatible Unified Top Command Rail v4 with native keyboard focus. "
    "Pinned at (x=0, y=0, w=24, h=2) across all five operator dashboards in canonical order: "
    "Runs | Replay | Overview | Quality | Incidents. Visible labels omit numeric prefixes; "
    "interactive links carry full dashboard titles in aria-label and title, while the "
    'non-interactive <span class="bioetl-nav-current"> carries aria-current=page, title, '
    "and an inline bottom indicator bar (enhanced with adaptive dark/light tokens, active dot, "
    "and reset cue by bioetl-compactchrome-app) so active state is not color-only and is not a link. "
    "Slugs are the Grafana title slugs. Catalog status and Retry stay right-aligned on desktop and "
    "wrap cleanly at 200% zoom. Handoffs open same-tab, preserve current time range, and "
    "document scope reset or context mapping on cross-scope transitions."
)


def _url_for(target: dict[str, str], *, source_uid: str) -> str:
    if target["uid"] == _RUN_EXPLORER_UID:
        return RUN_EXPLORER_RESET_URL
    return build_handoff_url(target["uid"], source_uid=source_uid, template=True)


def _html_href(url: str) -> str:
    return (
        url.replace("&", "&amp;").replace("$", "$")  # keep template vars
    )


def nav_link_tooltip(*, source_uid: str, target: dict[str, str]) -> str:
    """Return operator tooltip copy for one nav-bus handoff.

    Cross-scope URL mutations from ``build_handoff_url`` are listed as
    ``Scope reset: ...``. Same-scope handoffs use the design-system preserve
    phrase. The tooltip never claims a selector the destination contract does
    not receive.
    """
    base = target["title"]
    target_uid = target["uid"]
    if target_uid == _RUN_EXPLORER_UID:
        return (
            f"{base}. Scope reset: Workflow, Pipeline and Run Type return to All. "
            "Clears the selected Run ID and search. Preserves the time range."
        )
    if source_uid == _RUN_EXPLORER_UID and target_uid == "bioetl-overview-v2":
        return (
            f"{base}. {_PRESERVE_SCOPE_TOOLTIP} Context mapping: selected Run ID "
            "opens saved-run evidence; Run ID search stays in Run Explorer."
        )
    if target_uid == "bioetl-provider-health-v2":
        return f"{base}. {_PRESERVE_SCOPE_TOOLTIP} Preserves pipeline context."
    return f"{base}. {_PRESERVE_SCOPE_TOOLTIP}"


def _chip_html(item: dict[str, str], *, current_uid: str, source_uid: str) -> str:
    visible = NAV_VISIBLE_LABELS.get(item["uid"], item["title"].split(". ", 1)[-1])
    accessible = html.escape(item["title"], quote=True)
    if item["uid"] == current_uid:
        return (
            f'<span class="bioetl-nav-current" aria-current="page" '
            f'data-current="page" title="{accessible}" '
            f'style="{CURRENT_STYLE}">{visible}</span>'
        )
    tooltip = nav_link_tooltip(source_uid=source_uid, target=item)
    title_attr = html.escape(tooltip, quote=True)
    href = _html_href(_url_for(item, source_uid=source_uid))
    return (
        f'<a class="bioetl-nav-link" style="{LINK_STYLE}" title="{title_attr}" '
        f'aria-label="{accessible}" href="{href}">{visible}</a>'
    )


def render_html(*, current_uid: str) -> str:
    """Render the Unified Top Command Rail v4 destinations and catalog status/retry slot."""
    parts: list[str] = [
        f'<div class="bioetl-nav" role="navigation" '
        f'aria-label="BioETL dashboards" '
        f'style="{CONTAINER_STYLE}">',
    ]
    by_uid = {item["uid"]: item for item in BUS}
    for row in NAV_PRESENTATION_ROWS:
        chips = "".join(
            _chip_html(by_uid[uid], current_uid=current_uid, source_uid=current_uid)
            for uid in row
            if uid not in _NAV_HIDDEN_UIDS
        )
        parts.append(
            f'<div class="bioetl-nav-row" style="{NAV_ROW_STYLE}">{chips}</div>'
        )
    extras = None
    if current_uid == _RUN_EXPLORER_UID:
        extras = {"lookup_run_id": "$lookup_run_id"}
    elif current_uid == "bioetl-incident-v1":
        extras = {
            "provider": _PROVIDER_SELECTOR,
            "alert_history": "$alert_history",
            "read_latency_quantile": "$read_latency_quantile",
        }
    retry_url = build_handoff_url(current_uid, source_uid=current_uid, extras=extras)
    parts.extend((render_run_catalog_badge(retry_href=_html_href(retry_url)), "</div>"))
    return "".join(parts)


def render_links(*, current_uid: str) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for item in BUS:
        if item["uid"] == current_uid or item["uid"] in _NAV_HIDDEN_UIDS:
            continue
        links.append(
            {
                "title": NAV_VISIBLE_LABELS[item["uid"]],
                "url": _url_for(item, source_uid=current_uid),
                "tooltip": nav_link_tooltip(source_uid=current_uid, target=item),
                "type": "link",
                "icon": "dashboard",
                "targetBlank": False,
                "keepTime": False,
                "includeVars": False,
                "asDropdown": False,
                "tags": [],
            }
        )
    return links


def _document_required_http_evidence(payload: dict[str, Any]) -> None:
    """Distinguish absent required run evidence from a successful empty listing."""
    required_panels = {
        "bioetl-control-plane-v1": {9406, 9408, 9413, 9414, 9418, 9422},
        "bioetl-dq-v2": {9403, 9460},
        "bioetl-incident-v1": {9460, 9463},
        "bioetl-overview-v2": {9300, 9460, 9482},
    }.get(payload.get("uid"), set())
    from scripts.ops.observability.grafana._source_ui_states import SOURCE_FAILURE_BRIEF

    explanation = (
        " Empty is a coverage gap: required saved evidence is missing, not a pass. "
        + SOURCE_FAILURE_BRIEF
    )
    for panel in _walk_panels(payload.get("panels", [])):
        if panel.get("id") in required_panels:
            description = str(panel.get("description", ""))
            if explanation not in description:
                panel["description"] = description + explanation


_SOURCE_COPY_PANELS = {
    "bioetl-control-plane-v1": {9406, 9413, 9414},
    "bioetl-dq-v2": {9400},
    "bioetl-incident-v1": {9463},
    "bioetl-overview-v2": {99},
}
_COVERAGE_GAP_COPY = (
    "Empty is a coverage gap: required saved evidence is missing, not a pass."
)


def _normalize_required_source_copy(payload: dict[str, Any]) -> None:
    """Use one evidence-gap explanation and the operator-facing source labels."""
    from scripts.ops.observability.grafana._source_ui_states import SOURCE_FAILURE_BRIEF

    selected_ids = _SOURCE_COPY_PANELS.get(payload.get("uid"), set())
    if not selected_ids:
        return
    for panel in _walk_panels(payload.get("panels", [])):
        if panel.get("id") not in selected_ids:
            continue
        description = panel["description"]
        for stale in (
            SOURCE_FAILURE_BRIEF,
            _COVERAGE_GAP_COPY,
            "Empty is a coverage gap, not a pass.",
            "Request failure is QUERY ERROR.",
            "Request failure is Source unavailable.",
        ):
            description = description.replace(stale, "")
        description = description.replace(
            "UNKNOWN is missing evidence; request failure is Source unavailable.",
            "UNKNOWN is missing evidence.",
        )
        panel["description"] = " ".join(
            f"{description} {_COVERAGE_GAP_COPY} {SOURCE_FAILURE_BRIEF}".split()
        )


def _walk_panels(panels: list[object]) -> list[dict[str, Any]]:
    discovered: list[dict[str, Any]] = []
    stack = list(panels)
    while stack:
        panel = stack.pop(0)
        if not isinstance(panel, dict):
            continue
        discovered.append(panel)
        nested = panel.get("panels")
        if isinstance(nested, list):
            stack[0:0] = nested
    return discovered


def _remove_obsolete_provider_handoff_variable(payload: dict[str, Any]) -> None:
    templating = payload.setdefault("templating", {})
    if not isinstance(templating, dict):
        raise SystemExit("dashboard templating must be an object")
    variables = templating.setdefault("list", [])
    if not isinstance(variables, list):
        raise SystemExit("dashboard templating.list must be an array")
    variables[:] = [
        item
        for item in variables
        if not (
            isinstance(item, dict)
            and item.get("name") == "provider"
            and item.get("label") == "Provider handoff"
        )
    ]


_PROVIDER_HANDOFF_NEEDLE = "var-provider=$provider"
_PROVIDER_HANDOFF_UNKNOWN = "var-provider=All"


def _rewrite_provider_handoff_text(text: str) -> str:
    return text.replace(_PROVIDER_HANDOFF_NEEDLE, _PROVIDER_HANDOFF_UNKNOWN)


def _rewrite_mapping_provider_handoffs(value: dict[str, Any]) -> None:
    for key, item in value.items():
        if isinstance(item, str):
            value[key] = _rewrite_provider_handoff_text(item)
        else:
            _fail_closed_provider_handoffs(item, provider_declared=False)


def _rewrite_list_provider_handoffs(value: list[object]) -> None:
    for index, item in enumerate(value):
        if isinstance(item, str):
            value[index] = _rewrite_provider_handoff_text(item)
        else:
            _fail_closed_provider_handoffs(item, provider_declared=False)


def _fail_closed_provider_handoffs(value: object, *, provider_declared: bool) -> None:
    if provider_declared:
        return
    if isinstance(value, dict):
        _rewrite_mapping_provider_handoffs(value)
        return
    if isinstance(value, list):
        _rewrite_list_provider_handoffs(value)


def _root_panels(panels: list[object]) -> list[dict[str, Any]]:
    """Return root panels without collapsed-row children."""
    return [panel for panel in panels if isinstance(panel, dict)]


def _panel_grid(panel: object) -> dict[str, Any] | None:
    if not isinstance(panel, dict):
        return None
    grid = panel.get("gridPos")
    return grid if isinstance(grid, dict) else None


def _panel_geometry(panel: object) -> tuple[dict[str, Any], int, int] | None:
    grid = _panel_grid(panel)
    if grid is None:
        return None
    y = grid.get("y")
    height = grid.get("h")
    if not isinstance(y, int) or not isinstance(height, int):
        return None
    return grid, y, height


def _first_window_overflow(panels: list[object]) -> int:
    overflow = 0
    for panel in _root_panels(panels):
        geometry = _panel_geometry(panel)
        if panel.get("type") == "row" or geometry is None:
            continue
        _, y, height = geometry
        if 0 <= y < VIEWPORT_ROWS:
            overflow = max(overflow, y + height - FIRST_WINDOW_PANEL_BOTTOM)
    return overflow


def _slack_candidate(
    panel: dict[str, Any],
    *,
    nav: dict[str, Any],
    overflow: int,
) -> tuple[int, dict[str, Any]] | None:
    geometry = _panel_geometry(panel)
    if panel is nav or panel.get("type") != "text" or geometry is None:
        return None
    _, y, height = geometry
    if panel.get("id") == 1000 or y >= VIEWPORT_ROWS or height - overflow < 3:
        return None
    return y, panel


def _shift_root_panels_up(
    panels: list[object],
    *,
    excluded_ids: frozenset[int],
    from_y: int,
    delta: int,
) -> None:
    for panel in _root_panels(panels):
        geometry = _panel_geometry(panel)
        if id(panel) in excluded_ids or geometry is None:
            continue
        grid, y, _ = geometry
        if y >= from_y:
            grid["y"] = y - delta


def _shift_root_panels_down(
    panels: list[object],
    *,
    excluded_ids: frozenset[int],
    from_y: int,
    delta: int,
) -> None:
    for panel in _root_panels(panels):
        geometry = _panel_geometry(panel)
        if id(panel) in excluded_ids or geometry is None:
            continue
        grid, y, _ = geometry
        if y >= from_y:
            grid["y"] = y + delta


def _restore_minimum_first_window_heights(
    panels: list[object], *, current_uid: str
) -> None:
    minimums = _MINIMUM_FIRST_WINDOW_HEIGHTS.get(current_uid, {})
    by_id = {panel.get("id"): panel for panel in _root_panels(panels)}
    for panel_id, minimum_height in minimums.items():
        panel = by_id.get(panel_id)
        geometry = _panel_geometry(panel)
        if panel is None or geometry is None:
            raise SystemExit(
                f"{current_uid}: missing protected first-window panel id={panel_id}"
            )
        grid, y, height = geometry
        if height == minimum_height:
            continue
        delta = minimum_height - height
        old_bottom = y + height
        grid["h"] = minimum_height
        _shift_root_panels_down(
            panels,
            excluded_ids=frozenset({id(panel)}),
            from_y=old_bottom,
            delta=delta,
        )


def _compact_shared_band(
    slack: dict[str, Any],
    panels: list[object],
    *,
    nav: dict[str, Any],
    overflow: int,
) -> None:
    geometry = _panel_geometry(slack)
    if geometry is None:  # pragma: no cover - candidates require geometry
        raise SystemExit("slack text rail is missing gridPos")
    _, y, height = geometry
    old_bottom = y + height
    band: list[dict[str, Any]] = []
    for panel in _root_panels(panels):
        panel_geometry = _panel_geometry(panel)
        if panel is nav or panel.get("type") == "row" or panel_geometry is None:
            continue
        _, panel_y, panel_height = panel_geometry
        if panel_y == y and panel_y + panel_height == old_bottom:
            if panel_height - overflow < 3:
                raise SystemExit(
                    "navigation height expansion cannot compact a shared "
                    "first-window band below h=3"
                )
            band.append(panel)
    if not band:
        raise SystemExit("slack text rail has no compactable first-window band")
    for panel in band:
        panel_grid = _panel_grid(panel)
        if panel_grid is None:  # pragma: no cover - band requires geometry
            raise SystemExit("compactable first-window panel is missing gridPos")
        panel_grid["h"] = int(panel_grid["h"]) - overflow
    excluded = {id(nav)}
    excluded.update(id(panel) for panel in band)
    _shift_root_panels_up(
        panels,
        excluded_ids=frozenset(excluded),
        from_y=old_bottom,
        delta=overflow,
    )


def _fallback_compaction_anchor(
    panel: dict[str, Any],
    *,
    minimums: dict[int, int],
    overflow: int,
) -> tuple[int, int] | None:
    panel_id = panel.get("id")
    minimum_height = minimums.get(panel_id) if isinstance(panel_id, int) else None
    geometry = _panel_geometry(panel)
    if minimum_height is None or geometry is None:
        return None
    _, y, height = geometry
    if y >= VIEWPORT_ROWS or height - overflow < minimum_height:
        return None
    return y, y + height


def _fallback_sibling_joins_band(
    sibling: dict[str, Any],
    *,
    band_y: int,
    old_bottom: int,
    overflow: int,
    minimums: dict[int, int],
) -> bool:
    if sibling.get("type") == "row":
        return False
    sibling_geometry = _panel_geometry(sibling)
    if sibling_geometry is None:
        return False
    _, sibling_y, sibling_height = sibling_geometry
    if sibling_y != band_y or sibling_y + sibling_height != old_bottom:
        return False
    sibling_id = sibling.get("id")
    sibling_min = minimums.get(sibling_id) if isinstance(sibling_id, int) else None
    compacted = sibling_height - overflow
    if sibling_min is not None:
        return compacted >= sibling_min
    return compacted >= 3


def _fallback_compaction_band(
    panels: list[object],
    *,
    y: int,
    old_bottom: int,
    overflow: int,
    minimums: dict[int, int],
) -> list[dict[str, Any]]:
    return [
        sibling
        for sibling in _root_panels(panels)
        if _fallback_sibling_joins_band(
            sibling,
            band_y=y,
            old_bottom=old_bottom,
            overflow=overflow,
            minimums=minimums,
        )
    ]


def _apply_fallback_compaction(
    panels: list[object],
    band: list[dict[str, Any]],
    *,
    old_bottom: int,
    overflow: int,
) -> None:
    for sibling in band:
        sibling_grid = _panel_grid(sibling)
        if sibling_grid is None:
            raise SystemExit("fallback compaction panel is missing gridPos")
        sibling_grid["h"] = int(sibling_grid["h"]) - overflow
    _shift_root_panels_up(
        panels,
        excluded_ids=frozenset({id(sibling) for sibling in band}),
        from_y=old_bottom,
        delta=overflow,
    )


def _compact_fallback_panel(
    panels: list[object], *, current_uid: str, overflow: int
) -> bool:
    minimums = _FALLBACK_COMPACTION_HEIGHTS.get(current_uid, {})
    for panel in _root_panels(panels):
        anchor = _fallback_compaction_anchor(
            panel, minimums=minimums, overflow=overflow
        )
        if anchor is None:
            continue
        y, old_bottom = anchor
        band = _fallback_compaction_band(
            panels,
            y=y,
            old_bottom=old_bottom,
            overflow=overflow,
            minimums=minimums,
        )
        if not band:
            continue
        _apply_fallback_compaction(
            panels, band, old_bottom=old_bottom, overflow=overflow
        )
        return True
    return False


def _organize_control_plane_status_columns(panel: dict[str, Any]) -> None:
    panel_id = panel.get("id")
    for transform in panel.get("transformations", []):
        if transform.get("id") != "organize":
            continue
        options = transform.setdefault("options", {})
        # Keep one result column; checkpoint Result retains MISMATCH/MISSING/N/A.
        duplicate = "status" if panel_id in {9405, 9407} else "ui_status"
        options.setdefault("excludeByName", {})[duplicate] = True
        if panel_id in {9405, 9407}:
            options.setdefault("renameByName", {})["drilldown_label"] = "Action"
            options.setdefault("indexByName", {})["drilldown_label"] = 3


def _layout_control_plane_detail_panels(panels: list[object]) -> None:
    """Fill the operator-reviewed gaps using row-relative, repeatable geometry."""
    for panel in _walk_panels(panels):
        if panel.get("id") in {9405, 9406, 9407, 9408, 9409}:
            _organize_control_plane_status_columns(panel)
    layouts = {
        902: {134: (0, 11, 12), 5: (12, 11, 12), 135: (0, 17, 24)},
        903: {4: (0, 0, 12), 136: (12, 0, 12)},
        905: {
            9408: (0, 38, 24),
            9406: (0, 42, 24),
            9409: (0, 46, 24),
            139: (0, 50, 24),
        },
        9412: {9402: (0, 0, 24)},
    }
    for row in _root_panels(panels):
        layout = layouts.get(cast(int, row.get("id")))
        if layout is None:
            continue
        base_y = row["gridPos"]["y"] + 1
        children = row.get("panels", [])
        for child in children:
            if (position := layout.get(child.get("id"))) is not None:
                x, offset, width = position
                child["gridPos"].update(x=x, y=base_y + offset, w=width)
        children.sort(key=lambda child: (child["gridPos"]["y"], child["gridPos"]["x"]))


def _normalize_overview_domain_snapshots(panels: list[object]) -> None:
    """Keep CURRENT detail verdicts aligned with the evidence-qualified summary."""
    domains = {
        9003: "runtime",
        9004: "dq",
        9005: "gold",
        9006: "control_plane",
        9013: "workflow",
    }
    for panel in _walk_panels(panels):
        domain = domains.get(cast(int, panel.get("id")))
        if domain is None:
            continue
        panel["targets"] = [
            {
                "expr": (
                    "max by (pipeline) (bioetl_l0_input_status_selected{"
                    f'input="{domain}",pipeline=~"$pipeline",run_type=~"$run_type"'
                    '}) or label_replace(vector(3), "pipeline", "$pipeline", "", "")'
                ),
                "refId": "A",
                "format": "table",
                "instant": True,
            }
        ]
        panel["description"] = (
            "CURRENT snapshot · Same evidence-qualified domain verdict as Review Domain Status "
            "for the selected Pipeline and Run Type. Values are 0=OK, 1=WARN, 2=CRIT, "
            "and null/3=UNKNOWN. Missing coverage cannot be replaced by an unqualified "
            "L1 OK. Run ID does not filter CURRENT. Historical lifecycle tracks remain "
            "separate; this is not selected-run trust."
        )
    for panel in _walk_panels(panels):
        if panel.get("id") == 9031:
            panel["description"] = str(panel.get("description", "")).replace(
                "four-row Review Domain Status", "six-domain Review Domain Status"
            )


def _layout_overview_detail_panels(panels: list[object]) -> None:
    """Keep small status tables compact while retaining all rows in scroll views."""
    layouts = {
        9600: {9601: (0, 0, 24, 4)},
        9030: {
            9031: (0, 0, 12, 7),
            9018: (12, 0, 12, 7),
            9019: (0, 7, 24, 6),
            9020: (0, 13, 24, 6),
        },
        9009: {
            9010: (0, 0, 12, 4),
            9011: (12, 0, 12, 4),
            9015: (0, 4, 24, 3),
        },
        9012: {
            9006: (0, 0, 12, 4),
            9003: (12, 0, 12, 4),
            9004: (0, 4, 12, 4),
            9007: (12, 4, 12, 4),
            9005: (0, 8, 12, 4),
            9013: (0, 12, 24, 4),
            9021: (0, 16, 24, 3),
        },
        30215: {20215: (0, 0, 24, 6)},
    }
    for row in _root_panels(panels):
        if (layout := layouts.get(cast(int, row.get("id")))) is None:
            continue
        base_y = row["gridPos"]["y"] + 1
        children = row.get("panels", [])
        for child in children:
            if (position := layout.get(child.get("id"))) is not None:
                x, offset, width, height = position
                child["gridPos"].update(x=x, y=base_y + offset, w=width, h=height)
        children.sort(key=lambda child: (child["gridPos"]["y"], child["gridPos"]["x"]))


def _clear_run_column_width(child: dict[str, Any]) -> None:
    for override in child["fieldConfig"]["overrides"]:
        if override.get("matcher", {}).get("options") in {"Run", "run_id"}:
            override["properties"] = [
                prop for prop in override["properties"] if prop["id"] != CUSTOM_WIDTH
            ]


def _layout_dq_detail_panels(panels: list[object]) -> None:
    """Keep paired DQ evidence panels aligned during Grafana grid compaction."""
    layouts = {
        220: {
            152: (0, 0, 24, 3),
            121: (0, 3, 12, 6),
            122: (12, 3, 12, 6),
            118: (0, 9, 12, 6),
            156: (12, 9, 12, 6),
        },
        221: {
            12: (0, 9, 12, 4),
            151: (12, 9, 12, 4),
            10: (0, 13, 12, 6),
            11: (12, 13, 12, 6),
            155: (0, 19, 12, 6),
            153: (12, 19, 12, 6),
            116: (0, 25, 24, 4),
            150: (0, 29, 24, 4),
        },
    }
    for row in _root_panels(panels):
        layout = layouts.get(cast(int, row.get("id")))
        if layout is None:
            continue
        base_y = row["gridPos"]["y"] + 1
        children = row.get("panels", [])
        for child in children:
            if position := layout.get(child.get("id")):
                x, offset, width, height = position
                child["gridPos"].update(x=x, y=base_y + offset, w=width, h=height)
        children.sort(key=lambda child: (child["gridPos"]["y"], child["gridPos"]["x"]))


def _layout_incident_detail_panels(panels: list[object]) -> None:
    """Keep incident detail tables compact and the run column flexible."""
    for row in _root_panels(panels):
        for child in row.get("panels", []):
            if child.get("id") in {22005, 22010}:
                child["gridPos"]["h"] = 6
            if child.get("id") == 2101:
                _clear_run_column_width(child)


def _clarify_manifest_counter_evidence(panels: list[object]) -> None:
    """Distinguish observed counter snapshots from sampled counter increments."""
    for row in _root_panels(panels):
        if row.get("id") != 901:
            continue
        base = row["gridPos"]["y"] + 1
        positions = {
            908: (0, 4),
            2: (4, 3),
            1: (4, 3),
            132: (4, 3),
            133: (4, 3),
            131: (7, 7),
            7: (14, 7),
            9414: (21, 6),
        }
        for child in row.get("panels", []):
            ident = child.get("id")
            if ident in positions:
                offset, height = positions[ident]
                child["gridPos"].update(y=base + offset, h=height)
            if ident == 908:
                child["title"] = "Review Observed Terminal Counters"
                child["description"] = (
                    "TIME RANGE · Selected range: last observed terminal counter by status, "
                    "summed across matching series. Pipeline applies; Run ID and Run Type do "
                    "not. This is a counter snapshot, not an exact-run verdict or a count of "
                    "events within the range. A first sample of 1 followed by 1 has observed "
                    "value 1 but measured increase 0. No matching series is a valid empty "
                    "state (UNKNOWN), not a zero. TELEMETRY MISSING is not a zero."
                )
                child["targets"][0].update(
                    expr='sum by (terminal_status) (last_over_time(bioetl_control_plane_terminal_events_total{pipeline=~"$pipeline"}[$__range]))',
                    format="table",
                    instant=True,
                )
                child["transformations"] = [
                    {
                        "id": "organize",
                        "options": {
                            "excludeByName": {"Time": True, "__name__": True},
                            "renameByName": {
                                "terminal_status": "Terminal status",
                                "Value": "Observed counter",
                            },
                        },
                    }
                ]
                child["fieldConfig"]["overrides"] = []
                child["fieldConfig"]["defaults"]["decimals"] = 0
            if ident == 131:
                child["title"] = "Track Observed Manifest Write Increments"
                child["description"] = (
                    "TIME RANGE · Sampled counter increase per interval, by run type and status. "
                    "Pipeline and Run Type apply; Run ID does not. Zero means no increase "
                    "between available samples, not no manifest writes. An event already "
                    "included in the first sample cannot be counted by increase(). Inspect "
                    "persisted run evidence for exact-run outcomes. Empty chart is UNKNOWN "
                    "telemetry, not a healthy zero. TELEMETRY MISSING is not a zero."
                )
                defaults = child["fieldConfig"]["defaults"]
                defaults.update(min=0, decimals=0)
                defaults.setdefault("custom", {}).update(
                    axisSoftMax=1, showPoints="always"
                )
                child["options"]["legend"]["calcs"] = ["lastNotNull", "max"]
        row["panels"].sort(
            key=lambda child: (child["gridPos"]["y"], child["gridPos"]["x"])
        )


def _normalize_collapsed_row_children(panels: list[object]) -> None:
    """Repair the one-row child drift left by legacy recursive nav shifts."""
    for row in _root_panels(panels):
        if row.get("type") != "row":
            continue
        children = row.get("panels")
        row_geometry = _panel_geometry(row)
        if not isinstance(children, list) or row_geometry is None:
            continue
        descendants = _walk_panels(children)
        child_geometries = [
            geometry
            for child in descendants
            if (geometry := _panel_geometry(child)) is not None
        ]
        if not child_geometries:
            continue
        _, row_y, _ = row_geometry
        offset = min(y for _, y, _ in child_geometries) - (row_y + 1)
        if offset == 0:
            continue
        for child_grid, child_y, _ in child_geometries:
            child_grid["y"] = child_y - offset


def _shift_panel_tree(panel: dict[str, Any], *, delta: int) -> None:
    for descendant in _walk_panels([panel]):
        grid = _panel_grid(descendant)
        if grid is not None and isinstance(grid.get("y"), int):
            grid["y"] = int(grid["y"]) + delta


_INCIDENT_TAIL_ROW_ORDER = (
    8809,
    32010,
    32005,
    2020,
    2099,
    2100,
    9450,
    9700,
    8808,
    8813,
    8811,
    8815,
)
_INCIDENT_SAVED_RUN_ACTION_IDS = (9460, 9452)
_INCIDENT_SUMMARY_ROW_ID = 2100
_INCIDENT_SUMMARY_ACTION_IDS = (9452,)


def _group_incident_saved_run_actions(panels: list[dict[str, Any]]) -> None:
    """Keep the stage action in the saved-run row and the identity action in the run summary row.

    Every additional row keeps one data panel next to one canonical handoff, so
    the count density floor of REQ-DASH-001 stays satisfied without an
    exemption: the saved-run row hosts the domains table and the stages
    handoff, the run-summary row hosts the summary table and the identity
    handoff.
    """
    row = next((panel for panel in panels if panel.get("id") == 9450), None)
    if row is None:
        return
    summary_row = next(
        (panel for panel in panels if panel.get("id") == _INCIDENT_SUMMARY_ROW_ID), None
    )
    children = row.get("panels", [])
    summary_children = summary_row.get("panels", []) if summary_row else []
    actions = {
        panel["id"]: panel
        for panel in [*children, *summary_children, *panels]
        if panel.get("id") in _INCIDENT_SAVED_RUN_ACTION_IDS
    }
    evidence = [child for child in children if child.get("id") not in actions]
    summary = [child for child in summary_children if child.get("id") not in actions]
    y = max(
        (child["gridPos"]["y"] + child["gridPos"]["h"] for child in evidence),
        default=row["gridPos"]["y"] + 1,
    )
    for x, panel_id in enumerate(_INCIDENT_SAVED_RUN_ACTION_IDS):
        if action := actions.get(panel_id):
            if summary_row is not None and panel_id in _INCIDENT_SUMMARY_ACTION_IDS:
                summary_y = max(
                    (
                        child["gridPos"]["y"] + child["gridPos"]["h"]
                        for child in summary
                    ),
                    default=summary_row["gridPos"]["y"] + 1,
                )
                action["gridPos"].update(x=0, y=summary_y, w=12, h=3)
                summary.append(action)
                continue
            action["gridPos"].update(x=x * 12, y=y, w=12, h=3)
            evidence.append(action)
    row["panels"] = evidence
    if summary_row is not None:
        summary_row["panels"] = summary
    panels[:] = [panel for panel in panels if panel.get("id") not in actions]


def _incident_tail_cursor(panels: list[dict[str, Any]], tail_ids: set[int]) -> int:
    """Find the end of fixed content, excluding all generated tail bands."""
    cursor = 0
    for panel in panels:
        if not isinstance(panel, dict) or id(panel) in tail_ids:
            continue
        for descendant in _walk_panels([panel]):
            geometry = _panel_geometry(descendant)
            if geometry is not None:
                _, y, height = geometry
                cursor = max(cursor, y + height)
    return cursor


def _pack_incident_tail_rows(payload: dict[str, Any]) -> None:
    """Pin generated tail rows so repeated renders do not drift downward."""
    if payload.get("uid") != "bioetl-incident-v1":
        return
    panels = payload.get("panels") or []
    _group_incident_saved_run_actions(panels)
    tail = [
        panel
        for panel in panels
        if isinstance(panel, dict)
        and panel.get("type") == "row"
        and panel.get("id") in _INCIDENT_TAIL_ROW_ORDER
    ]
    tail_ids = {id(panel) for panel in tail}
    tail.sort(key=lambda panel: _INCIDENT_TAIL_ROW_ORDER.index(panel.get("id")))
    cursor = _incident_tail_cursor(panels, tail_ids)
    for row in tail:
        grid = row.get("gridPos")
        if not isinstance(grid, dict) or not isinstance(grid.get("y"), int):
            continue
        _shift_panel_tree(row, delta=cursor - int(grid["y"]))
        if row.get("id") == 2099:
            _pack_fleet_children(row)
        cursor += int(grid.get("h") or 1)


def _pack_control_plane_rows(root: list[dict[str, Any]]) -> None:
    rows = [panel for panel in root if panel.get("type") == "row"]
    rows.sort(key=lambda panel: int((panel.get("gridPos") or {}).get("y") or 0))
    y = _CONTROL_PLANE_FIRST_DETAIL_ROW_Y
    for row in rows:
        grid = row.setdefault("gridPos", {})
        if isinstance(grid, dict):
            grid["y"] = y
        y += 1


def _shift_control_plane_detail_rows(
    root: list[dict[str, Any]], *, first_row_y: int
) -> None:
    row_delta = _CONTROL_PLANE_FIRST_DETAIL_ROW_Y - first_row_y
    if not row_delta:
        return
    protected = set(_CONTROL_PLANE_FIRST_WINDOW_GEOMETRY)
    for panel in root:
        geometry = _panel_geometry(panel)
        if geometry is None or panel.get("id") in protected:
            continue
        _, y, _ = geometry
        if y >= first_row_y:
            _shift_panel_tree(panel, delta=row_delta)


def _stamp_control_plane_recovery_cta(cta: dict[str, Any]) -> None:
    cta["transparent"] = True
    options = cta.get("options")
    if not isinstance(options, dict):
        options = {}
        cta["options"] = options
    options["mode"] = "html"
    options["bioetlDisplayTitle"] = "Review Recovery Action"
    options["content"] = _RECOVERY_ACTION_HTML
    cta["description"] = (
        "Next-step rail kept at readable h=3 full width on the first screen under "
        "the canonical h=4 navigation. Trust/Retention tables compact to h=4 so "
        "the CTA does not share cells with the KPI strip. Do not replay this run "
        "if its Trust status is "
        "INCOMPLETE or UNKNOWN. First-screen tables: Review Selected-Run Trust "
        "(9418) and Review Retention Compliance (9416). Review Lineage Validation "
        "is the first collapsed row (9419) and contains table 9415. Monitor Current "
        "Readiness (9401) is current Prometheus for the pipeline, not this run."
    )


def _stamp_control_plane_counts(by_id: dict[object, dict[str, Any]]) -> None:
    for panel_id in (891, 893, 907):
        if (count_panel := by_id.get(panel_id)) is None:
            continue
        for target in count_panel.get("targets", []):
            expression = target.get("expr", "")
            if expression and not expression.startswith("clamp_max("):
                target["expr"] = f"clamp_max({expression}, 2)"
        count_note = (
            " Counts map to 0=OK, 1=WARN, >=2=CRIT; absent evidence remains UNKNOWN."
        )
        description = count_panel.get("description", "")
        if count_note not in description:
            count_panel["description"] = description + count_note


_SELECT_RUN_EMPTY = (
    "SELECT RUN — no exact Run ID selected. Choose a run first. "
    "VALID EMPTY if the selected run has no rows for this table."
)
_RUN_EXPLORER_URL = (
    "/d/bioetl-run-explorer-v1/1-run-explorer?"
    "${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
    "&${run_id:queryparam}&${__url_time_range}"
)


def _stamp_recovery_copy(by_id: dict[object, dict[str, Any]]) -> None:
    if 9400 not in by_id:
        return
    options = by_id[9400].setdefault("options", {})
    options["content"] = _RECOVERY_ACTION_HTML
    by_id[9400]["description"] = (
        "SELECTED RUN · Read exact replay readiness first, then the saved Trust "
        "verdict, then retention. Blockers for that readiness are in Review Exact "
        "Replay Checks. Those three answers use the selected Run ID. "
        "They do not use current Prometheus telemetry."
    )


def _stamp_current_readiness(by_id: dict[object, dict[str, Any]]) -> None:
    if 9401 not in by_id:
        return
    readiness = by_id[9401]
    readiness["title"] = "Monitor Readiness"
    field_config = readiness.setdefault("fieldConfig", {})
    defaults = field_config.setdefault("defaults", {})
    defaults["displayName"] = "Monitor Readiness"
    readiness["description"] = (
        "CURRENT · Latest fresh pipeline/run_type telemetry. Run ID does not filter "
        "this panel. Palette: 0=OK, 1=WARN, 2=CRIT, 3=INCOMPLETE, "
        "null=UNKNOWN. UNKNOWN means evidence incomplete. This CURRENT "
        "verdict is not exact-run processing_status or trust_status. OK here does "
        "not authorize replay: selected-run trust_status INCOMPLETE or UNKNOWN "
        "still blocks replay."
    )


def _update_value_mapping(override: dict[str, Any], extra: dict[str, Any]) -> None:
    for prop in override.get("properties", []):
        if prop.get("id") == "mappings":
            prop["value"][0]["options"].update(extra)


def _stamp_retention_copy(by_id: dict[object, dict[str, Any]]) -> None:
    if 9416 not in by_id:
        return
    retention = by_id[9416]
    note = (
        " Archive N/A means a referenced policy does not require archiving; "
        "it is not proof of an archive. Archive verified means local copies "
        "and restore evidence passed current hash and identity checks."
    )
    if note not in retention.get("description", ""):
        retention["description"] = retention.get("description", "") + note
    for override in retention.get("fieldConfig", {}).get("overrides", []):
        _stamp_retention_field_copy(override)


def _stamp_retention_field_copy(override: dict[str, Any]) -> None:
    field = override.get("matcher", {}).get("options")
    if field == "check":
        _update_value_mapping(
            override,
            {"scope_resolution": {"text": "Scope"}},
        )
        return
    if field != "reason":
        return
    _update_value_mapping(
        override,
        {
            "archive_not_applicable": {"text": "N/A: policy"},
            "archive_restore_verified": {"text": "Archive verified"},
            "archive_identity_mismatch": {"text": "Identity mismatch"},
            "archive_checksum_mismatch": {"text": "Checksum mismatch"},
            "archive_inventory_mismatch": {"text": "Files mismatch"},
            "archive_source_mismatch": {"text": "Source changed"},
            "archive_evidence_invalid": {"text": "Archive invalid"},
            "archive_index_invalid": {"text": "Index invalid"},
            "snapshot_lifecycle_evidence_present": {"text": "Snapshots present"},
            "selected_run_id_not_found": {"text": "Run not found"},
            "deadline_exceeded": {"text": "Deadline exceeded"},
            "capacity_exhausted": {"text": "At capacity"},
        },
    )


def _stamp_retention_override(
    override: dict[str, Any],
    widths: dict[str, int],
    wrap_fields: set[str],
) -> None:
    if not isinstance(override, dict):
        return
    matcher = override.get("matcher")
    field: Any = matcher.get("options") if isinstance(matcher, dict) else None
    if field in widths:
        properties = override.setdefault("properties", [])
        properties[:] = [p for p in properties if p.get("id") != CUSTOM_WIDTH]
        properties.append({"id": CUSTOM_WIDTH, "value": widths[field]})
    if field in {"reason", "Reason", "check", "Check", "status", "Status"}:
        _set_override_value(override, "links", [])
    if field in {"check", "Check", "status", "Status"}:
        _set_override_value(override, "custom.inspect", False)
    if field in {"reason", "Reason"}:
        _set_override_value(override, "custom.inspect", True)
    if field in {"reason", "Reason"}:
        override["properties"] = [
            p for p in override.get("properties", []) if p.get("id") != CUSTOM_WIDTH
        ]
        _set_override_value(
            override,
            "custom.cellOptions",
            {"type": "auto", "wrapText": False},
        )
    if field in wrap_fields:
        _set_override_value(
            override,
            "custom.cellOptions",
            {"type": "auto", "wrapText": True},
        )


def _without_self_table_links(links: object) -> list[object]:
    if not isinstance(links, list):
        return []
    return [
        link
        for link in links
        if isinstance(link, dict) and "viewPanel=9416" not in str(link.get("url", ""))
    ]


def _stamp_retention_readability(by_id: dict[object, dict[str, Any]]) -> None:
    """Reserve compact status space and let the retention reason use the remainder."""
    panel = by_id.get(9416)
    if not isinstance(panel, dict):
        return
    panel["links"] = _without_self_table_links(panel.get("links"))
    field_config = panel.setdefault("fieldConfig", {})
    defaults = field_config.setdefault("defaults", {})
    defaults["links"] = _without_self_table_links(defaults.get("links"))
    custom = defaults.setdefault("custom", {})
    if isinstance(custom, dict):
        custom["inspect"] = True
        cell = custom.get("cellOptions")
        if not isinstance(cell, dict):
            cell = {"type": "auto", "wrapText": False}
            custom["cellOptions"] = cell
        cell["wrapText"] = False
    widths = {"check": 170, "Check": 170, "status": 110, "Status": 110}
    wrap_fields = {"check", "Check"}
    overrides = field_config.get("overrides")
    if not isinstance(overrides, list):
        return
    for override in overrides:
        _stamp_retention_override(override, widths, wrap_fields)


def _stamp_aggregate_trust(by_id: dict[object, dict[str, Any]]) -> None:
    if 9418 not in by_id:
        return
    panel = by_id[9418]
    for link in panel.get("links", []):
        if "viewPanel=9414" in str(link.get("url", "")):
            link["title"] = "Inspect manifest checks"
    for target in panel.get("targets", []):
        url = target.get("url")
        if isinstance(url, str):
            target["url"] = url.replace("/manifest-validation?", "/trust-summary?")
            if (
                "/trust-summary?" in target["url"]
                and "error_as_row=" not in target["url"]
            ):
                target["url"] += "&error_as_row=1"
    panel["links"] = [
        link
        for link in panel.get("links", [])
        if isinstance(link, dict) and "viewPanel=" not in str(link.get("url", ""))
    ]
    panel["description"] = (
        "SELECTED RUN · processing_status is the saved ETL outcome. "
        "trust_status is the historical Trust assessment and does not "
        "authorize replay. Reason count is the number of saved remarks: 0 is no, "
        "and missing data stays —. Assessed at is when that assessment was recorded, "
        "not manifest creation time, and is unavailable when the query fails. "
        "View trust reasons opens the full remark list for this Run ID only when "
        "the count is positive. CURRENT telemetry does not change these values. "
        "SELECT RUN means no run is selected. QUERY ERROR means the request failed."
    )
    for transform in panel.get("transformations", []):
        if transform.get("id") == "filterFieldsByName":
            names = (
                transform.setdefault("options", {})
                .setdefault("include", {})
                .setdefault("names", [])
            )
            if "trust_reasons_action" not in names:
                names.append("trust_reasons_action")
        if transform.get("id") == "organize":
            options = transform.setdefault("options", {})
            rename = options.setdefault("renameByName", {})
            index = options.setdefault("indexByName", {})
            rename.update(
                {
                    "processing_status": "Processing result",
                    "trust_status": "Saved trust verdict",
                    "reasons_count": "Reason count",
                    "evidence_observed_at": "Assessed at",
                    "trust_reasons_action": "Action",
                }
            )
            index["trust_reasons_action"] = 4
    options = panel.setdefault("options", {})
    footer = options.setdefault("footer", {})
    footer["enablePagination"] = True
    field_config = panel.setdefault("fieldConfig", {})
    field_config.setdefault("defaults", {})["noValue"] = (
        _SELECT_RUN_OR_SOURCE_UNAVAILABLE
    )
    display_names = {
        "processing_status": "Processing result",
        "trust_status": "Saved trust verdict",
        "evidence_observed_at": "Assessed at",
        "reasons_count": "Reason count",
    }
    for override in field_config.setdefault("overrides", []):
        _stamp_trust_override(override)
        matcher = override.get("matcher", {})
        field: Any = matcher.get("options") if isinstance(matcher, dict) else None
        if field in display_names:
            _set_override_value(override, "displayName", display_names[field])
        if field == "reasons_count":
            _set_override_value(override, "custom.hidden", False)
            _set_override_value(override, "links", [])
            _set_override_value(override, "noValue", "—")


def _set_override_value(override: dict[str, Any], prop_id: str, value: object) -> None:
    for prop in override.get("properties", []):
        if prop.get("id") == prop_id:
            prop["value"] = value
            return


def _stamp_trust_override(override: dict[str, Any]) -> None:
    matcher = override.get("matcher", {})
    field: Any = matcher.get("options") if isinstance(matcher, dict) else None
    field = {
        "Processing": "Processing result",
        "Result": "Processing result",
        "Trust": "Saved trust verdict",
        "Observed at": "Assessed at",
        "Observed": "Assessed at",
        "Reasons": "Reason count",
    }.get(field, field)
    if isinstance(matcher, dict):
        matcher["options"] = field
    if field in {"processing_status", "Processing result"}:
        _set_override_value(override, "displayName", "Processing result")
    width = {
        "Processing result": 110,
        "Saved trust verdict": 110,
        "Reason count": 70,
    }.get(field)
    if width is not None:
        _set_override_value(override, CUSTOM_WIDTH, width)
    if field == "Assessed at":
        override["properties"] = [
            p for p in override.get("properties", []) if p.get("id") != CUSTOM_WIDTH
        ]
    if field == "Reason count":
        _set_override_value(override, "links", [])
        _set_override_value(override, "noValue", "—")
        _set_override_value(
            override,
            "mappings",
            [{"type": "value", "options": {"0": {"text": "no"}}}],
        )
    if field == "Action":
        _set_override_value(override, "noValue", "No trust issues")
        _set_override_value(
            override,
            "links",
            [
                {
                    "title": "Open Selected-Run Trust",
                    "url": (
                        "/d/bioetl-control-plane-v1/2-replay-readiness?${workflow:queryparam}"
                        "&${pipeline:queryparam}&${run_type:queryparam}"
                        "&${run_id:queryparam}&viewPanel=9418&${__url_time_range}"
                    ),
                    "includeVars": False,
                    "targetBlank": False,
                }
            ],
        )
    if field == "reasons_text":
        _set_override_value(override, "noValue", "—")
        _set_override_value(
            override,
            "custom.cellOptions",
            {"type": "auto", "wrapText": True},
        )


def _layout_uid_detail_panels(panels: list[object], *, current_uid: str) -> None:
    if current_uid == "bioetl-runtime":
        return
    if current_uid == "bioetl-control-plane-v1":
        _layout_control_plane_detail_panels(panels)
        _clarify_manifest_counter_evidence(panels)
        stamp_latest_complete_run_panel(panels)
        return
    if current_uid == "bioetl-overview-v2":
        _layout_overview_detail_panels(panels)
        _normalize_overview_domain_snapshots(panels)
        return
    if current_uid == "bioetl-dq-v2":
        _layout_dq_detail_panels(panels)
        return
    if current_uid == "bioetl-incident-v1":
        _layout_incident_detail_panels(panels)


def _ensure_exact_replay_readiness_panel(panels: list[object]) -> None:
    """Insert the Trust answer panel. CURRENT monitors stay below the fold."""
    from scripts.ops.observability.grafana._selected_run_panels import STATUS_URL

    if any(isinstance(panel, dict) and panel.get("id") == 9422 for panel in panels):
        return
    panels.append(
        {
            "id": 9422,
            "type": "table",
            "title": "Review Exact Replay Readiness",
            "gridPos": {"h": 3, "w": 6, "x": 18, "y": 3},
            "datasource": "BioETL Ops HTTP",
            "description": (
                "SELECTED RUN · Exact replay readiness of the selected Run ID from saved "
                "inputs. READY means required checks passed, not that a replay already ran "
                "and not permission to write current tables. BLOCKED is a proven gap. "
                "INSUFFICIENT means a required check could not be completed. UNSUPPORTED "
                "means this family cannot exact-replay. SELECT RUN and QUERY ERROR are "
                "request states. N/A is not zero. CURRENT Prometheus does not change this "
                "verdict."
            ),
            "options": {
                "showHeader": True,
                "cellHeight": "sm",
                "footer": {"show": False},
            },
            "fieldConfig": {
                "defaults": {
                    "noValue": "—",
                    "unit": "none",
                    "custom": {"align": "left", "inspect": True},
                },
                "overrides": [],
            },
            "targets": [
                {
                    "refId": "A",
                    "type": "json",
                    "source": "url",
                    "parser": "backend",
                    "format": "table",
                    "root_selector": "replay_readiness",
                    "url": STATUS_URL,
                    "url_options": {"method": "GET", "data": ""},
                }
            ],
            "transformations": [
                {
                    "id": "filterFieldsByName",
                    "options": {
                        "include": {"names": ["verdict", "blockers", "unknown_checks"]}
                    },
                },
                {
                    "id": "organize",
                    "options": {
                        "indexByName": {
                            "verdict": 0,
                            "blockers": 1,
                            "unknown_checks": 2,
                        },
                        "renameByName": {
                            "verdict": "Readiness",
                            "blockers": "Blockers",
                            "unknown_checks": "Unchecked",
                        },
                    },
                },
            ],
            "links": [],
        }
    )


def _set_panel_no_value(panel: dict[str, Any], text: str) -> None:
    """Stamp the panel empty-state `noValue` text under fieldConfig.defaults."""
    field_config = panel.setdefault("fieldConfig", {})
    if not isinstance(field_config, dict):
        return
    defaults = field_config.setdefault("defaults", {})
    if isinstance(defaults, dict):
        defaults["noValue"] = text


def _stamp_exact_replay_panel(panels: list[object]) -> None:
    """Keep the readiness answer compact and free of a self-link."""
    for panel in _walk_panels(panels):
        if not isinstance(panel, dict) or panel.get("id") != 9422:
            continue
        panel["links"] = []
        panel["description"] = (
            "SELECTED RUN · Exact replay readiness of the selected Run ID from saved "
            "inputs. READY means required checks passed, not that a replay already ran "
            "and not permission to write current tables. BLOCKED is a proven gap. "
            "INSUFFICIENT means a required check could not be completed. UNSUPPORTED "
            "means this family cannot exact-replay. SELECT RUN and QUERY ERROR are "
            "request states. N/A is not zero. CURRENT Prometheus does not change this "
            "verdict."
        )
        _set_panel_no_value(panel, "UNKNOWN")
        transforms = panel.setdefault("transformations", [])
        if isinstance(transforms, list) and not any(
            isinstance(item, dict) and item.get("id") == "limit" for item in transforms
        ):
            transforms.append({"id": "limit", "options": {"limitField": 1}})


def _stamp_trust_operator_surfaces(panels: list[object]) -> None:
    """Align Trust copy with panels that still assess the selected Run ID."""
    by_id = {
        panel.get("id"): panel
        for panel in _walk_panels(panels)
        if isinstance(panel, dict)
    }
    row_copy = {
        902: (
            "Inspect Checkpoint and Replay Checks",
            "Expand to review checkpoint validation and exact-replay checks for the selected Run ID.",
        ),
        901: (
            "Inspect Manifest Validation",
            "Expand to review manifest validation for the selected Run ID.",
        ),
        9420: (
            "Inspect Complete Run Discovery",
            "Expand to search persisted runs and choose a Run ID. This row does not score the run already selected.",
        ),
        9450: (
            "Inspect Saved Run Evidence",
            "Expand for saved stage rows, then domain trust reasons, for the selected Run ID.",
        ),
        9419: (
            "Review Lineage Validation",
            "Expand to review lineage closure for the selected Run ID.",
        ),
        9412: (
            "Inspect Run Details",
            "Expand for the identity card, record counts, and failure categories of this Run ID.",
        ),
    }
    for panel_id, (title, description) in row_copy.items():
        row = by_id.get(panel_id)
        if isinstance(row, dict):
            row["title"] = title
            row["description"] = description
    empty_copy = {
        9406: (
            "SELECT RUN — no exact Run ID selected. Choose a run first. "
            "VALID EMPTY if this run has no checkpoint comparison."
        ),
        9408: (
            "SELECT RUN — no exact Run ID selected. Choose a run first. "
            "VALID EMPTY if this run has no replay anchors."
        ),
        9411: _SELECT_RUN_EMPTY,
        139: _SELECT_RUN_EMPTY,
        9403: (
            "SELECT RUN — no exact Run ID selected. "
            "Choose this run in Run Explorer. "
            "QUERY ERROR means the status request failed."
        ),
        9409: (
            "SELECT RUN — no exact Run ID selected. Choose a run first. "
            "VALID EMPTY if this run has no extra forensic anchors."
        ),
    }
    for panel_id, text in empty_copy.items():
        panel = by_id.get(panel_id)
        if isinstance(panel, dict):
            _set_panel_no_value(panel, text)
    processed = by_id.get(9403)
    if isinstance(processed, dict):
        processed["description"] = (
            "SELECTED RUN · Bronze, Silver, and Gold counts for this Run ID. "
            "Counts are not a quality verdict. Open Run Explorer for this same Run ID."
        )
        processed["links"] = [
            {
                "title": "Open Run Explorer",
                "url": _RUN_EXPLORER_URL,
                "targetBlank": False,
            }
        ]
    for panel_id in (9405, 9406, 9407, 9408, 9409, 9413, 9414, 9415, 9416, 9417):
        panel = by_id.get(panel_id)
        if not isinstance(panel, dict):
            continue
        description = str(panel.get("description") or "")
        description = description.replace(
            "SELECTED RUN · TIME RANGE · ", "SELECTED RUN · "
        )
        description = description.replace(
            "TIME RANGE · SELECTED RUN ", "SELECTED RUN · "
        )
        description = description.replace("TIME RANGE · ", "")
        description = description.replace(" SELECT RUN / VALID EMPTY is not OK.", "")
        description = description.replace(
            "Compares current runtime anchors",
            "Compares this run's runtime anchors",
        )
        panel["description"] = description
    retention = by_id.get(9416)
    if isinstance(retention, dict):
        retention["description"] = (
            "SELECTED RUN · Five retention rows for this Run ID: policy, evidence floor, "
            "required evidence, snapshot evidence, and archive. UNKNOWN is not a healthy zero. "
            "No rows can be a valid empty result. A failed request is not OK. "
            "Archive N/A means a referenced policy does not require archiving; "
            "it is not proof of an archive. Archive verified means local copies "
            "and restore evidence passed current hash and identity checks."
        )
    lineage = by_id.get(9415)
    if isinstance(lineage, dict):
        lineage["description"] = (
            "SELECTED RUN · Lineage closure, identity consistency, cycle freedom, "
            "and persistence profile for this Run ID. UNKNOWN is not a healthy zero. "
            "No rows can be a valid empty result. A failed request is not OK."
        )
    missing_counts = by_id.get(9411)
    if isinstance(missing_counts, dict):
        missing_counts["description"] = (
            "Record counts are not in this identity row. Open Inspect Run Details "
            "and read Review Processed Records for this Run ID. An empty identity "
            "table is not zero records."
        )
    request_empty = _SELECT_RUN_OR_SOURCE_UNAVAILABLE
    for panel_id in (9413, 9414, 9415, 9417):
        panel = by_id.get(panel_id)
        if isinstance(panel, dict):
            _set_panel_no_value(panel, request_empty)
    retention_empty = by_id.get(9416)
    if isinstance(retention_empty, dict):
        _set_panel_no_value(
            retention_empty,
            request_empty + " HTTP 504 is a query error, not an empty result.",
        )
    missing_identity = by_id.get(9410)
    if isinstance(missing_identity, dict):
        missing_identity["description"] = (
            "Shown when Inspect Identity Values has no rows for this Run ID. "
            "SELECT RUN means no run is selected. QUERY ERROR means the request failed. "
            "An empty table is not a failed identity check."
        )
    uncovered = by_id.get(139)
    if isinstance(uncovered, dict):
        uncovered["description"] = (
            "This note is not a verdict for the selected Run ID. "
            "It lists replay signals that stay outside saved-run evidence."
        )
        _set_panel_no_value(uncovered, "—")
    request_empty = _SELECT_RUN_OR_SOURCE_UNAVAILABLE
    for panel_id in (9402, 9405, 9406, 9407, 9408, 9409, 9410, 9411):
        panel = by_id.get(panel_id)
        if isinstance(panel, dict):
            _set_panel_no_value(panel, request_empty)
    summary = by_id.get(9402)
    if isinstance(summary, dict):
        summary["description"] = (
            "SELECTED RUN · Identity card for this Run ID: pipeline, run type, status, "
            "and saved identifiers. This is not the replay-readiness verdict."
        )
    anchors = by_id.get(9408)
    if isinstance(anchors, dict):
        anchors["description"] = (
            "SELECTED RUN · Anchor list behind Review Exact Replay Readiness: "
            "source configuration, DQ policy, input snapshots, replay blockers, "
            "lineage, artifacts, and ledger watermark. The verdict is the readiness stat, "
            "not this table."
        )
    short_copy = {
        9405: (
            "SELECTED RUN · Anchors missing for this Run ID. "
            "A missing anchor is not a pass."
        ),
        9406: (
            "SELECTED RUN · This run's runtime anchors compared with its checkpoint. "
            "MISMATCH is critical. MISSING or PARTIAL is a warning. No row is not a pass."
        ),
        9409: (
            "SELECTED RUN · Extra forensic anchors for this Run ID: hashes, artifacts, "
            "component runs, checkpoint files, and DQ reports."
        ),
        9413: (
            "SELECTED RUN · Checkpoint parse, schema, checksum, and required identity "
            "anchors for this Run ID."
        ),
        9414: (
            "SELECTED RUN · Manifest parse, structure, schema version, and contract "
            "compatibility for this Run ID."
        ),
        9407: (
            "SELECTED RUN · Full identifiers for this Run ID. "
            "Use Inspect to copy a hash or reference. A short cell is not a missing value."
        ),
    }
    for panel_id, description in short_copy.items():
        panel = by_id.get(panel_id)
        if isinstance(panel, dict):
            panel["description"] = description
    trust = by_id.get(9418)
    if isinstance(trust, dict):
        trust["description"] = (
            "SELECTED RUN · Processing result is the saved ETL outcome. "
            "Saved trust verdict is the historical Trust assessment and does not "
            "authorize replay. Reason count is the number of saved remarks: 0 is no, "
            "and missing data stays —. Assessed at is when that assessment was recorded. "
            "View trust reasons opens the remark list for this Run ID only when the count "
            "is positive."
        )


def _layout_control_plane_first_window(panels: list[object]) -> None:
    """Keep Trust density/readability while fitting the canonical h=4 nav."""
    if any(p.get("id") == 9430 for p in panels if isinstance(p, dict)):
        return
    _ensure_exact_replay_readiness_panel(panels)
    _stamp_exact_replay_panel(panels)
    root = _root_panels(panels)
    rows = [panel for panel in root if panel.get("type") == "row"]
    row_geometries = [
        geometry for row in rows if (geometry := _panel_geometry(row)) is not None
    ]
    if not row_geometries:
        raise SystemExit("bioetl-control-plane-v1: missing collapsed detail rows")
    first_row_y = min(y for _, y, _ in row_geometries)
    _shift_control_plane_detail_rows(root, first_row_y=first_row_y)
    _apply_first_window_geometry(
        panels, _CONTROL_PLANE_FIRST_WINDOW_GEOMETRY, uid="bioetl-control-plane-v1"
    )
    by_id: dict[Any, dict[str, Any]] = {panel.get("id"): panel for panel in root}
    _stamp_control_plane_counts(by_id)
    _pack_control_plane_rows(root)
    _stamp_recovery_copy(by_id)
    _stamp_current_readiness(by_id)
    _stamp_retention_copy(by_id)
    _stamp_retention_readability(by_id)
    _stamp_aggregate_trust(by_id)
    _stamp_trust_operator_surfaces(panels)
    if 906 in by_id:
        _stamp_control_plane_recovery_cta(by_id[906])


def _apply_first_window_geometry(
    panels: list[object],
    spec: dict[int, tuple[int, int, int, int]],
    *,
    uid: str,
) -> None:
    root = _root_panels(panels)
    by_id: dict[Any, dict[str, Any]] = {panel.get("id"): panel for panel in root}
    missing = set(spec) - set(by_id)
    if missing:
        raise SystemExit(f"{uid}: missing layout panels {sorted(missing)}")
    for panel_id, (x, y, width, height) in spec.items():
        grid = _panel_grid(by_id[panel_id])
        if grid is None:  # pragma: no cover - required panels have geometry
            raise SystemExit(f"{uid}: panel id={panel_id} missing gridPos")
        grid.update({"x": x, "y": y, "w": width, "h": height})


def _pin_collapsed_rows_from(
    panels: list[object],
    *,
    target_y: int,
    protected_ids: set[int],
    uid: str,
) -> None:
    root = _root_panels(panels)
    rows = [panel for panel in root if panel.get("type") == "row"]
    row_geometries = [
        geometry for row in rows if (geometry := _panel_geometry(row)) is not None
    ]
    if not row_geometries:
        raise SystemExit(f"{uid}: missing collapsed detail rows")
    first_row_y = min(y for _, y, _ in row_geometries)
    row_delta = target_y - first_row_y
    if not row_delta:
        return
    for panel in root:
        geometry = _panel_geometry(panel)
        if geometry is None or panel.get("id") in protected_ids:
            continue
        _, y, _ = geometry
        if y >= first_row_y:
            grid = _panel_grid(panel)
            if grid is None:  # pragma: no cover - geometry requires gridPos
                continue
            grid["y"] = y + row_delta


def _layout_uid_first_window(panels: list[object], *, current_uid: str) -> None:
    if current_uid == "bioetl-runtime" and any(
        panel.get("id") == 9998 for panel in _root_panels(panels)
    ):
        _apply_first_window_geometry(
            panels, _RUNTIME_SELECTED_GEOMETRY, uid=current_uid
        )
        return
    if current_uid == "bioetl-overview-v2":
        _apply_first_window_geometry(
            panels, _OVERVIEW_FIRST_WINDOW_GEOMETRY, uid=current_uid
        )
        return
    if current_uid == "bioetl-control-plane-v1":
        _layout_control_plane_first_window(panels)
        return
    if current_uid == "bioetl-incident-v1":
        _apply_first_window_geometry(
            panels, _INCIDENT_FIRST_WINDOW_GEOMETRY, uid=current_uid
        )
        _pin_collapsed_rows_from(
            panels,
            target_y=17,
            protected_ids=set(_INCIDENT_FIRST_WINDOW_GEOMETRY),
            uid=current_uid,
        )
        return
    if current_uid == "bioetl-dq-v2":
        _apply_first_window_geometry(panels, _DQ_FIRST_WINDOW_GEOMETRY, uid=current_uid)


def _reclaim_first_window_overflow(
    nav: dict[str, Any], panels: list[object], *, current_uid: str | None = None
) -> None:
    """Compact a safe first-window band so nav h=4 still fits the fold."""
    overflow = _first_window_overflow(panels)
    if overflow <= 0:
        return
    candidates = [
        candidate
        for panel in _root_panels(panels)
        if (candidate := _slack_candidate(panel, nav=nav, overflow=overflow))
        is not None
    ]
    if not candidates:
        if current_uid is not None and _compact_fallback_panel(
            panels, current_uid=current_uid, overflow=overflow
        ):
            return
        raise SystemExit(
            "navigation height expansion would overflow the first window and "
            "no protected layout band can reclaim the extra row"
        )
    _, slack = max(candidates, key=lambda item: item[0])
    _compact_shared_band(slack, panels, nav=nav, overflow=overflow)


def _expand_nav_height(
    nav: dict[str, Any], panels: list[object], *, new_height: int
) -> None:
    grid_pos = nav.setdefault("gridPos", {})
    if not isinstance(grid_pos, dict):
        raise SystemExit("navigation panel gridPos must be an object")
    old_height = grid_pos.get("h")
    if not isinstance(old_height, int) or old_height == new_height:
        return
    delta = new_height - old_height
    old_bottom = int(grid_pos.get("y", 0)) + old_height
    for panel in _root_panels(panels):
        if panel is nav:
            continue
        grid = panel.get("gridPos")
        if (
            isinstance(grid, dict)
            and isinstance(grid.get("y"), int)
            and grid["y"] >= old_bottom
            and not (delta < 0 and panel.get("type") == "row")
        ):
            grid["y"] += delta


def _root_panel_sort_key(panel: object) -> tuple[int, int]:
    if not isinstance(panel, dict):
        return (0, 0)
    grid = panel.get("gridPos")
    if not isinstance(grid, dict):
        return (0, 0)
    return (int(grid.get("y") or 0), int(grid.get("x") or 0))


def _operator_content_panels(
    panels: list[object], header_ids: set[object]
) -> list[dict[str, Any]]:
    return [
        panel
        for panel in panels
        if isinstance(panel, dict) and panel.get("id") not in header_ids
    ]


def _shift_operator_content(
    uid: str,
    content: list[dict[str, Any]],
    *,
    previous_y: int,
    target_y: int,
) -> None:
    if not content:
        return
    content_y = min(int(panel["gridPos"]["y"]) for panel in content)
    if content_y == target_y:
        return
    if content_y != previous_y or previous_y == target_y:
        raise SystemExit(
            f"{uid}: content starts at y={content_y}, expected {previous_y} or {target_y}"
        )
    delta = target_y - previous_y
    for panel in content:
        _shift_panel_tree(panel, delta=delta)


def _stamp_operator_header(
    uid: str,
    panels: list[object],
    spec: dict[int, tuple[int, int, int, int]],
) -> None:
    by_id = {panel.get("id"): panel for panel in panels if isinstance(panel, dict)}
    missing = set(spec) - set(by_id)
    if missing:
        raise SystemExit(f"{uid}: missing header panels {sorted(missing)}")
    for panel_id, (x, y, width, height) in spec.items():
        grid = by_id[panel_id].setdefault("gridPos", {})
        if not isinstance(grid, dict):
            raise SystemExit(f"{uid}: panel id={panel_id} missing gridPos")
        grid.update({"x": x, "y": y, "w": width, "h": height})


_OVERVIEW_BELOW_FOLD_ROW_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": 9510,
        "y": 22,
        "title": "Monitor Fleet & Global Alerts",
        "description": (
            "Expand for fleet alert counts and run processing state. "
            "The complete global alert list stays on Incident Workspace."
        ),
        "children": (
            (9605, 0, 23, 12, 4),
            (9606, 12, 23, 12, 4),
        ),
    },
    {
        "id": 9520,
        "y": 23,
        "title": "Review Provider Evidence & Checks",
        "description": (
            "Expand for saved provider probe evidence and check summary for the "
            "selected Run ID."
        ),
        "children": (
            (9480, 0, 24, 15, 6),
            (9481, 15, 24, 9, 6),
        ),
    },
    {
        "id": 9530,
        "y": 24,
        "title": "Review Stages, Contract Exclusions & FK Scope",
        "description": (
            "Expand for stage accounting, contract exclusions, and FK comparison "
            "scope for the selected Run ID."
        ),
        "children": (
            (9460, 0, 25, 15, 9),
            (9482, 15, 25, 9, 9),
            (9483, 0, 34, 24, 6),
        ),
    },
)
_OVERVIEW_BELOW_FOLD_ROW_IDS = frozenset(
    int(spec["id"]) for spec in _OVERVIEW_BELOW_FOLD_ROW_SPECS
)

_V5_HERO_TYPOGRAPHY: dict[str, dict[int, dict[str, int]]] = {
    "bioetl-control-plane-v1": {9422: {"titleSize": 16, "valueSize": 24}},
    "bioetl-overview-v2": {9604: {"titleSize": 16, "valueSize": 16}},
    "bioetl-dq-v2": {
        9400: {"titleSize": 16, "valueSize": 16},
        9402: {"titleSize": 16, "valueSize": 16},
    },
    "bioetl-incident-v1": {9401: {"titleSize": 16, "valueSize": 24}},
}


def _unwrap_overview_below_fold_rows(payload: dict[str, Any]) -> None:
    """Flatten v5 Overview collapsed rows before earlier builders run."""
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    unwrapped: list[dict[str, Any]] = []
    for panel in panels:
        if (
            isinstance(panel, dict)
            and panel.get("type") == "row"
            and panel.get("id") in _OVERVIEW_BELOW_FOLD_ROW_IDS
        ):
            unwrapped.extend(
                child for child in panel.get("panels") or [] if isinstance(child, dict)
            )
            continue
        unwrapped.append(panel)
    payload["panels"] = unwrapped


def _convert_overview_canvas_to_table(payload: dict[str, Any]) -> None:
    """Replace Overview canvas summary cards 9481/9482 with accessible native tables (DASH-AUD-005)."""
    specs = {
        9481: {
            "fields": [
                "check_result_display",
                "provider_check_note",
                "provider_check_scope",
            ],
            "index": {
                "check_result_display": 0,
                "provider_check_scope": 1,
                "provider_check_note": 2,
            },
            "rename": {
                "check_result_display": "Verdict",
                "provider_check_scope": "Scope",
                "provider_check_note": "Note",
            },
            "status_col": "Verdict",
            "widths": {"Verdict": 110, "Scope": 130},
            "limit": 1,
        },
        9482: {
            "fields": ["status", "detail", "limits"],
            "index": {"status": 0, "detail": 1, "limits": 2},
            "rename": {"status": "Status", "detail": "Detail", "limits": "Limits"},
            "status_col": "Status",
            "widths": {"Status": 110, "Detail": 180},
            "limit": 1,
        },
    }
    for panel in _walk_panels(payload.get("panels", [])):
        spec = specs.get(panel.get("id"))
        if spec is None:
            continue
        panel["type"] = "table"
        panel["options"] = {
            "showHeader": True,
            "cellHeight": "sm",
            "footer": {
                "show": False,
                "reducer": ["sum"],
                "fields": "",
                "countRows": False,
            },
        }
        keep_transforms = [
            t
            for t in panel.get("transformations") or []
            if isinstance(t, dict) and t.get("id") == "filterByValue"
        ]
        if spec["limit"] is not None:
            keep_transforms.append(
                {"id": "limit", "options": {"limitField": spec["limit"]}}
            )
        keep_transforms.append(
            {
                "id": "filterFieldsByName",
                "options": {"include": {"names": list(spec["fields"])}},
            }
        )
        keep_transforms.append(
            {
                "id": "organize",
                "options": {
                    "excludeByName": {},
                    "indexByName": dict(spec["index"]),
                    "renameByName": dict(spec["rename"]),
                },
            }
        )
        panel["transformations"] = keep_transforms
        fc = panel.setdefault("fieldConfig", {})
        defaults = fc.setdefault("defaults", {})
        defaults["custom"] = {
            "align": "left",
            "cellOptions": {"type": "auto", "wrapText": True},
            "inspect": True,
            "minWidth": 50,
            "wrapText": True,
        }
        overrides: list[dict[str, Any]] = []
        for col, width in spec["widths"].items():
            props: list[dict[str, Any]] = [{"id": "custom.width", "value": width}]
            if col == spec["status_col"]:
                props.append(
                    {
                        "id": "custom.cellOptions",
                        "value": {
                            "type": "color-text",
                            "wrapText": False,
                        },
                    }
                )
            overrides.append(
                {"matcher": {"id": "byName", "options": col}, "properties": props}
            )
        fc["overrides"] = overrides
        _stamp_overview_contrast_table(panel)


_EXCLUSION_REGEX_COLORS = {"^OK.*": "semi-dark-green", "^WARN.*": "text"}
_VERDICT_CONTRAST_COLORS = {"OK": "semi-dark-green", "WARN": "text"}


def _as_dict(value: object) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    return None


def _stamp_exclusion_regex_contrast(mappings: list[Any]) -> None:
    """Paint contract-exclusion regex maps with the #15229 text contrast."""
    for mapping in mappings:
        item = _as_dict(mapping)
        if item is None:
            continue
        if item.get("type") != "regex":
            continue
        options = _as_dict(item.get("options"))
        if options is None:
            continue
        result = _as_dict(options.get("result"))
        if result is None:
            continue
        color = _EXCLUSION_REGEX_COLORS.get(str(options.get("pattern")))
        if color is None:
            continue
        result["color"] = color


def _contrast_verdict_mappings(mappings: list[Any]) -> list[Any]:
    """Copy provider-check maps and apply Verdict color-text contrast."""
    verdict_maps = json.loads(json.dumps(mappings))
    for mapping in verdict_maps:
        item = _as_dict(mapping)
        if item is None:
            continue
        if item.get("type") != "value":
            continue
        options = _as_dict(item.get("options"))
        if options is None:
            continue
        for label, color in _VERDICT_CONTRAST_COLORS.items():
            entry = _as_dict(options.get(label))
            if entry is None:
                continue
            entry["color"] = color
    return verdict_maps


def _attach_verdict_mappings(panel: dict[str, Any], verdict_maps: list[Any]) -> None:
    """Keep Verdict color-text maps on the provider-check override."""
    for override in panel["fieldConfig"].get("overrides", []):
        if override.get("matcher") != {"id": "byName", "options": "Verdict"}:
            continue
        properties = [
            prop
            for prop in override.get("properties", [])
            if isinstance(prop, dict) and prop.get("id") != "mappings"
        ]
        properties.append({"id": "mappings", "value": verdict_maps})
        override["properties"] = properties
        return


def _stamp_overview_contrast_table(panel: dict[str, Any]) -> None:
    """Keep #15229 light-theme OK/WARN contrast after canvas-to-table conversion.

    Panel 9481 keeps auto-mode default mappings and paints Verdict through a
    color-text override. Panel 9482 colors the Status regex maps directly.
    """
    mappings = (
        panel.setdefault("fieldConfig", {}).setdefault("defaults", {}).get("mappings")
    )
    if not isinstance(mappings, list):
        return
    panel_id = panel.get("id")
    if panel_id == 9482:
        _stamp_exclusion_regex_contrast(mappings)
        return
    if panel_id == 9481:
        _attach_verdict_mappings(panel, _contrast_verdict_mappings(mappings))


def _wrap_overview_below_fold_rows(payload: dict[str, Any]) -> None:
    """Group Overview below-fold panels (y>=22) into 3 thematic collapsed rows (DASH-AUD-003)."""
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    by_id = {
        panel.get("id"): panel
        for panel in panels
        if isinstance(panel, dict) and isinstance(panel.get("id"), int)
    }
    moved_ids: set[int] = set()
    rows: list[dict[str, Any]] = []
    for spec in _OVERVIEW_BELOW_FOLD_ROW_SPECS:
        children: list[dict[str, Any]] = []
        for child_id, x, y, w, h in spec["children"]:
            child = by_id.get(child_id)
            if child is None:
                continue
            child.setdefault("gridPos", {}).update(x=x, y=y, w=w, h=h)
            children.append(child)
            moved_ids.add(child_id)
        rows.append(
            {
                "id": spec["id"],
                "type": "row",
                "title": spec["title"],
                "description": spec["description"],
                "collapsed": True,
                "gridPos": {"x": 0, "y": spec["y"], "w": 24, "h": 1},
                "panels": children,
            }
        )
    panels[:] = [
        panel
        for panel in panels
        if not (
            isinstance(panel, dict)
            and (
                panel.get("id") in moved_ids
                or panel.get("id") in _OVERVIEW_BELOW_FOLD_ROW_IDS
            )
        )
    ]
    panels.extend(rows)


def _collect_row_children(
    rows: dict[Any, dict[str, Any]], source_ids: tuple[int, ...]
) -> dict[int, dict[str, Any]]:
    """Collect integer-keyed child panels from the specified collapsed row shells."""
    collected: dict[int, dict[str, Any]] = {}
    for src_id in source_ids:
        src = rows.get(src_id)
        if not isinstance(src, dict):
            continue
        for child in src.get("panels") or []:
            if isinstance(child, dict) and isinstance(child.get("id"), int):
                collected[child["id"]] = child
    return collected


def _stack_full_width_children(children: list[dict[str, Any]], y_start: int) -> int:
    """Place panels full-width vertically starting at y_start; return next y."""
    y_cursor = y_start
    for child in children:
        grid = child.setdefault("gridPos", {})
        h = int(grid.get("h") or 6)
        grid.update(x=0, y=y_cursor, w=24, h=h)
        y_cursor += h
    return y_cursor


def _consolidate_incident_alert_row(rows: dict[Any, dict[str, Any]]) -> None:
    """Consolidate global alert, suspect, and domain evidence into row 2020."""
    row_2020 = rows.get(2020)
    if row_2020 is None:
        return
    children_by_id = _collect_row_children(rows, (32010, 32005, 2020, 2099))
    order_2020 = (22010, 22005, 2006, 2007, 2002, 2003, 2004, 22011, 22012)
    ordered = [children_by_id[pid] for pid in order_2020 if pid in children_by_id]
    ordered.extend(
        child for pid, child in children_by_id.items() if pid not in order_2020
    )
    row_2020["title"] = "Inspect Global Alerts, Suspects & Domain Evidence"
    row_2020["description"] = (
        "Expand for full global suspects, global alerts, alert state history, "
        "and domain suspect measurements across the fleet."
    )
    row_2020["collapsed"] = True
    y_start = int((row_2020.get("gridPos") or {}).get("y") or 24) + 1
    _stack_full_width_children(ordered, y_start)
    row_2020["panels"] = ordered


def _consolidate_incident_run_workflow_row(rows: dict[Any, dict[str, Any]]) -> None:
    """Consolidate selected-run and workflow evidence into row 2100."""
    row_2100 = rows.get(2100)
    if row_2100 is None:
        return
    children_by_id = _collect_row_children(rows, (2100, 9450, 9700))
    row_2100["title"] = "Inspect Selected Run & Workflow Evidence"
    row_2100["description"] = (
        "Expand for saved selected-run verdict, domain trust reasons, canonical "
        "handoffs, and current workflow evidence."
    )
    row_2100["collapsed"] = True
    y_start = int((row_2100.get("gridPos") or {}).get("y") or 25) + 1
    primary = [
        children_by_id[pid] for pid in (2101, 9451, 9701) if pid in children_by_id
    ]
    y_cursor = _stack_full_width_children(primary, y_start)
    handoff_ids = [pid for pid in (9452, 9460) if pid in children_by_id]
    packed = list(primary)
    for idx, pid in enumerate(handoff_ids):
        child = children_by_id[pid]
        child.setdefault("gridPos", {}).update(
            x=idx * 12,
            y=y_cursor,
            w=12 if len(handoff_ids) == 2 else 24,
            h=3,
        )
        packed.append(child)
    known = {2101, 9451, 9701, 9452, 9460}
    packed.extend(child for pid, child in children_by_id.items() if pid not in known)
    row_2100["panels"] = packed


def _consolidate_incident_detail_rows(payload: dict[str, Any]) -> None:
    """Consolidate Incident detail rows from 16 to 7 thematic rows (DASH-AUD-003)."""
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    rows = {
        panel.get("id"): panel
        for panel in panels
        if isinstance(panel, dict) and panel.get("type") == "row"
    }
    _consolidate_incident_alert_row(rows)
    _group_incident_saved_run_actions(panels)
    _consolidate_incident_run_workflow_row(rows)
    retired_detail_rows = {32010, 32005, 2099, 9450, 9700, 9451, 9452, 9460, 9701}
    panels[:] = [
        panel
        for panel in panels
        if not (isinstance(panel, dict) and panel.get("id") in retired_detail_rows)
    ]
    from scripts.ops.observability.grafana._incident_fleet_rows import FLEET_ROW_THEMES
    from scripts.ops.observability.grafana.apply_phase4_reflow import reflow_fleet_row

    by_id = {panel.get("id"): panel for panel in panels if isinstance(panel, dict)}
    for theme in FLEET_ROW_THEMES:
        fleet_row = by_id.get(theme.row_id)
        if fleet_row is not None:
            reflow_fleet_row(fleet_row, description=theme.description)


def _apply_v5_hero_typography(payload: dict[str, Any]) -> None:
    """Unify Hero stat card typography scale across detail boards (DASH-AUD-010)."""
    uid = str(payload.get("uid") or "")
    specs = _V5_HERO_TYPOGRAPHY.get(uid)
    if not specs:
        return
    for panel in payload.get("panels") or []:
        if not isinstance(panel, dict):
            continue
        text_spec = specs.get(panel.get("id"))
        if text_spec is None:
            continue
        options = panel.setdefault("options", {})
        text_opts = options.setdefault("text", {})
        text_opts.update(text_spec)


def _apply_operator_header_geometry(payload: dict[str, Any]) -> None:
    """Stamp the shared v3 header and shift later panels once."""
    uid = str(payload.get("uid") or "")
    spec = _OPERATOR_HEADER_GEOMETRY.get(uid)
    if spec is None:
        return
    panels = payload.get("panels")
    if not isinstance(panels, list):
        raise SystemExit(f"{uid}: dashboard panels must be a list")
    _shift_operator_content(
        uid,
        _operator_content_panels(panels, set(spec)),
        previous_y=_OPERATOR_PREVIOUS_CONTENT_Y[uid],
        target_y=_OPERATOR_CONTENT_Y[uid],
    )
    _stamp_operator_header(uid, panels, spec)
    panels.sort(key=_root_panel_sort_key)


def _stamp_nav_panel(nav: dict[str, Any], panels: list[object]) -> None:
    # The link-only navigation has no visible heading on any dashboard.
    # Keep its inventory name as metadata; links retain visible names and tooltips.
    nav["title"] = ""
    nav["type"] = "text"
    nav["description"] = NAV_DESCRIPTION
    _expand_nav_height(nav, panels, new_height=NAV_HEIGHT)
    grid_pos = nav["gridPos"]
    if not isinstance(grid_pos, dict):
        raise SystemExit("navigation panel gridPos must be an object")
    grid_pos["h"] = NAV_HEIGHT
    grid_pos.update({"w": 24, "x": 0, "y": 0})


def _attach_nav_bus(nav: dict[str, Any], *, current_uid: str) -> None:
    # Compact replay skips the earlier nav stamp, so the shared description
    # must be written on every attach.
    nav["description"] = NAV_DESCRIPTION
    nav["options"] = {
        "mode": "html",
        "bioetlDisplayTitle": NAV_DISPLAY_TITLE,
        "content": render_html(current_uid=current_uid),
    }
    bus_titles = {item["title"] for item in BUS}
    bus_uids = {item["uid"] for item in BUS}
    previous_links = raw if isinstance(raw := nav.get("links"), list) else []
    extra_links = [
        link
        for link in previous_links
        if isinstance(link, dict)
        and link.get("title") not in bus_titles
        # Drop stale aliases of bus targets (e.g. legacy "Run Explorer" chips);
        # the canonical bus already routes to every uid in BUS.
        and not any(f"/d/{uid}/" in str(link.get("url", "")) for uid in bus_uids)
    ]
    nav["links"] = render_links(current_uid=current_uid) + extra_links
    nav.pop("transparent", None)


def _detach_trust_range_panels(panels: list[object]) -> list[dict[str, Any]]:
    """Remove non-selected-run panels from a Trust panel tree."""
    moved: list[dict[str, Any]] = []
    kept: list[object] = []
    for panel in panels:
        if not isinstance(panel, dict):
            kept.append(panel)
            continue
        panel_id = panel.get("id")
        if panel.get("type") == "row":
            children = panel.get("panels")
            nested = children if isinstance(children, list) else []
            moved.extend(_detach_trust_range_panels(nested))
            panel["panels"] = nested
            if panel_id in _TRUST_DROP_EMPTY_ROW_IDS and not nested:
                continue
            kept.append(panel)
            continue
        if panel_id in _TRUST_DROP_PANEL_IDS:
            continue
        if panel_id in _TRUST_MOVE_PANEL_IDS:
            remapped = _RUNTIME_PANEL_ID_REMAP.get(panel_id)
            if isinstance(remapped, int):
                panel["id"] = remapped
            moved.append(panel)
            continue
        kept.append(panel)
    panels[:] = kept
    return moved


def _stash_trust_range_panels(payload: dict[str, Any]) -> None:
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    _MOVED_TRUST_RANGE_PANELS.extend(_detach_trust_range_panels(panels))


def _attach_trust_range_panels(payload: dict[str, Any]) -> None:
    """Park relocated Trust range panels on Pipeline Diagnostics."""
    if not _MOVED_TRUST_RANGE_PANELS:
        return
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    row = next(
        (
            panel
            for panel in panels
            if isinstance(panel, dict) and panel.get("id") == _RUNTIME_RANGE_ROW_ID
        ),
        None,
    )
    if row is None:
        bottoms = [
            int(panel["gridPos"]["y"]) + int(panel["gridPos"]["h"])
            for panel in panels
            if isinstance(panel, dict)
            and isinstance(panel.get("gridPos"), dict)
            and isinstance(panel["gridPos"].get("y"), int)
            and isinstance(panel["gridPos"].get("h"), int)
        ]
        row = {
            "id": _RUNTIME_RANGE_ROW_ID,
            "type": "row",
            "title": "Inspect Pipeline Range Evidence",
            "collapsed": True,
            "gridPos": {"x": 0, "y": max(bottoms, default=0), "w": 24, "h": 1},
            "panels": [],
            "description": (
                "CURRENT and selected-range signals moved from 1. Trust. "
                "They do not assess one selected Run ID."
            ),
        }
        panels.append(row)
    children = row.get("panels")
    if not isinstance(children, list):
        children = []
        row["panels"] = children
    present = {child.get("id") for child in children if isinstance(child, dict)}
    for panel in _MOVED_TRUST_RANGE_PANELS:
        if panel.get("id") not in present:
            children.append(panel)
            present.add(panel.get("id"))
    _MOVED_TRUST_RANGE_PANELS.clear()


def _retain_dq_selected_run_panels(payload: dict[str, Any]) -> None:
    """Keep only panels that assess the selected Run ID.

    Run ID is always set on 5. Data Quality. Prometheus CURRENT and TIME RANGE
    panels do not read that id, so they are not part of this dashboard.
    """
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    found: dict[int, dict[str, Any]] = {}

    def _collect(items: list[object]) -> None:
        for panel in items:
            if not isinstance(panel, dict):
                continue
            panel_id = panel.get("id")
            if panel_id in _DQ_SELECTED_RUN_IDS and panel_id not in found:
                found[int(panel_id)] = panel
            children = panel.get("panels")
            if isinstance(children, list):
                _collect(children)

    _collect(panels)
    missing = set(_DQ_SELECTED_RUN_IDS).difference(found)
    if missing:
        raise SystemExit(
            "bioetl-dq-v2: missing selected-run panels " + str(sorted(missing))
        )
    for panel in found.values():
        panel.pop("panels", None)
    payload["panels"] = [found[panel_id] for panel_id in _DQ_SELECTED_RUN_IDS]
    scope = found[9400]
    scope["title"] = ""
    scope["description"] = _DQ_SCOPE_DESCRIPTION
    options = scope.setdefault("options", {})
    if not isinstance(options, dict):
        raise SystemExit("bioetl-dq-v2: panel 9400 options must be an object")
    options["mode"] = "html"
    options["bioetlDisplayTitle"] = "Understand Evidence Scope"
    options["content"] = _DQ_SCOPE_HTML
    for panel_id in (9402, 9403):
        table = found[panel_id]
        table_options = table.setdefault("options", {})
        if not isinstance(table_options, dict):
            raise SystemExit(
                f"bioetl-dq-v2: panel {panel_id} options must be an object"
            )
        footer = table_options.setdefault("footer", {})
        if not isinstance(footer, dict):
            raise SystemExit(f"bioetl-dq-v2: panel {panel_id} footer must be an object")
        footer["enablePagination"] = True


_FLEET_STAGE_FILTER_RE = re.compile(r',?stage=~"\$stage"')


def _stamp_runtime_fleet_panel(panel: dict[str, Any]) -> None:
    panel_id = panel.get("id")
    description = str(panel.get("description") or "")
    # The incident workspace has no $stage variable; the moved fleet panels
    # intentionally cover every stage, so drop the unbound selector.
    for target in panel.get("targets") or []:
        if not isinstance(target, dict):
            continue
        expr = target.get("expr")
        if isinstance(expr, str) and 'stage=~"$stage"' in expr:
            target["expr"] = _FLEET_STAGE_FILTER_RE.sub("", expr)
    if panel.get("id") == 18940:
        panel["title"] = "Monitor Pipeline Status"
        panel["description"] = (
            "CURRENT · Worst domain priority in the selected workflow/pipeline/run-type "
            "scope. Mapping: 0=OK, 1=UNKNOWN, 2=WARN, 3=CRIT; null is UNKNOWN. "
            "Run ID does not filter this card. A workflow-wide failure does not "
            "prove that this pipeline or the selected run failed."
        )
    if panel_id == 9102 and "evidence confidence" not in description.lower():
        panel["description"] = (
            description.rstrip()
            + " Evidence confidence is monitoring quality, not the selected Run ID verdict."
        )
    if panel_id in {893, 907} and not description.startswith("TIME RANGE"):
        panel["description"] = "TIME RANGE · " + description
    if panel.get("type") != "stat":
        return
    field_config = panel.setdefault("fieldConfig", {})
    if not isinstance(field_config, dict):
        return
    defaults = field_config.setdefault("defaults", {})
    if isinstance(defaults, dict) and not defaults.get("noValue"):
        defaults["noValue"] = "UNKNOWN"


def _stamp_runtime_answer(panel: dict[str, Any]) -> None:
    transforms = panel.setdefault("transformations", [])
    if isinstance(transforms, list) and not any(
        isinstance(item, dict) and item.get("id") == "limit" for item in transforms
    ):
        transforms.insert(0, {"id": "limit", "options": {"limitField": 1}})
    field_config = panel.setdefault("fieldConfig", {})
    if not isinstance(field_config, dict):
        return
    defaults = field_config.setdefault("defaults", {})
    if not isinstance(defaults, dict):
        return
    links = defaults.setdefault("links", [])
    if not isinstance(links, list):
        return
    titles = {link.get("title") for link in links if isinstance(link, dict)}
    for link in (
        {
            "title": "Open Trust replay readiness",
            "url": (
                "/d/bioetl-control-plane-v1/2-replay-readiness?${workflow:queryparam}"
                "&${pipeline:queryparam}&${run_type:queryparam}"
                "&${run_id:queryparam}&viewPanel=9422"
            ),
            "targetBlank": False,
        },
        {
            "title": "Open fleet signals on Incident",
            "url": (
                "/d/bioetl-incident-v1/5-incident-workspace?${workflow:queryparam}"
                "&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}"
            ),
            "targetBlank": False,
        },
    ):
        if link["title"] not in titles:
            links.append(link)


def _stamp_runtime_scope(panel: dict[str, Any]) -> None:
    panel["title"] = ""
    panel["description"] = (
        "SELECTED RUN · This page assesses the selected Run ID from saved HTTP "
        "evidence. Fleet status and time-range charts are on Incident Workspace. "
        "An empty Prometheus series is not this run's verdict."
    )
    options = panel.setdefault("options", {})
    if not isinstance(options, dict):
        raise SystemExit("bioetl-runtime: panel 9400 options must be an object")
    options["mode"] = "html"
    options["bioetlDisplayTitle"] = "Understand Pipeline Scope"
    options["content"] = (
        '<div style="padding:4px 10px;border-left:4px solid #6b7280;font-size:16px;'
        'line-height:1.2;white-space:normal;overflow-wrap:anywhere">'
        '<div style="max-width:96ch">SELECTED RUN · Saved evidence for the selected '
        "Run ID. Fleet and time-range charts are on Incident Workspace, not this "
        "verdict.</div></div>"
    )


def _retain_runtime_selected_run(payload: dict[str, Any]) -> None:
    """Keep saved-run panels on Pipeline Diagnostics and park the fleet elsewhere."""
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    found: dict[int, dict[str, Any]] = {}
    moved: list[dict[str, Any]] = []
    moved_ids: set[object] = set()

    def collect(items: list[object]) -> None:
        for panel in items:
            if not isinstance(panel, dict):
                continue
            children = panel.get("panels")
            if isinstance(children, list):
                collect(children)
            panel_id = panel.get("id")
            if (
                panel_id in _RUNTIME_DROP_IDS
                or panel_id in {9401, 9450, 9451, 9452}
                or panel.get("type") == "row"
            ):
                continue
            if panel_id in _RUNTIME_SELECTED_IDS:
                if panel_id not in found:
                    panel.pop("panels", None)
                    found[int(panel_id)] = panel
                continue
            if panel_id in _RUNTIME_FLEET_ID_REMAP:
                panel["id"] = _RUNTIME_FLEET_ID_REMAP[panel_id]
                panel_id = panel["id"]
            if panel_id not in moved_ids:
                moved.append(panel)
                moved_ids.add(panel_id)

    collect(panels)
    missing = set(_RUNTIME_SELECTED_IDS).difference(found)
    if missing:
        raise SystemExit(
            "bioetl-runtime: missing selected-run panels " + str(sorted(missing))
        )
    for panel in moved:
        _stamp_runtime_fleet_panel(panel)
    _MOVED_RUNTIME_FLEET.extend(moved)
    payload["panels"] = [found[panel_id] for panel_id in _RUNTIME_SELECTED_IDS]
    _stamp_runtime_answer(found[9998])
    _stamp_runtime_scope(found[9400])
    for panel_id in (9402, 9403):
        footer = found[panel_id].setdefault("options", {}).setdefault("footer", {})
        if isinstance(footer, dict):
            footer["enablePagination"] = True
    _set_panel_no_value(
        found[9403],
        "SELECT RUN — no exact Run ID selected. Choose a run in Inspect Recent Runs.",
    )


_FLEET_ID_COLLISIONS = frozenset({9401, 9450, 9451, 9452, 1000, 9400, 9402, 9403})


def _strip_fleet_id_collisions(panels: list[object]) -> None:
    row = next(
        (
            panel
            for panel in panels
            if isinstance(panel, dict) and panel.get("id") == _RUNTIME_FLEET_ROW_ID
        ),
        None,
    )
    if not isinstance(row, dict):
        return
    children = row.get("panels")
    if not isinstance(children, list):
        return
    row["panels"] = [
        child
        for child in children
        if not isinstance(child, dict) or child.get("id") not in _FLEET_ID_COLLISIONS
    ]


def _stamp_incident_row_help(payload: dict[str, Any]) -> None:
    """Collapsed Incident rows must say what the operator will see."""
    help_text = {
        2020: (
            "Expand for alert state history and the impact note. "
            "These rows do not replace the ranked suspect."
        ),
        32010: (
            "Expand for the full global suspect table. "
            "The first screen already shows the ranked subset."
        ),
        32005: (
            "Expand for the full global alert table. "
            "The first screen already shows Monitor Global Alerts."
        ),
        9700: (
            "Expand for current workflow evidence. "
            "This table is not the selected Run ID verdict."
        ),
    }

    def walk(panels: object) -> None:
        if not isinstance(panels, list):
            return
        for panel in panels:
            if not isinstance(panel, dict):
                continue
            text = help_text.get(cast(int, panel.get("id")))
            if text:
                panel["description"] = text
            walk(panel.get("panels"))

    walk(payload.get("panels"))


# These bands reserve space for the full title and the native menu at 900 px.
_FLEET_CARD_WIDTHS = {
    237: 12,
    16: 12,
    205: 24,
    241: 24,
    891: 12,
    892: 12,
    4: 12,
    5: 12,
    6: 24,
    1: 12,
    3: 12,
    104: 24,
    133: 12,
    121: 12,
    102: 12,
    103: 12,
}

# Stage Progress needs space for several entries per page.
_FLEET_CARD_MIN_HEIGHTS = {2460: 7}
_FLEET_CARD_FIXED_HEIGHTS = {205: 3}


def _pack_fleet_children(row: dict[str, Any]) -> None:
    """Place fleet children on a shelf so expanded rows do not hide charts."""
    children = [
        child
        for child in row.get("panels") or []
        if isinstance(child, dict) and isinstance(child.get("gridPos"), dict)
    ]
    children.sort(
        key=lambda panel: (
            int(panel["gridPos"].get("y") or 0),
            int(panel["gridPos"].get("x") or 0),
            int(panel.get("id") or 0),
        )
    )
    y = int((row.get("gridPos") or {}).get("y") or 0) + 1
    x = 0
    row_height = 0
    for child in children:
        grid = child["gridPos"]
        width = _FLEET_CARD_WIDTHS.get(
            child["id"], min(24, max(1, int(grid.get("w") or 24)))
        )
        min_height = _FLEET_CARD_MIN_HEIGHTS.get(child["id"], 1)
        height = _FLEET_CARD_FIXED_HEIGHTS.get(
            child["id"], max(min_height, int(grid.get("h") or 4))
        )
        if x and x + width > 24:
            y += row_height
            x = 0
            row_height = 0
        grid["x"] = x
        grid["y"] = y
        grid["w"] = width
        grid["h"] = height
        x += width
        row_height = max(row_height, height)
    row["panels"] = children


def _attach_runtime_fleet_row(payload: dict[str, Any]) -> None:
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    _strip_fleet_id_collisions(panels)
    if not _MOVED_RUNTIME_FLEET:
        existing = next(
            (
                panel
                for panel in panels
                if isinstance(panel, dict) and panel.get("id") == _RUNTIME_FLEET_ROW_ID
            ),
            None,
        )
        if isinstance(existing, dict):
            for child in existing.get("panels") or []:
                if isinstance(child, dict):
                    _stamp_runtime_fleet_panel(child)
            _pack_fleet_children(existing)
        _apply_fleet_row_themes(payload)
        return
    incoming: list[dict[str, Any]] = []
    seen: set[object] = set()
    for panel in _MOVED_RUNTIME_FLEET:
        panel_id = panel.get("id")
        if panel_id in seen:
            continue
        seen.add(panel_id)
        incoming.append(panel)
    _MOVED_RUNTIME_FLEET.clear()
    row = next(
        (
            panel
            for panel in panels
            if isinstance(panel, dict) and panel.get("id") == _RUNTIME_FLEET_ROW_ID
        ),
        None,
    )
    if row is None:
        bottoms = [
            int(panel["gridPos"]["y"]) + int(panel["gridPos"]["h"])
            for panel in panels
            if isinstance(panel, dict)
            and isinstance(panel.get("gridPos"), dict)
            and isinstance(panel["gridPos"].get("y"), int)
            and isinstance(panel["gridPos"].get("h"), int)
        ]
        row = {
            "id": _RUNTIME_FLEET_ROW_ID,
            "type": "row",
            "title": "Pipeline fleet and range, not this Run ID",
            "collapsed": True,
            "gridPos": {"x": 0, "y": max(bottoms, default=0), "w": 24, "h": 1},
            "description": (
                "CURRENT and TIME RANGE signals moved from Pipeline Diagnostics. "
                "They do not assess one selected Run ID. Empty is UNKNOWN, not a healthy run."
            ),
            "panels": [],
        }
        panels.append(row)
    children = row.get("panels")
    if not isinstance(children, list):
        children = []
        row["panels"] = children
    present = {child.get("id") for child in children if isinstance(child, dict)}
    for panel in incoming:
        if panel.get("id") not in present:
            children.append(panel)
            present.add(panel.get("id"))
    for child in children:
        if isinstance(child, dict):
            _stamp_runtime_fleet_panel(child)
    if isinstance(row, dict):
        _pack_fleet_children(row)
    _apply_fleet_row_themes(payload)


def _apply_fleet_row_themes(payload: dict[str, Any]) -> None:
    """Split the fleet shelf into themed rows (#14307, DES-011).

    One collapsed row used to hide 69 child panels behind a single
    header. The shelf keeps every panel but is regrouped by the operator
    question, so expanding one theme never walks the whole fleet.
    """
    from scripts.ops.observability.grafana._incident_fleet_rows import (
        FLEET_PARENT_ROW_ID,
        FLEET_ROW_THEMES,
        RETIRED_FLEET_ROW_IDS,
        partition_fleet_children,
    )

    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    parent = next(
        (
            panel
            for panel in panels
            if isinstance(panel, dict) and panel.get("id") == FLEET_PARENT_ROW_ID
        ),
        None,
    )
    if not isinstance(parent, dict):
        return
    themed_rows = {
        theme.row_id: next(
            (
                panel
                for panel in panels
                if isinstance(panel, dict) and panel.get("id") == theme.row_id
            ),
            None,
        )
        for theme in FLEET_ROW_THEMES
    }
    # A regenerated shelf already carries the themed rows, so collect the
    # fleet panels from every themed row before regrouping them.
    fleet_children: list[dict[str, Any]] = []
    seen_fleet_ids: set[int] = set()
    source_rows: list[Any] = list(themed_rows.values()) + [
        panel
        for panel in panels
        if isinstance(panel, dict) and panel.get("id") in RETIRED_FLEET_ROW_IDS
    ]
    for themed in source_rows:
        if not isinstance(themed, dict):
            continue
        for child in themed.get("panels") or []:
            if isinstance(child, dict) and child.get("id") not in seen_fleet_ids:
                fleet_children.append(child)
                if isinstance(child.get("id"), int):
                    seen_fleet_ids.add(child["id"])
    panels[:] = [
        panel
        for panel in panels
        if not (isinstance(panel, dict) and panel.get("id") in RETIRED_FLEET_ROW_IDS)
    ]
    fleet_children.sort(
        key=lambda child: (
            int((child.get("gridPos") or {}).get("y") or 0),
            int((child.get("gridPos") or {}).get("x") or 0),
            int(child.get("id") or 0),
        )
    )
    buckets = partition_fleet_children(fleet_children)
    index = panels.index(parent)
    parent_grid = parent.get("gridPos") or {"x": 0, "y": 0, "w": 24, "h": 1}
    for offset, theme in enumerate(FLEET_ROW_THEMES):
        row = (
            parent if theme.row_id == FLEET_PARENT_ROW_ID else themed_rows[theme.row_id]
        )
        if theme.row_id != FLEET_PARENT_ROW_ID:
            if not isinstance(row, dict):
                row = {
                    "id": theme.row_id,
                    "type": "row",
                    "title": theme.title,
                    "collapsed": True,
                    "gridPos": {
                        "x": int(parent_grid.get("x") or 0),
                        "y": int(parent_grid.get("y") or 0),
                        "w": 24,
                        "h": 1,
                    },
                    "description": theme.description,
                    "panels": [],
                }
                panels.insert(index + offset, row)
        row["type"] = "row"
        row["title"] = theme.title
        row["collapsed"] = True
        row["description"] = theme.description
        grid = row.setdefault("gridPos", {})
        grid["x"] = 0
        grid["w"] = 24
        grid["h"] = 1
        row["panels"] = buckets.get(theme.row_id, [])
        _pack_fleet_children(row)


def apply_to_dashboard(
    path: Path, *, current_uid: str, check: bool = False, state_followup: bool = False
) -> bool:
    from scripts.engineering.common.repo_paths import ensure_path_within_root

    safe_path = ensure_path_within_root(path, DASH_DIR)
    payload = json.loads(
        safe_path.read_text(encoding="utf-8")  # NOSONAR - confined under DASH_DIR
    )
    from scripts.ops.observability.grafana._audit_presentation import (
        restore_native_current_presentation,
    )

    restore_native_current_presentation(payload)
    if current_uid == "bioetl-overview-v2":
        _unwrap_overview_below_fold_rows(payload)
        payload["panels"] = [
            panel
            for panel in payload["panels"]
            if panel.get("id") not in {9480, 9481, 9460, 9461, 2005, 32005, 1001}
        ]
        for panel in payload["panels"]:
            if panel.get("id") == 9450:
                panel["gridPos"]["y"] = 17
                for child in panel.get("panels", []):
                    child["gridPos"]["y"] = 18
    if current_uid == "bioetl-overview-v2":
        payload["description"] = (
            "SELECTED RUN. Run ID is always selected. The first screen shows the "
            "saved status and the domain verdicts for that run. Inspect Run Context "
            "holds identity and processed records. CURRENT fleet panels, First Action, "
            "and TIME RANGE history are not on Overview. run_id is HTTP context only "
            "and is never a Prometheus label."
        )
    elif current_uid == "bioetl-runtime":
        payload["description"] = (
            "SELECTED RUN. Run ID is always selected. The first screen shows the "
            "saved pipeline status, identity, and processed records for that run. "
            "Fleet blockers, coverage, and time-range charts are on Incident "
            "Workspace. They do not assess this Run ID."
        )
        _attach_trust_range_panels(payload)
        _retain_runtime_selected_run(payload)
    elif current_uid == "bioetl-dq-v2":
        payload["description"] = (
            "SELECTED RUN. Run ID is always selected. The first screen shows the "
            "saved data-quality status, identity, and processed records for that "
            "run. CURRENT pipeline status and TIME RANGE scores are not on this "
            "page. A time-range value never proves this run."
        )
        _retain_dq_selected_run_panels(payload)
    elif current_uid == "bioetl-control-plane-v1":
        payload["description"] = (
            "Can the selected Run ID be exact-replayed from saved evidence? The "
            "first screen shows Review Exact Replay Readiness and Review Exact "
            "Replay Checks. Scroll down to Review Selected-Run Trust. Expand "
            "Inspect Manifest / Lineage / Retention to open Review Retention Compliance."
        )
        _stash_trust_range_panels(payload)
    elif current_uid == "bioetl-incident-v1":
        _attach_runtime_fleet_row(payload)
        for panel in _walk_panels(payload.get("panels", [])):
            for target in panel.get("targets", []):
                expression = target.get("expr")
                if isinstance(expression, str):
                    target["expr"] = expression.replace(
                        "$provider_hint", _PROVIDER_SELECTOR
                    )
    # Remove generated details before earlier layout passes measure bottom rows.
    payload["panels"] = [
        panel for panel in payload.get("panels", []) if panel.get("id") != 9450
    ]
    if current_uid == "bioetl-incident-v1":
        for row in payload.get("panels", []):
            if isinstance(row, dict) and row.get("id") == 2100:
                row["panels"] = [
                    child
                    for child in row.get("panels", [])
                    if not (
                        isinstance(child, dict)
                        and child.get("id") in {9451, 9452, 9460, 9701}
                    )
                ]
    from scripts.ops.observability.grafana.dashboard_context_links import (
        _rewrite_links,
        normalize_dashboard_actions,
        finalize_dashboard_links,
        retire_runtime_links,
    )

    if state_followup:
        from scripts.ops.observability.grafana._dashboard_state_followup import (
            apply_dashboard,
            clean_links,
        )

        apply_dashboard(payload)
        clean_links(payload)
    normalize_dashboard_actions(payload)
    _remove_obsolete_provider_handoff_variable(payload)
    _fail_closed_provider_handoffs(
        payload, provider_declared=current_uid in _PROVIDER_VARIABLE_UIDS
    )
    panels = payload.get("panels") or []
    nav = next((p for p in panels if isinstance(p, dict) and p.get("id") == 1000), None)
    if nav is None:
        # Phase 2 §2.1: Run Explorer also carries panel 1000.
        nav = {
            "id": 1000,
            "type": "text",
            "title": "",
            "gridPos": {"x": 0, "y": 0, "w": 24, "h": NAV_HEIGHT},
            "options": {"mode": "html", "content": ""},
            "links": [],
        }
        panels.insert(0, nav)
        payload["panels"] = panels
        for panel in panels:
            if not isinstance(panel, dict) or panel is nav:
                continue
            grid = panel.get("gridPos")
            if isinstance(grid, dict) and isinstance(grid.get("y"), int):
                grid["y"] = int(grid["y"]) + NAV_HEIGHT
    compact_replay = current_uid == "bioetl-control-plane-v1" and any(
        isinstance(p, dict) and p.get("id") == 9430 for p in panels
    )
    if not compact_replay:
        _stamp_nav_panel(nav, panels)
        _restore_minimum_first_window_heights(panels, current_uid=current_uid)
        _layout_uid_first_window(panels, current_uid=current_uid)
        _reclaim_first_window_overflow(nav, panels, current_uid=current_uid)
        _layout_uid_first_window(panels, current_uid=current_uid)
        _normalize_collapsed_row_children(panels)
        _layout_uid_detail_panels(panels, current_uid=current_uid)
    _attach_nav_bus(nav, current_uid=current_uid)
    stamp_selector_columns(payload)
    # Remove our generated row before other appenders calculate their tail y.
    payload["panels"] = [p for p in payload["panels"] if p.get("id") != 9700]
    stamp_selected_run_panels(payload)
    from scripts.ops.observability.grafana._visual_usability import (
        apply_visual_usability,
    )

    apply_visual_usability(payload)
    from scripts.ops.observability.grafana._gr_db_corrections import apply_corrections

    apply_corrections(payload)
    from scripts.ops.observability.grafana._evidence_readability import (
        apply_evidence_readability,
    )

    apply_evidence_readability(payload)
    # explain_incident stamps HTML hrefs after the early normalize_dashboard_actions
    # pass; re-run content/url serialization so All/`.*` selection stays encoded.
    _rewrite_links(payload)
    from scripts.ops.observability.grafana._workflow_scope import apply_workflow_scope

    apply_workflow_scope(payload)
    if current_uid == "bioetl-incident-v1":
        _stamp_incident_row_help(payload)
    finalize_dashboard_links(payload)
    from scripts.ops.observability.grafana._run_explorer_columns import (
        apply_run_explorer_columns,
    )

    apply_run_explorer_columns(payload)
    from scripts.ops.observability.grafana._provider_evidence_columns import (
        apply_provider_evidence_columns,
    )

    apply_provider_evidence_columns(payload)
    if current_uid == "bioetl-provider-health-v2":
        payload["panels"] = [
            panel for panel in payload["panels"] if panel.get("id") not in {9402, 9403}
        ]
    from scripts.ops.observability.grafana._provider_evidence_columns import (
        apply_stage_removal_columns,
    )

    apply_stage_removal_columns(payload)
    # Saved run evidence belongs to Overview; construct it from the canonical
    # panel builders so standalone regeneration never depends on another JSON.
    if current_uid == "bioetl-overview-v2":
        from scripts.ops.observability.grafana._selected_run_panels import (
            _append_saved_run_evidence_row,
        )

        _append_saved_run_evidence_row(
            payload["panels"], include_duration=False, uid=current_uid
        )
        apply_stage_removal_columns(payload)
    elif current_uid == "bioetl-runtime":
        payload["panels"] = [p for p in payload["panels"] if p.get("id") != 9450]
    stamp_selector_columns(payload)
    from scripts.ops.observability.grafana._provider_evidence_columns import (
        apply_provider_evidence_columns,
    )

    apply_provider_evidence_columns(payload)
    from scripts.ops.observability.grafana._overview_identity import (
        apply_saved_evidence_readability,
    )

    apply_saved_evidence_readability(payload)
    _pack_incident_tail_rows(payload)
    if current_uid == "bioetl-control-plane-v1":
        from scripts.ops.observability.grafana._replay_layout import apply_replay_layout
        from scripts.ops.observability.grafana._replay_readiness_design import (
            apply_replay_readiness_design,
            apply_trust_action_display,
        )

        apply_replay_layout(payload)
        apply_replay_readiness_design(payload)
        apply_trust_action_display(payload)
    retire_runtime_links(payload)
    if current_uid == "bioetl-control-plane-v1":
        pending = [payload]
        while pending:
            parent = pending.pop()
            children = parent.get("panels", [])
            removed = next((p for p in children if p.get("id") == 9403), None)
            if removed:
                children.remove(removed)
                for panel in children:
                    if panel["gridPos"]["y"] > removed["gridPos"]["y"]:
                        panel["gridPos"]["y"] -= removed["gridPos"]["h"]
            pending.extend(children)
    if current_uid == "bioetl-overview-v2":
        payload["panels"] = [p for p in payload["panels"] if p.get("id") != 9450]
        # Preserve DASH-COPY-003 action verbs on saved-evidence surfaces.
        titles = {
            9002: "Review Run Domains",
            9603: "Review Selected Run Status",
            9300: "Review Run Identity",
            9604: "Review Overall Verdict",
            9480: "Review Provider Evidence",
            9481: "Review Provider Check",
            9482: "Review Contract Exclusions",
        }
        for panel in payload["panels"]:
            if panel.get("id") in titles:
                panel["title"] = titles[panel["id"]]
        payload["description"] = (
            "SELECTED RUN. Run ID is always selected. The first screen shows saved "
            "status, domain verdicts and full identity for that run. Provider evidence "
            "and stage accounting follow below the fold. CURRENT fleet panels, First "
            "Action, and TIME RANGE history are not on Overview. run_id is HTTP "
            "context only and is never a Prometheus label."
        )
    if current_uid == "bioetl-control-plane-v1":
        from scripts.ops.observability.grafana._replay_layout import apply_replay_layout
        from scripts.ops.observability.grafana._replay_readiness_design import (
            apply_replay_readiness_design,
        )

        # Layout runs after the earlier design pass; re-apply design so 9422
        # keeps status_display (TIMEOUT/QUEUE) instead of collapsing to verdict.
        apply_replay_layout(payload)
        apply_replay_readiness_design(payload)
    from scripts.ops.observability.grafana._provider_evidence_columns import (
        apply_dq_accounting_layout,
    )

    apply_dq_accounting_layout(payload)
    scope_ids = {
        "bioetl-overview-v2": 99,
        "bioetl-control-plane-v1": 9400,
        "bioetl-dq-v2": 9400,
        "bioetl-incident-v1": 9400,
        "bioetl-run-explorer-v1": 1,
    }
    for panel in payload.get("panels", []):
        if panel.get("id") == scope_ids.get(payload.get("uid")):
            content = panel.get("options", {}).get("content", "")
            if "white-space:normal" not in content:
                content = content.replace('style="', 'style="white-space:normal;', 1)
            if "max-width:96ch" not in content:
                content = content.replace("max-width:100%", "max-width:96ch")
                content = content.replace('style="', 'style="max-width:96ch;', 1)
            panel["options"]["content"] = content
    if current_uid == "bioetl-incident-v1":
        variables = payload.setdefault("templating", {}).setdefault("list", [])
        if not any(v.get("name") == "read_latency_quantile" for v in variables):
            control = json.loads(
                (DASH_DIR / "bioetl-control-plane-v1.json").read_text(encoding="utf-8")
            )
            variables.append(
                next(
                    v
                    for v in control["templating"]["list"]
                    if v["name"] == "read_latency_quantile"
                )
            )
        for panel in _walk_panels(payload.get("panels", [])):
            for target in panel.get("targets", []):
                if isinstance(target.get("expr"), str):
                    target["expr"] = target["expr"].replace(
                        "$provider_hint", _PROVIDER_SELECTOR
                    )
    # Compact tables keep the same row height as first-window summaries.
    for panel in _walk_panels(payload.get("panels", [])):
        if panel.get("type") == "table" and (
            panel.get("gridPos", {}).get("h", 0) <= 6
            or not (
                panel.get("options", {}).get("footer", {}).get("enablePagination")
                is True
                and panel.get("fieldConfig", {})
                .get("defaults", {})
                .get("custom", {})
                .get("cellOptions", {})
                .get("wrapText")
                is True
            )
        ):
            panel.setdefault("options", {})["cellHeight"] = "sm"
    # Provider Health retirement changes the target variable ownership contract.
    pending_links = [payload]
    while pending_links:
        value = pending_links.pop()
        if isinstance(value, dict):
            url = value.get("url")
            if isinstance(url, str) and url.startswith("/d/bioetl-overview-v2/"):
                value["url"] = re.sub(
                    r"&var-(?:provider|pipeline_context|adapter)=[^&#]*", "", url
                )
                value["url"] = re.sub(
                    r"&\$\{(?:provider|pipeline_context|adapter):queryparam\}",
                    "",
                    value["url"],
                )
                if "Provider Evidence" in str(value.get("title", "")):
                    if "viewPanel=" not in value["url"]:
                        value["url"] += "&viewPanel=9480"
                    value["tooltip"] = (
                        "Saved Provider Evidence for the selected Run ID. CURRENT provider alert conditions remain in Incident Workspace and do not prove this saved verdict."
                    )
            if isinstance(value.get("url"), str) and "/d/bioetl-dq-v2/" in value["url"]:
                # Phase 4.1: DQ no longer exposes $stage — drop stale query params.
                value["url"] = (
                    value["url"]
                    .replace("&var-stage=$__all", "")
                    .replace("${stage:queryparam}&", "")
                    .replace("&${stage:queryparam}", "")
                    .replace("${stage:queryparam}", "")
                )
            pending_links.extend(value.values())
        elif isinstance(value, list):
            pending_links.extend(value)
    # Match the shared table baseline even when a specialized builder replaces defaults.
    pending = list(payload["panels"])
    while pending:
        panel = pending.pop()
        pending.extend(panel.get("panels", []))
        description = panel.get("description", "")
        if _LEGACY_HTTP_FAILURE_COPY in description:
            description = description.replace(
                _LEGACY_HTTP_FAILURE_COPY, _HTTP_FAILURE_COPY
            )
            panel["description"] = description
        # Migrate legacy Provider Health handoff copy; keep matching the old
        # phrase so reintroduced donor text is rewritten on the next render.
        if "Handoff: Provider Health" in description:
            panel["description"] = description.replace(
                "Handoff: Provider Health",
                "Handoff: CURRENT provider signals in the Fleet platform and provider "
                "signals row on this page; saved Provider Evidence is in Run Overview.",
            )
        if panel.get("type") == "table":
            panel.setdefault("fieldConfig", {}).setdefault("defaults", {}).setdefault(
                "custom", {}
            ).setdefault("minWidth", 50)
        if any(
            target.get("url", "").startswith(("/ops/", "/health/"))
            for target in panel.get("targets", [])
        ):
            http_states = HTTP_EVIDENCE_STATES
            description = panel.get("description", "").rstrip()
            if http_states not in description:
                panel["description"] = f"{description} {http_states}".strip()
    _document_required_http_evidence(payload)
    # Phase 2.5 donor–consumer budget must run after identity/layout rebuilds so
    # re-running this generator does not wipe SRS/PRR donors or markdown handoffs.
    _apply_phase25_srs_prr_budget(payload, current_uid=current_uid)
    from scripts.ops.observability.grafana._run_selection_context import (
        stamp_run_selection_context,
    )

    _migrate_grafana_schema42(payload)
    _neutralize_mapped_status_thresholds(payload)
    _remove_dead_organize_renames(payload)
    if current_uid == "bioetl-incident-v1":
        from scripts.ops.observability.grafana._empty_observation_contract import (
            apply_event_empty_copy,
            empty_state_label,
        )

        for panel in _walk_panels(payload.get("panels", [])):
            label = empty_state_label(panel.get("id", -1))
            if label and panel.get("id") in {2005, 2010}:
                panel.setdefault("fieldConfig", {}).setdefault("defaults", {})[
                    "noValue"
                ] = label
        apply_event_empty_copy(payload.get("panels", []))
    from scripts.ops.observability.grafana._table_wrapping import apply_table_wrapping

    apply_table_wrapping(payload.get("panels", []))
    if current_uid == "bioetl-incident-v1":
        from scripts.ops.observability.grafana._apply_dsa_residual import (
            apply_observability_states,
        )
        from scripts.ops.observability.grafana.apply_phase4_reflow import (
            reflow_fleet_row,
        )

        from scripts.ops.observability.grafana._incident_fleet_rows import (
            FLEET_ROW_THEMES,
        )

        apply_observability_states(payload)
        for theme in FLEET_ROW_THEMES:
            fleet = next(
                (p for p in payload["panels"] if p.get("id") == theme.row_id),
                None,
            )
            if fleet is None:
                continue
            _pack_fleet_children(fleet)
            reflow_fleet_row(fleet, description=theme.description)
    if current_uid == "bioetl-overview-v2":
        from scripts.ops.observability.grafana._overview_global_alerts import (
            embed_global_alerts,
        )

        incident = json.loads(
            (DASH_DIR / "bioetl-incident-v1.json").read_text(encoding="utf-8")
        )
        embed_global_alerts(payload, incident)
    stamp_run_selection_context(payload)
    from scripts.ops.observability.grafana._audit_presentation import (
        apply_portfolio_evidence_contract,
    )

    apply_portfolio_evidence_contract(payload)
    from scripts.ops.observability.grafana._audit_presentation import (
        stamp_audit_presentation,
    )

    stamp_audit_presentation(payload)
    from scripts.ops.observability.grafana._visual_usability import (
        apply_accessible_status_colors,
    )

    apply_accessible_status_colors(payload)
    from scripts.ops.observability.grafana._audit_presentation import (
        mark_native_snapshot_clocks,
        stamp_overview_query_diagnostics,
    )

    stamp_overview_query_diagnostics(payload)
    from scripts.ops.observability.grafana._replay_readiness_design import (
        stamp_exact_replay_queries,
    )

    stamp_exact_replay_queries(payload)
    _normalize_required_source_copy(payload)
    if current_uid == "bioetl-incident-v1":
        from scripts.ops.observability.grafana._audit_presentation import (
            align_native_incident_fold,
        )

        align_native_incident_fold(payload)
        _consolidate_incident_detail_rows(payload)
        _pack_incident_tail_rows(payload)
        payload["panels"].sort(
            key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"])
        )
    if current_uid == "bioetl-overview-v2":
        panels = payload["panels"]
        _apply_first_window_geometry(panels, _OVERVIEW_ANSWER_GEOMETRY, uid=current_uid)
        _convert_overview_canvas_to_table(payload)
        _wrap_overview_below_fold_rows(payload)
        panels.sort(key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"]))
    if current_uid in _BUS_UIDS:
        contract = yaml.safe_load(_SELECTOR_CONTRACT_PATH.read_text(encoding="utf-8"))
        secondary = set(contract["dashboard_controls"]["controls_menu"])
        for variable in payload.get("templating", {}).get("list", []):
            if variable.get("name") in secondary and variable.get("hide", 0) != 2:
                variable["hide"] = _CONTROLS_MENU
    from scripts.ops.observability.grafana._action_affordances import (
        apply_action_affordances,
    )

    apply_action_affordances(payload, dashboard_name=safe_path.name)
    if current_uid == "bioetl-incident-v1":
        from scripts.ops.observability.grafana._incident_explanations import (
            apply_global_suspect_handoffs,
        )

        apply_global_suspect_handoffs(payload)
    mark_native_snapshot_clocks(payload)
    _apply_operator_header_geometry(payload)
    _apply_v5_hero_typography(payload)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    current = safe_path.read_text(encoding="utf-8")
    if check:
        if current != serialized:
            print(f"drift {safe_path.name} current={current_uid!r}")
            return False
        print(f"ok {safe_path.name} current={current_uid!r}")
        return True
    write_path = ensure_path_within_root(safe_path, DASH_DIR)
    write_path.write_text(  # NOSONAR - write_path confined under DASH_DIR
        serialized,
        encoding="utf-8",
        newline="\n",
    )
    return True


_CP_EXACT_REPLAY_NO_VALUE: dict[int, str] = {
    9422: (_SELECT_RUN_OR_SOURCE_UNAVAILABLE),
    9423: (_SELECT_RUN_OR_SOURCE_UNAVAILABLE),
}


def _stamp_control_plane_exact_replay_no_value(panel: dict[str, Any]) -> None:
    """Keep SELECT RUN / QUERY ERROR guidance consistent across replay views."""
    panel_id = panel.get("id")
    if not isinstance(panel_id, int):
        return
    text = _CP_EXACT_REPLAY_NO_VALUE.get(panel_id)
    if text is not None:
        _set_panel_no_value(panel, text)


def _apply_phase25_srs_prr_budget(payload: dict[str, Any], *, current_uid: str) -> None:
    """Re-apply Phase 2.5 donors after nav/layout builders (idempotent)."""
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import (
        _stamp_no_runs_value_maps,
        apply_control_plane,
        apply_dq,
        apply_incident,
        apply_overview,
    )
    from scripts.ops.observability.grafana.apply_phase2_remainder import (
        _ensure_run_id_on_cp_scope_links,
        _move_data_links_to_panel_links,
        _named_f13_rule,
        _rewrite_links_in_obj,
        _walk as _walk_remainder_panels,
    )

    applicators = {
        "bioetl-overview-v2": apply_overview,
        "bioetl-dq-v2": apply_dq,
        "bioetl-incident-v1": apply_incident,
        "bioetl-control-plane-v1": apply_control_plane,
    }
    apply = applicators.get(current_uid)
    if apply is not None:
        apply(payload)
    # evidence_readability stamps SELECT RUN maps before Phase 2.5 renames
    # Processing/Overall verdict/Trust; re-apply against the donor organize titles.
    from scripts.ops.observability.grafana._evidence_readability import (
        _selection_summary,
    )

    for panel in _walk_remainder_panels(payload.get("panels", [])):
        if panel.get("title") in SELECTED_RUN_STATUS_TITLES:
            _selection_summary(panel)
    # A2 empty-catalog maps live in phase25 main(); keep them on every regenerate.
    _stamp_no_runs_value_maps(payload)
    # Phase 2 remainder link/F-13 rules must follow donors so render_nav_bus alone
    # stays the durable path (no separate remainder CLI required).
    for panel in _walk_remainder_panels(payload.get("panels", [])):
        if current_uid == "bioetl-control-plane-v1":
            _stamp_control_plane_exact_replay_no_value(panel)
        if panel.get("id") == 9400:
            _move_data_links_to_panel_links(panel)
            if current_uid == "bioetl-control-plane-v1":
                _ensure_run_id_on_cp_scope_links(panel)
    _rewrite_links_in_obj(payload)
    _named_f13_rule(payload)
    if current_uid == "bioetl-incident-v1":
        # Preserve full fleet bands and the saved-run domain table height
        # after the dashboard layout builders have run.
        from scripts.ops.observability.grafana.apply_phase4_reflow import (
            apply_incident as apply_phase4_incident_reflow,
        )

        apply_phase4_incident_reflow(payload)


def _keep_healthy_zero_threshold(panel: dict[str, Any], titles: set[str]) -> bool:
    if panel.get("title") not in titles:
        return False
    steps = (
        panel.get("fieldConfig", {})
        .get("defaults", {})
        .get("thresholds", {})
        .get("steps", [])
    )
    if steps and isinstance(steps[0], dict) and steps[0].get("value") is None:
        steps[0]["color"] = "green"
    return True


def _has_mapped_status(mappings: list[dict[str, Any]], tokens: tuple[str, ...]) -> bool:
    for mapping in mappings:
        if not isinstance(mapping, dict) or not isinstance(
            mapping.get("options"), dict
        ):
            continue
        for key, value in mapping["options"].items():
            text = value.get("text", "") if isinstance(value, dict) else value
            if any(
                token in str(candidate).upper()
                for token in tokens
                for candidate in (key, text)
            ):
                return True
    return False


def _remove_dead_organize_renames(payload: dict[str, Any]) -> None:
    """Drop rename mappings for fields the same organize transform excludes."""
    for panel in _walk_panels(payload.get("panels", [])):
        for transform in panel.get("transformations", []):
            if transform.get("id") != "organize":
                continue
            options = transform.get("options", {})
            index = options.get("indexByName")
            rename = options.get("renameByName")
            if not isinstance(index, dict) or not isinstance(rename, dict):
                continue
            options["renameByName"] = {
                field: label for field, label in rename.items() if field in index
            }


def _neutralize_mapped_status_thresholds(payload: dict[str, Any]) -> None:
    """Keep missing status values neutral when text mappings provide real colors."""
    status_tokens = ("OK", "WARN", "CRIT", "ERROR", "UNKNOWN", "INCOMPLETE")
    green_zero_panels = {
        "Monitor Runtime Error Rate",
        "Monitor Worst Stage Lag",
        "Monitor Active Blocker Count",
    }
    for panel in _walk_panels(payload.get("panels", [])):
        if panel.get("type") != "stat" or _keep_healthy_zero_threshold(
            panel, green_zero_panels
        ):
            continue
        defaults = panel.get("fieldConfig", {}).get("defaults", {})
        mapped_status = _has_mapped_status(defaults.get("mappings", []), status_tokens)
        steps = defaults.get("thresholds", {}).get("steps", [])
        if not mapped_status or not steps or not isinstance(steps[0], dict):
            continue
        if str(steps[0].get("color", "")).lower() in {"green", "#73bf69", "#56a64b"}:
            steps[0]["color"] = "gray"


def _migrate_grafana_schema42(payload: dict[str, Any]) -> None:
    """Author the pinned Grafana 12.2.5 v1 schema instead of runtime migration.

    Mirrors DashboardMigrator v33/v36 datasource refs, v41 unused time_options,
    and v42 hidden-series tooltip semantics. Static panels remain query-free.
    """
    references = {
        "Prometheus": {"type": "prometheus", "uid": "prometheus"},
        "BioETL Ops HTTP": {
            "type": "yesoreyeram-infinity-datasource",
            "uid": "bioetl-ops-http",
        },
        "-- Grafana --": {"uid": "-- Grafana --"},
        "-- Dashboard --": {"type": "datasource", "uid": "-- Dashboard --"},
        "-- Mixed --": {"type": "datasource", "uid": "-- Mixed --"},
    }
    pending: list[object] = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            datasource = value.get("datasource")
            if isinstance(datasource, str):
                if datasource not in references:
                    raise ValueError(f"Unresolved canonical datasource: {datasource}")
                value["datasource"] = dict(references[datasource])
            elif isinstance(datasource, dict) and not (
                isinstance(datasource.get("uid"), str) and datasource["uid"]
            ):
                raise ValueError(
                    "Canonical datasource reference requires an explicit UID"
                )
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    for panel in _walk_panels(payload.get("panels", [])):
        datasource = panel.get("datasource")
        for target in panel.get("targets", []):
            if target.get("datasource") is None and isinstance(datasource, dict):
                target["datasource"] = dict(datasource)
        for override in panel.get("fieldConfig", {}).get("overrides", []):
            for prop in override.get("properties", []):
                if (
                    prop.get("id") == "custom.hideFrom"
                    and prop.get("value", {}).get("viz") is True
                ):
                    prop["value"]["tooltip"] = True
    payload.setdefault("timepicker", {}).pop("time_options", None)
    payload["schemaVersion"] = 42


def main(argv: list[str] | None = None) -> int:
    from scripts.engineering.common.repo_paths import ensure_path_within_root

    _validate_action_route_uids()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero when generated navigation differs without writing files",
    )
    parser.add_argument(
        "--state-followup",
        action="store_true",
        help="Apply the state, evidence-table and navigation follow-up before rendering; combine with --check to verify without writing",
    )
    parser.add_argument(
        "--adaptive-profile",
        action="store_true",
        help="Generate or check the explicit adaptive profile from current native dashboards",
    )
    args = parser.parse_args(argv)
    if args.adaptive_profile:
        return generate_adaptive_profile(check=args.check)
    ok = True
    # Render the global-alert donor before its Overview consumer.
    for item in sorted(BUS, key=lambda item: item["uid"] != "bioetl-incident-v1"):
        uid = item["uid"]
        filename = FILE_BY_UID[uid]
        path = ensure_path_within_root(DASH_DIR / filename, DASH_DIR)
        if not path.exists():
            raise SystemExit(f"missing dashboard file: {path}")
        current_ok = apply_to_dashboard(
            path, current_uid=uid, check=args.check, state_followup=args.state_followup
        )
        ok = current_ok and ok
        if not args.check:
            print(f"updated {filename} current={item['title']!r}")
    from scripts.ops.observability.grafana.generate_prometheus_only_dashboards import (
        render_notices,
    )

    return 0 if render_notices(check=args.check) and ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
