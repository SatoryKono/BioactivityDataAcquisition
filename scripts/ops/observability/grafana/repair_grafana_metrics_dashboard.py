"""Prepare the existing plugin-owned Grafana metrics dashboard for review."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

_UID = "isFoa0z7k"
_RAW_PANEL_ID = 41
_RAW_TITLE = "HTTP status codes and raw response labels"
_METRIC = "grafana_http_request_duration_seconds_count"
_HTTP = 'job="grafana",status_code=~"[1-5][0-9][0-9]"'
_WEBSOCKET = 'job="grafana",status_code="-1",handler="/api/live/ws",method="GET"'

HTTP_CLASSES = (
    f"sum by (status_class) (label_replace(rate({_METRIC}{{{_HTTP}}}[5m]),"
    '"status_class","${1}xx","status_code","([1-5])[0-9][0-9]"))'
)
WEBSOCKET = (
    f"label_replace(sum(rate({_METRIC}{{{_WEBSOCKET}}}[5m])),"
    '"status_class","WebSocket (-1)","","")'
)
HANDLER_REQUESTS = (
    f"sort_desc(topk(8, sum by (handler) (increase("
    f'{_METRIC}{{{_HTTP},handler!=""}}[$__range]))))'
)


def repair_dashboard(source: dict[str, Any]) -> dict[str, Any]:
    """Preserve the native v1 resource envelope and change only the metrics panels."""
    metadata = source.get("metadata", {})
    annotations = metadata.get("annotations", {})
    if (
        source.get("apiVersion") != "dashboard.grafana.app/v1"
        or metadata.get("name") != _UID
        or not metadata.get("resourceVersion")
        or annotations.get("grafana.app/managedBy") != "plugin"
        or annotations.get("grafana.app/managerId") != "prometheus"
    ):
        raise ValueError(
            "Expected the current plugin/prometheus Grafana metrics resource"
        )

    dashboard = deepcopy(source)
    panels = dashboard["spec"]["panels"]
    by_id = {panel["id"]: panel for panel in panels}
    expected = {11: "timeseries", 12: "table", 15: "timeseries", 40: "stat"}
    if any(
        by_id.get(panel_id, {}).get("type") != kind
        for panel_id, kind in expected.items()
    ):
        raise ValueError("Grafana metrics panel layout has changed")

    statuses = by_id[15]
    if _RAW_PANEL_ID in by_id:
        raw = by_id[_RAW_PANEL_ID]
        if raw["title"] != _RAW_TITLE or raw["type"] != "timeseries":
            raise ValueError("Raw response-label panel ID is occupied")
    else:
        raw = deepcopy(statuses)
        raw.update(
            id=_RAW_PANEL_ID,
            title=_RAW_TITLE,
            description=(
                "Raw status_code labels for Grafana requests. The -1 label is observed "
                "on GET /api/live/ws and is outside the HTTP denominator."
            ),
            gridPos={
                "x": 0,
                "y": max(
                    panel["gridPos"]["y"] + panel["gridPos"]["h"] for panel in panels
                ),
                "w": 24,
                "h": 8,
            },
        )
        raw["fieldConfig"]["defaults"]["unit"] = "suffix: req/s"
        panels.append(raw)

    statuses.update(
        title="HTTP response classes and WebSocket",
        description=(
            "Completed HTTP codes 100–599 grouped by class. WebSocket (-1) is "
            "the live upgrade endpoint and is outside the HTTP denominator. "
            "All series show requests per second over 5 minutes. "
            "If the timeseries plugin fails to load, refresh the panel."
        ),
        targets=[
            {
                **raw["targets"][0],
                "expr": HTTP_CLASSES,
                "legendFormat": "{{status_class}}",
            },
            {
                **raw["targets"][0],
                "refId": "WS",
                "expr": WEBSOCKET,
                "legendFormat": "{{status_class}}",
            },
        ],
        links=[
            {
                "title": "Inspect raw response labels",
                "url": "/d/isFoa0z7k/grafana-metrics?viewPanel=41&${__url_time_range}",
                "targetBlank": False,
            },
        ],
    )
    group_colors = {"4xx": "#447EBC", "5xx": "#BF1B00", "WebSocket (-1)": "#AA7EEB"}
    statuses["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byName", "options": name},
            "properties": [
                {"id": "color", "value": {"fixedColor": color, "mode": "fixed"}}
            ],
        }
        for name, color in group_colors.items()
    ]
    statuses["fieldConfig"]["defaults"]["unit"] = "suffix: req/s"
    _configure_routing_groups(by_id[11])
    _configure_handler_ranking(by_id[12])
    for index, panel_id in enumerate((15, 11, 12)):
        by_id[panel_id]["gridPos"].update(x=index * 8, w=8)
    return dashboard


def _configure_routing_groups(panel: dict[str, Any]) -> None:
    """Scope the three distinct routing counters without replacing custom queries."""
    groups = {"api": "api", "proxy": "proxy", "web": "page"}
    targets = panel.get("targets", [])
    if len(targets) != len(groups) or {t.get("legendFormat") for t in targets} != set(
        groups
    ):
        raise ValueError("Grafana routing groups have changed")
    for target in targets:
        group = groups[target["legendFormat"]]
        metric = f"grafana_{group}_response_status_total"
        scoped = f'sum(irate({metric}{{job="grafana"}}[5m]))'
        if target.get("expr") not in (f"sum(irate({metric}[5m]))", scoped):
            raise ValueError("Grafana routing query has changed")
        target["expr"] = scoped
    panel["description"] = (
        'Requests per second for job="grafana". Each line sums irate over a 5-minute '
        "window for one response counter: api (API), proxy (proxy), web (page)."
    )


def _configure_handler_ranking(panel: dict[str, Any]) -> None:
    """Rank completed requests by counter increase over the selected period."""
    # The table-old migration replaces the modern field config at render time.
    for key in (
        "autoMigrateFrom",
        "columns",
        "fontSize",
        "height",
        "scroll",
        "showHeader",
        "sort",
        "styles",
        "transform",
    ):
        panel.pop(key, None)
    panel.update(
        title="Top HTTP handlers · selected period",
        description=(
            "Estimated completed requests over the selected range, excluding "
            "WebSocket upgrades. Counter increases are calculated per series "
            "before summing by handler, so instance restarts do not subtract traffic."
        ),
        targets=[
            {
                **panel["targets"][0],
                "expr": HANDLER_REQUESTS,
                "format": "table",
                "instant": True,
                "range": False,
                "legendFormat": "",
            }
        ],
        transformations=[],
        options={
            "showHeader": True,
            "sortBy": [{"displayName": "Requests", "desc": True}],
        },
        fieldConfig={
            "defaults": {"unit": "short", "decimals": 0, "noValue": "No telemetry"},
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "handler"},
                    "properties": [
                        {"id": "displayName", "value": "Handler"},
                        {"id": "custom.minWidth", "value": 165},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Value"},
                    "properties": [
                        {"id": "displayName", "value": "Requests"},
                        {"id": "custom.width", "value": 95},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Time"},
                    "properties": [{"id": "custom.hidden", "value": True}],
                },
            ],
        },
    )
