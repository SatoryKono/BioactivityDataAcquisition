"""Keep Overview fleet counts and leave the alert list on Incident Workspace."""

from __future__ import annotations

import re
from typing import Any

from scripts.ops.observability.grafana.dashboard_context_links import (
    GRAFANA_ALL,
    DashboardContext,
    build_handoff_url,
)

_INCIDENT_URL = build_handoff_url(
    "bioetl-incident-v1",
    context=DashboardContext(GRAFANA_ALL, GRAFANA_ALL, GRAFANA_ALL, "-"),
    template=False,
    extras={"viewPanel": "22005"},
)

OVERVIEW_ALERT_SUBTITLE_ID = 1001  # legacy id; panel is removed on rebuild
OVERVIEW_NAV_HEIGHT = 2  # Unified Top Command Rail v4: panel 1000 is h=2
_OVERVIEW_ALERT_GUIDANCE = (
    "Choose a Run ID to inspect its saved assessment. "
    "Fleet alerts have their own time and scope."
)
_LEGACY_ALERT_GUIDANCE = (
    "Saved run outcome and current pipeline health are separate; "
    "review global alerts below."
)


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


def _strip_overview_alert_copy(panels: list[dict[str, Any]]) -> None:
    """Remove a previously embedded Overview copy of the Incident alert table."""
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
        return
    fleet_row["panels"] = [
        panel for panel in fleet_row["panels"] if panel.get("id") not in {2005, 32005}
    ]


def embed_global_alerts(overview: dict[str, Any], incident: dict[str, Any]) -> None:
    """Keep fleet counts on Overview and leave the alert list on Incident.

    Owner exemption for PA-64 / GRAFANA-LAY-001: do not copy Incident panel
    ``2005`` onto Overview. Strip any previously embedded ``2005`` or ``32005``.
    ``22005`` stays on Incident Workspace.
    """
    del incident
    panels = overview["panels"]
    _ensure_alert_subtitle(panels)
    _strip_overview_alert_copy(panels)
    overview["description"] = (
        "SELECTED RUN · Saved status, domain verdicts and identity assess only "
        "the selected Run ID. GLOBAL / CURRENT · Fleet alert counts are independent "
        "of Run ID, Pipeline, Provider and Workflow, including without a selected "
        "run. Open Incident Workspace for the complete alert list and triage. "
        "Missing saved evidence remains UNKNOWN; global alerts never overwrite "
        "the saved run verdict."
    )
    scope = next((panel for panel in panels if panel["id"] == 99), None)
    if scope is not None and scope.get("type") == "text":
        scope["options"]["content"] = (
            scope["options"]["content"]
            .replace(
                "Saved evidence assesses that run only; GLOBAL alerts below assess the fleet.",
                "Saved evidence assesses that run only; fleet alert counts are independent.",
            )
            .replace(
                "This page assesses that run only.",
                "Saved evidence assesses that run only; fleet alert counts are independent.",
            )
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
                "url": _INCIDENT_URL,
                "includeVars": False,
                "targetBlank": False,
            }
        ],
    }
    return health
