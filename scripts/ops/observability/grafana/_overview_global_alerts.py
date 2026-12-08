"""Embed Incident Workspace's global alert donor independently of saved runs."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from scripts.ops.observability.grafana.dashboard_context_links import (
    GRAFANA_ALL,
    DashboardContext,
    build_handoff_url,
)

from scripts.ops.observability.grafana._incident_alert_history import (
    _ALERT_TABLE_DESCRIPTION,
)

_INCIDENT_URL = build_handoff_url(
    "bioetl-incident-v1",
    context=DashboardContext(GRAFANA_ALL, GRAFANA_ALL, GRAFANA_ALL, "-"),
    template=False,
    extras={"viewPanel": "22005"},
)

# F-05/F-07: fleet/saved-run note stays visible on the nav-bus chrome (id=1000).
# A separate text panel at h=1 needed a min_height allowlist (tech-debt growth,
# forbidden). Subtitle shares the chip flex-wrap flow (same 9.5rem basis — not
# flex-basis 100%, which forced a third row after chip wrap and overflowed
# h=2 / 68px). Overview nav grows to h=3 so two chip rows + subtitle fit;
# domains keep F-30 h∈[7,8] with table_h=7 and first-window ≤18.
OVERVIEW_ALERT_SUBTITLE_ID = 1001  # legacy id; panel is removed on rebuild
OVERVIEW_NAV_HEIGHT = 3
OVERVIEW_ALERT_SUBTITLE_TEXT = "Saved run and fleet status differ."
_OVERVIEW_ALERT_GUIDANCE = (
    "Saved run outcome and current pipeline health are separate; "
    "review global alerts below."
)
OVERVIEW_ALERT_SUBTITLE_HTML = (
    f'<div class="bioetl-nav-subtitle" style="flex:1 1 9.5rem;min-width:0;'
    f"font-size:16px;line-height:18px;overflow-wrap:anywhere;white-space:normal;"
    f'max-width:96ch;text-align:left;align-self:center">'
    f"{OVERVIEW_ALERT_SUBTITLE_TEXT}</div>"
)
_PREVIOUS_SUBTITLE_HTML = OVERVIEW_ALERT_SUBTITLE_HTML.replace(
    OVERVIEW_ALERT_SUBTITLE_TEXT, _OVERVIEW_ALERT_GUIDANCE
)
_LEGACY_SUBTITLE_HTML = (
    '<div class="bioetl-nav-subtitle" style="font-size:16px;line-height:18px;'
    f'overflow-wrap:anywhere;white-space:normal;max-width:96ch">'
    f"{_OVERVIEW_ALERT_GUIDANCE}</div>"
)
_STALE_FULL_WIDTH_SUBTITLE_HTML = (
    f'<div class="bioetl-nav-subtitle" style="flex:1 1 100%;font-size:16px;'
    f"line-height:18px;overflow-wrap:anywhere;white-space:normal;"
    f'max-width:96ch;text-align:left">'
    f"{_OVERVIEW_ALERT_GUIDANCE}</div>",
    f'<div class="bioetl-nav-subtitle" style="flex:1 1 100%;font-size:14px;'
    f"line-height:16px;overflow-wrap:anywhere;white-space:normal;"
    f'max-width:96ch;text-align:left">'
    f"{_OVERVIEW_ALERT_GUIDANCE}</div>",
)


def _apply_overview_alert_handoff(panel: dict[str, Any]) -> None:
    """Use the dashboard handoff; the Incident donor retains runbook actions."""
    panel["links"] = [
        {
            "title": "Open Incident Workspace (all global alerts)",
            "url": _INCIDENT_URL,
            "includeVars": False,
            "targetBlank": False,
        }
    ]
    config = panel["fieldConfig"]
    config["defaults"]["links"] = []
    for override in config["overrides"]:
        for prop in override["properties"]:
            if prop["id"] == "links":
                prop["value"] = []
            if (
                prop["id"] == "custom.cellOptions"
                and prop["value"].get("type") == "color-background"
            ):
                prop["value"]["type"] = "color-text"


def _reserve_alert_band(panels: list[dict[str, Any]], bottom: int) -> None:
    """Translate lower saved-run evidence past the alert band as one block."""
    lower = [panel for panel in panels if panel["gridPos"]["y"] >= 18]
    if not lower:
        return
    delta = max(0, bottom - min(panel["gridPos"]["y"] for panel in lower))
    while lower:
        panel = lower.pop()
        panel["gridPos"]["y"] += delta
        lower.extend(panel.get("panels", []))


def _ensure_alert_subtitle(panels: list[dict[str, Any]]) -> None:
    """Keep the fleet/saved-run note on the nav-bus chrome (no extra text panel)."""
    navigation = next(panel for panel in panels if panel["id"] == 1000)
    content = str(navigation.get("options", {}).get("content", ""))
    for stale in (
        OVERVIEW_ALERT_SUBTITLE_HTML,
        _PREVIOUS_SUBTITLE_HTML,
        _LEGACY_SUBTITLE_HTML,
        *_STALE_FULL_WIDTH_SUBTITLE_HTML,
        f'<div style="font-size:16px;line-height:18px">{_OVERVIEW_ALERT_GUIDANCE}</div>',
    ):
        content = content.replace(stale, "")
    description = str(navigation.get("description", ""))
    if _OVERVIEW_ALERT_GUIDANCE not in description:
        navigation["description"] = f"{description} {_OVERVIEW_ALERT_GUIDANCE}".strip()
    # Drop the legacy dedicated subtitle panel (T-07 h=1 / allowlist debt).
    panels[:] = [
        panel for panel in panels if panel.get("id") != OVERVIEW_ALERT_SUBTITLE_ID
    ]
    if "</div>" in content:
        # Flex child with the same basis as chips so wrap can share a row;
        # Overview nav is h=3 so chip wrap + subtitle stay inside the panel.
        head, _, tail = content.rpartition("</div>")
        navigation["options"]["content"] = (
            f"{head}{OVERVIEW_ALERT_SUBTITLE_HTML}</div>{tail}"
        )
    else:
        navigation["options"]["content"] = content + OVERVIEW_ALERT_SUBTITLE_HTML
    grid = navigation.setdefault("gridPos", {"x": 0, "y": 0, "w": 24})
    grid["h"] = OVERVIEW_NAV_HEIGHT
    grid.setdefault("x", 0)
    grid.setdefault("y", 0)
    grid.setdefault("w", 24)


def embed_global_alerts(overview: dict[str, Any], incident: dict[str, Any]) -> None:
    """Embed one complete global alert list after selected-run layout builders.

    The paginated list retains every alert. Its Incident handoff exposes the
    full diagnostic view; another identical query in a collapsed row would
    duplicate both the evidence and its evaluation. Translate lower local
    blocks together. No selected-run datasource participates in this query.
    """
    donors = {panel["id"]: panel for panel in incident["panels"]}
    summary = deepcopy(donors[2005])
    panels = overview["panels"]
    _ensure_alert_subtitle(panels)
    panels[:] = [panel for panel in panels if panel["id"] not in {2005, 32005}]
    summary["gridPos"] = {"x": 0, "y": 18, "w": 24, "h": 7}
    # This existing recording rule evaluates the Incident donor expression.
    # Reuse its samples instead of recomputing the long expression on first load.
    target = summary["targets"][0]
    target["expr"] = "topk(2, bioetl_incident_global_alerts)"
    summary["targets"] = [target]
    summary["options"]["enablePagination"] = True
    summary["options"]["footer"]["enablePagination"] = True
    summary["description"] = summary["description"].removesuffix(
        _ALERT_TABLE_DESCRIPTION
    )
    current = summary["options"].get("bioetlCurrentPresentation")
    if current:
        current["description"] = current["description"].removesuffix(
            _ALERT_TABLE_DESCRIPTION
        )
    summary["transformations"] = [
        {
            "id": "sortBy",
            "options": {"fields": {}, "sort": [{"field": "Value", "desc": True}]},
        },
        {
            "id": "organize",
            "options": {
                "excludeByName": dict.fromkeys(
                    (
                        "Time",
                        "Value",
                        "__name__",
                        "alert_runbook",
                        "pipeline_context",
                        "owner",
                        "next_step",
                    ),
                    True,
                ),
                "indexByName": {
                    name: index
                    for index, name in enumerate(
                        ("severity", "alertname", "pipeline", "provider", "alertstate")
                    )
                },
            },
        },
    ]
    config = summary["fieldConfig"]
    config["defaults"]["custom"].pop("hidden", None)
    config["overrides"] = [
        override
        for override in config["overrides"]
        if override["matcher"].get("options")
        not in {
            "history_key",
            "alert_clock_key",
            "scope_object",
            "Since",
        }
    ]
    for override in config["overrides"]:
        if override["matcher"].get("options") in {
            "severity",
            "alertname",
            "alertstate",
        }:
            override["properties"] = [
                prop for prop in override["properties"] if prop["id"] != "custom.hidden"
            ]
    _apply_overview_alert_handoff(summary)
    summary["description"] += (
        " Fleet alert urgency is independent of the saved run verdict. "
        "Summary shows up to two highest-priority alerts; open Incident "
        "Workspace or Browse Global Alerts for all rows."
    )
    _reserve_alert_band(panels, bottom=25)
    panels.append(summary)
    panels.sort(key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"]))
    overview["description"] = (
        "SELECTED RUN · Saved status, domain verdicts and identity assess only "
        "the selected Run ID. GLOBAL / CURRENT · Fleet alerts are independent "
        "of Run ID, Pipeline, Provider and Workflow, including without a selected "
        "run. Open Incident Workspace for triage. Missing saved evidence remains "
        "UNKNOWN; global alerts never overwrite the saved run verdict."
    )
    scope = next(panel for panel in panels if panel["id"] == 99)
    if scope["type"] == "text":
        scope["options"]["content"] = scope["options"]["content"].replace(
            "This page assesses that run only.",
            "Saved evidence assesses that run only; GLOBAL alerts below assess the fleet.",
        )


def build_fleet_alert_card():
    """Count active alerts, allowing empty zero only with an observed healthy Prometheus scrape; zero never certifies pipeline health."""
    targets = []
    for ref, state in (("A", "firing"), ("B", "pending")):
        targets.append(
            {
                "refId": ref,
                "instant": True,
                "format": "time_series",
                "legendFormat": state.upper(),
                "expr": f'((count(ALERTS{{alertname=~"BioETL.*",alertstate="{state}"}}) or (max(up{{job="prometheus"}} == 1) * 0)) and on() (max(up{{job="prometheus"}}) == 1))',
                "datasource": {"type": "prometheus", "uid": "prometheus"},
            }
        )
    health = {
        "id": 9605,
        "type": "stat",
        "title": "Review Fleet Alerts · Global Now",
        "gridPos": {"x": 11, "y": 3, "w": 13, "h": 3},
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": targets,
        "transformations": [],
        "description": "GLOBAL / CURRENT · Counts of BioETL FIRING and PENDING alerts, independent of Selected Run and all selectors. FIRING has satisfied the rule's for duration; PENDING has not. A saved SUCCESS/OK never clears these counts. A valid zero means no active alerts, not verified pipeline health. Missing Prometheus scrape or request failure is UNKNOWN/source unavailable. Zero fallback is valid only for this active-alert count, guarded by up{job=prometheus}=1. Refreshes every 30s.",
        "fieldConfig": {
            "defaults": {
                "unit": "short",
                "decimals": 0,
                "noValue": "UNKNOWN",
                "mappings": [
                    {
                        "type": "special",
                        "options": {
                            "match": "null",
                            "result": {"text": "UNKNOWN", "color": "gray"},
                        },
                    }
                ],
                "color": {"mode": "thresholds"},
                "thresholds": {
                    "mode": "absolute",
                    "steps": [
                        {"color": "text", "value": None},
                        {"color": "orange", "value": 1},
                    ],
                },
            },
            "overrides": [],
        },
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "textMode": "value_and_name",
            "orientation": "horizontal",
            "text": {"valueSize": 24, "titleSize": 14},
            "reduceOptions": {"calcs": ["last"], "fields": "", "values": False},
        },
        "links": [
            {
                "title": "Inspect current alert evidence",
                "url": "/d/bioetl-overview-v2/3-run-overview?viewPanel=2005"
                "&${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
                "&${run_id:queryparam}&${__url_time_range}",
                "includeVars": False,
                "targetBlank": False,
            }
        ],
    }
    return health
