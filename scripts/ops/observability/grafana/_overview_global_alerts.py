"""Embed Incident Workspace's global alert donor independently of saved runs."""

from __future__ import annotations

import re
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

OVERVIEW_ALERT_SUBTITLE_ID = 1001  # legacy id; panel is removed on rebuild
OVERVIEW_ALERT_TABLE_TITLE = "Monitor Global Alert Snapshot"
OVERVIEW_NAV_HEIGHT = 2  # Unified Top Command Rail v4: panel 1000 is h=2
_OVERVIEW_ALERT_GUIDANCE = (
    "Choose a Run ID to inspect its saved assessment. "
    "Fleet alerts have their own time and scope."
)
_LEGACY_ALERT_GUIDANCE = (
    "Saved run outcome and current pipeline health are separate; "
    "review global alerts below."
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


def _reserve_alert_band(panels: list[dict[str, Any]], top: int, bottom: int) -> None:
    """Translate lower saved-run evidence past the alert band as one block."""
    lower = [panel for panel in panels if panel["gridPos"]["y"] >= top]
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
    options = navigation["options"]
    options["content"] = re.sub(
        r'<div class="bioetl-nav-subtitle"[^>]*>[^<]*</div>',
        "",
        str(options.get("content", "")),
    )
    description = str(navigation.get("description", ""))
    description = description.replace(_LEGACY_ALERT_GUIDANCE, "").strip()
    if _OVERVIEW_ALERT_GUIDANCE not in description:
        description = f"{description} {_OVERVIEW_ALERT_GUIDANCE}".strip()
    navigation["description"] = description
    panels[:] = [
        panel for panel in panels if panel.get("id") != OVERVIEW_ALERT_SUBTITLE_ID
    ]
    grid = navigation.setdefault("gridPos", {"x": 0, "y": 0, "w": 24})
    grid["h"] = OVERVIEW_NAV_HEIGHT
    grid.setdefault("x", 0)
    grid.setdefault("y", 0)
    grid.setdefault("w", 24)


def _prepare_alert_host(
    panels: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, int]:
    """Strip previous alert tables and compute target y inside row 9510 or root."""
    panels[:] = [panel for panel in panels if panel["id"] not in {2005, 32005}]
    fleet_row = next(
        (
            panel
            for panel in panels
            if panel.get("id") == 9510 and isinstance(panel.get("panels"), list)
        ),
        None,
    )
    if fleet_row is None:
        alert_top = max(
            panel["gridPos"]["y"] + panel["gridPos"]["h"]
            for panel in panels
            if panel["id"] in {9300, 9605, 9606}
        )
        return None, alert_top
    children = [
        panel for panel in fleet_row["panels"] if panel.get("id") not in {2005, 32005}
    ]
    fleet_row["panels"] = children
    alert_top = max(
        (
            panel["gridPos"]["y"] + panel["gridPos"]["h"]
            for panel in children
            if panel.get("id") in {9605, 9606}
        ),
        default=int(fleet_row["gridPos"]["y"]) + 1,
    )
    return fleet_row, alert_top


def _mount_alert_summary(
    panels: list[dict[str, Any]],
    fleet_row: dict[str, Any] | None,
    summary: dict[str, Any],
    alert_top: int,
) -> None:
    """Attach panel 2005 inside collapsed row 9510 or reserve root band."""
    if fleet_row is not None:
        fleet_row["panels"].append(summary)
        fleet_row["panels"].sort(
            key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"])
        )
        return
    _reserve_alert_band(
        panels, top=alert_top, bottom=alert_top + summary["gridPos"]["h"]
    )
    panels.append(summary)
    panels.sort(key=lambda panel: (panel["gridPos"]["y"], panel["gridPos"]["x"]))


def embed_global_alerts(overview: dict[str, Any], incident: dict[str, Any]) -> None:
    """Embed one complete global alert list after selected-run layout builders.

    The paginated list retains every alert. Its Incident handoff exposes the
    full diagnostic view; another identical query in a collapsed row would
    duplicate both the evidence and its evaluation. Translate lower local
    blocks together. No selected-run datasource participates in this query.
    """
    donors = {panel["id"]: panel for panel in incident["panels"]}
    summary = deepcopy(donors[2005])
    # Fleet-wide unique panel titles (#14306): Incident owns the global alert
    # surface; the Overview copy is the embedded fleet snapshot.
    summary["title"] = OVERVIEW_ALERT_TABLE_TITLE
    panels = overview["panels"]
    _ensure_alert_subtitle(panels)
    fleet_row, alert_top = _prepare_alert_host(panels)
    summary["gridPos"] = {"x": 0, "y": alert_top, "w": 24, "h": 7}
    # This existing recording rule evaluates the Incident donor expression.
    # Reuse its samples instead of recomputing the long expression on first load.
    target = summary["targets"][0]
    target["expr"] = "bioetl_incident_global_alerts"
    summary["targets"] = [target]
    summary["options"]["enablePagination"] = True
    summary["options"]["footer"]["enablePagination"] = True
    summary["description"] = summary["description"].removesuffix(
        _ALERT_TABLE_DESCRIPTION
    )
    current = summary["options"].get("bioetlCurrentPresentation")
    if current:
        current["title"] = OVERVIEW_ALERT_TABLE_TITLE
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
                        "history_key",
                        "stage",
                        "invariant",
                        "event_type",
                        "operation",
                        "replay_capability",
                        "strict_requirement",
                        "status",
                        "drift_type",
                        "layer",
                        "ref_type",
                        "store",
                        "metric",
                        "anomaly_type",
                        "table",
                        "adapter",
                        "rule_group",
                        "workflow",
                        "reason",
                        "service",
                        "container",
                        "name",
                    ),
                    True,
                ),
                "indexByName": {
                    name: index
                    for index, name in enumerate(
                        (
                            "severity",
                            "alertname",
                            "pipeline",
                            "provider",
                            "alertstate",
                            "run_type",
                            "entity",
                        )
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
    _mount_alert_summary(panels, fleet_row, summary, alert_top)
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
    """Keep observed lower bounds distinct from verified fleet totals."""
    targets = []
    for ref, state in (("A", "firing"), ("B", "pending")):
        targets.append(
            {
                "refId": ref,
                "instant": True,
                "format": "time_series",
                "legendFormat": state.upper() + " · {{coverage}}",
                # Ignore stale recordings even inside Prometheus's lookback window.
                "expr": (
                    f'(bioetl_fleet_alerts{{alertstate="{state}"}} and '
                    "(time() - timestamp(bioetl_fleet_alerts) < 45)) "
                    'or on() label_replace(vector(-1), "coverage", "unverified", "", "")'
                ),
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
        "description": (
            "GLOBAL / CURRENT · BioETL FIRING and PENDING counts ignore all run selectors. "
            "A verified zero requires a fresh Prometheus scrape and successful recent "
            "evaluations of all alert groups. INCOMPLETE counts are observed lower bounds. "
            "Missing evidence is UNKNOWN. Open Incident Workspace for triage."
        ),
        "fieldConfig": {
            "defaults": {
                "unit": "short",
                "decimals": 0,
                "noValue": "UNKNOWN",
                "mappings": [
                    {
                        "type": "value",
                        "options": {"-1": {"text": "UNKNOWN", "color": "text"}},
                    },
                    {
                        "type": "special",
                        "options": {
                            "match": "null",
                            "result": {"text": "UNKNOWN", "color": "gray"},
                        },
                    },
                ],
                "color": {"mode": "thresholds"},
                "thresholds": {
                    "mode": "absolute",
                    "steps": [
                        {"color": "text", "value": None},
                        {"color": "dark-orange", "value": 1},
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
