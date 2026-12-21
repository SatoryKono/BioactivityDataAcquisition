"""Canonical panel corrections from the September 2026 data/readability audit."""

from __future__ import annotations

import re
from typing import Any

from scripts.ops.observability.grafana._source_ui_states import (
    QUERY_ERROR,
    SOURCE_ERROR,
    SOURCE_FAILURE_BRIEF,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    SOURCE_UI_VALUE_MAP,
)
from scripts.ops.observability.grafana.action_target_routes import (
    OPEN_PIPELINE_DIAGNOSTICS_TITLE,
)

_HIDDEN = "custom.hidden"
_INSPECT = "custom.inspect"
_WIDTH = "custom.width"
_CELL = "custom.cellOptions"
_OVERALL_VERDICT_FIELD = "Overall verdict"


def _panels(items: list[dict[str, Any]]):
    for panel in items:
        yield panel
        yield from _panels(panel.get("panels", []))


def _override(panel: dict[str, Any], field: str, prop: str, value: Any) -> None:
    overrides: list[dict[str, Any]] = panel.setdefault("fieldConfig", {}).setdefault(
        "overrides", []
    )
    matcher = {"id": "byName", "options": field}
    entry: dict[str, Any] | None = next(
        (o for o in overrides if o.get("matcher") == matcher), None
    )
    if entry is None:
        entry = {"matcher": matcher, "properties": []}
        overrides.append(entry)
    if prop == "mappings":
        existing = [
            *panel["fieldConfig"].get("defaults", {}).get("mappings", []),
            *(
                mapping
                for other in overrides
                if other.get("matcher", {}).get("id") == "byName"
                and str(other["matcher"].get("options", "")).casefold()
                == field.casefold()
                for item in other.get("properties", [])
                if item["id"] == prop
                for mapping in item["value"]
            ),
        ]
        incoming = value[0]["options"]
        previous = {}
        for mapping in existing:
            if mapping.get("type") == "value":
                previous.update(mapping.get("options", {}))
        value = [{"type": "value", "options": {**previous, **incoming}}]
        for mapping in existing:
            if mapping.get("type") != "value" and mapping not in value:
                value.append(mapping)
    entry["properties"] = [p for p in entry["properties"] if p["id"] != prop]
    entry["properties"].append({"id": prop, "value": value})


def _guard_histogram_generation(expression: str) -> str:
    """Exclude aggregates spanning producer generations before estimating quantiles."""
    if "_created[" in expression or "_created{" in expression:
        return expression
    match = re.search(
        r"sum by \(([^)]*)\) \((?:increase|rate)\("
        r"(bioetl_\w+)_bucket(\{.*?\})?\[([^]]*)\]\)\)",
        expression,
    )
    if match is None:
        raise ValueError("Unsupported histogram aggregation: " + expression)
    labels = ", ".join(
        label.strip() for label in match[1].split(",") if label.strip() != "le"
    )
    created = f"{match[2]}_created{match[3] or ''}[{match[4]}]"
    aggregate = f"sum by ({labels})" if labels else "sum"
    reset = f"{aggregate} (changes({created}) > 0)"
    # Suppress the whole output group, not just one producer: a partial
    # histogram is not the requested aggregate and must not look complete.
    guarded = f"({match[0]} unless on ({labels}) ({reset}))"
    return expression[: match.start()] + guarded + expression[match.end() :]


_TABLE_TARGETS = {
    "bioetl-dq-v2": (9102,),
    "bioetl-overview-v2": (215, 9603),
    "bioetl-run-explorer-v1": (3010,),
    "bioetl-incident-v1": (2010, 22010),
}

_SCOPE_COPY = {
    "bioetl-runtime": (
        "SELECTED RUN. Saved pipeline evidence for this Run ID. "
        "Fleet and time-range charts are on Incident Workspace."
    ),
    "bioetl-incident-v1": (
        "SELECTED SCOPE · CURRENT: selected workflow, pipeline and run type. "
        "Run ID does not filter Scope Status. GLOBAL Ranked Suspects stay fleet-wide. "
        "Unverified signals."
    ),
}

_SOURCE_REASON_TO_UI = {
    "deadline_exceeded": SOURCE_TIMEOUT,
    "capacity_exhausted": SOURCE_QUEUE,
    "shutting_down": SOURCE_QUEUE,
    "catalog_unavailable": SOURCE_ERROR,
    "request_failed": SOURCE_ERROR,
    "evidence_read_failed": SOURCE_ERROR,
    QUERY_ERROR: SOURCE_ERROR,
}


def _source_ui_map_entry(label: str) -> dict[str, str]:
    """Reuse the shared F-03 value-map entry for a source UI label."""
    return dict(SOURCE_UI_VALUE_MAP[label])


_SOURCE_UI_ERROR_MAPPINGS = [
    {
        "type": "value",
        "options": {
            **{
                reason: _source_ui_map_entry(label)
                for reason, label in _SOURCE_REASON_TO_UI.items()
            },
            SOURCE_TIMEOUT: _source_ui_map_entry(SOURCE_TIMEOUT),
            SOURCE_QUEUE: _source_ui_map_entry(SOURCE_QUEUE),
            SOURCE_ERROR: _source_ui_map_entry(SOURCE_ERROR),
            "retention_plan_read_error": {
                "text": "UNAVAILABLE — retention plan read error",
                "color": "text",
            },
            "lineage_source_read_error": {
                "text": "UNAVAILABLE — lineage source read error",
                "color": "text",
            },
            "trust_evidence_read_error": {
                "text": "UNAVAILABLE — trust evidence read error",
                "color": "text",
            },
            "manifest_parse_error": {
                "text": "UNAVAILABLE — manifest parse error",
                "color": "text",
            },
            "run_ledger_parse_error": {
                "text": "UNAVAILABLE — run ledger parse error",
                "color": "text",
            },
            "checkpoint_parse_error": {
                "text": "UNAVAILABLE — checkpoint parse error",
                "color": "text",
            },
            "checkpoint_scope_manifest_parse_error": {
                "text": "UNAVAILABLE — checkpoint scope parse error",
                "color": "text",
            },
        },
    }
]


def _correct_action_panel_dq(action_panel: dict[str, Any]) -> None:
    _override(action_panel, "reason", "links", [])
    _override(action_panel, "severity", "links", [])
    _override(action_panel, "severity", _WIDTH, 90)
    _override(action_panel, "Action", _WIDTH, 125)
    runbook = {
        "title": "DQ reason-rules runbook",
        "url": "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/05-operations/runbooks/observability-checklist.md",
        "targetBlank": True,
    }
    if runbook not in action_panel.setdefault("links", []):
        action_panel["links"].append(runbook)


def _correct_action_panel(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    action_panel_id = {"bioetl-overview-v2": 215, "bioetl-dq-v2": 9102}.get(uid)
    if action_panel_id not in panels:
        return
    action_panel = panels[action_panel_id]
    pipeline_field = "Pipeline" if uid == "bioetl-overview-v2" else "pipeline"
    for transform in action_panel.get("transformations", []):
        if transform["id"] == "organize":
            options = transform["options"]
            options.setdefault("excludeByName", {}).update(
                pipeline=False, run_type=False, action_dashboard_uid=False
            )
            options.get("renameByName", {}).pop("run_type", None)
    for field in ("run_type", "action_dashboard_uid"):
        _override(action_panel, field, _HIDDEN, True)
    if pipeline_field == "pipeline":
        _override(action_panel, "pipeline", _HIDDEN, True)
    _override(action_panel, "action_target", _INSPECT, False)
    _override(
        action_panel,
        "action_target",
        "links",
        [
            {
                "title": "Open routed diagnostics",
                "url": "/d/${__data.fields.action_dashboard_uid}/?${workflow:queryparam}"
                + "&${__data.fields.action_scope:raw}&${run_type:queryparam}"
                + "&${run_id:queryparam}&${__url_time_range}",
                "targetBlank": False,
            }
        ],
    )
    if uid == "bioetl-dq-v2":
        _correct_action_panel_dq(action_panel)


def _correct_timeseries_legend(panel: dict[str, Any]) -> None:
    legend = panel.get("options", {}).get("legend", {})
    if not (
        panel.get("type") == "timeseries"
        and "sum" in legend.get("calcs", [])
        and any(
            re.search(r"\b(?:rate|increase)\(", target.get("expr", ""))
            for target in panel.get("targets", [])
        )
    ):
        return
    # Adjacent increase/rate samples overlap. Their sum varies with the
    # evaluation step and is not the number of events in the time range.
    legend["calcs"] = list(
        dict.fromkeys(
            "lastNotNull" if calc == "sum" else calc for calc in legend["calcs"]
        )
    )
    explanation = (
        " Rolling-window samples overlap; legend Last is the last observed "
        "window, not an event total for the selected time range."
    )
    if "Rolling-window samples overlap" not in panel.get("description", ""):
        panel["description"] = panel.get("description", "") + explanation


def _correct_stat_unknown_color(panel: dict[str, Any]) -> None:
    if not (
        panel.get("type") == "stat"
        and panel.get("options", {}).get("colorMode") == "value"
    ):
        return
    for mapping in panel.get("fieldConfig", {}).get("defaults", {}).get("mappings", []):
        for value in mapping.get("options", {}).values():
            if isinstance(value, dict) and value.get("text") in {
                "UNKNOWN",
                "INCOMPLETE",
            }:
                if mapping.get("type") == "special" and value.get("color") in {
                    "gray",
                }:
                    continue
                value["color"] = "text"


def _correct_deadline_reason_mappings(panel: dict[str, Any]) -> None:
    if not (
        any(
            "/ops/control-plane/" in target.get("url", "")
            for target in panel.get("targets", [])
        )
        and panel.get("type") == "table"
    ):
        return
    for field in ("reason", "Reason"):
        _override(panel, field, "mappings", _SOURCE_UI_ERROR_MAPPINGS)


def _annotate_histogram_panel(panel: dict[str, Any], target: dict[str, Any]) -> None:
    target["expr"] = _guard_histogram_generation(target["expr"])
    explanation = (
        " Histogram generation guard: windows with a changed producer "
        "creation timestamp are omitted for the whole aggregate. "
        "A repeated batch snapshot is not a continuous counter; "
        "narrow the window to one stable generation. "
        "Omitted values do not mean zero latency."
    )
    if "Histogram generation guard:" not in panel.get("description", ""):
        panel["description"] = panel.get("description", "") + explanation
    if not target["expr"].endswith(" >= 0"):
        target["expr"] = f"({target['expr']}) >= 0"
    defaults = panel.setdefault("fieldConfig", {}).setdefault("defaults", {})
    if not defaults.get("noValue", "").startswith("No GLOBAL"):
        defaults["noValue"] = "NO OBSERVATIONS — no usable histogram increments"
    defaults.setdefault("custom", {})["showPoints"] = "always"


def _guard_panel_histograms(panel: dict[str, Any]) -> None:
    for target in panel.get("targets", []):
        if "expr" not in target:
            continue
        expression = target.get("expr", "")
        target["expr"] = (
            re.sub(
                r"((?:rate|increase)\([^\[\]]*)\[\$__interval\]",
                r"\1[$__rate_interval]",
                expression,
            )
            if expression
            else expression
        )
        if re.match(r"^\(*histogram_quantile\(", target["expr"]):
            _annotate_histogram_panel(panel, target)


def _apply_per_panel_corrections(panels: dict[int, dict[str, Any]]) -> None:
    for panel in panels.values():
        _correct_timeseries_legend(panel)
        _correct_stat_unknown_color(panel)
        _correct_deadline_reason_mappings(panel)
        _guard_panel_histograms(panel)


def _stamp_scope_copy(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid not in _SCOPE_COPY:
        return
    panels[9400]["options"]["content"] = (
        '<div style="padding:4px 10px;border-left:4px solid #6b7280;'
        'font-size:16px;line-height:1.2;white-space:normal;overflow-wrap:anywhere;max-width:96ch">'
        + _SCOPE_COPY[uid]
        + "</div>"
    )


def _correct_incident(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-incident-v1":
        return
    _correct_incident_stat_thresholds(panels)
    _correct_incident_table_no_value(panels)
    _correct_incident_table_widths(panels)
    for panel_id in (4, 5, 6, 130):
        coverage = next(
            (
                override
                for override in panels[panel_id]["fieldConfig"]["overrides"]
                if override["matcher"] == {"id": "byName", "options": "Coverage"}
            ),
            None,
        )
        if coverage is None:
            continue
        for prop in coverage["properties"]:
            if prop["id"] != "mappings":
                continue
            for mapping in prop["value"]:
                for value in mapping.get("options", {}).values():
                    if isinstance(value, dict) and value.get("text") in {
                        "INCOMPLETE",
                        "UNKNOWN",
                    }:
                        value["color"] = "text"
    # An old zero in a range must not outlive the trusted CURRENT status.
    for target in panels.get(16, {}).get("targets", []):
        target["instant"] = True
        target.pop("range", None)
    status = panels.get(9401)
    if isinstance(status, dict):
        _ensure_open_run_overview_link(status)


_INCIDENT_GREEN_STAT_TITLES = {
    "Monitor Runtime Error Rate",
    "Monitor Worst Stage Lag",
    "Monitor Active Blocker Count",
    "Monitor Manifest (30m)",
    "Monitor Ledger (30m)",
}


def _correct_incident_stat_thresholds(panels: dict[int, dict[str, Any]]) -> None:
    for panel in panels.values():
        if panel.get("title") not in _INCIDENT_GREEN_STAT_TITLES:
            continue
        steps = (
            panel.get("fieldConfig", {})
            .get("defaults", {})
            .get("thresholds", {})
            .get("steps", [])
        )
        if steps and steps[0].get("value") is None:
            steps[0]["color"] = "green"


def _correct_incident_table_no_value(panels: dict[int, dict[str, Any]]) -> None:
    for panel in panels.values():
        if panel.get("type") != "table":
            continue
        defaults = panel.setdefault("fieldConfig", {}).setdefault("defaults", {})
        if "EMPTY DOMAIN" in defaults.get("noValue", ""):
            # Grafana applies noValue to missing cells inside non-empty rows too.
            defaults["noValue"] = "UNKNOWN"


def _correct_incident_table_widths(panels: dict[int, dict[str, Any]]) -> None:
    for panel_id in (2005, 22005):
        for field in ("instance", "job"):
            _override(panels[panel_id], field, "noValue", "NOT PROVIDED")
        for field, width in (
            ("severity", 85),
            ("alertstate", 95),
            ("instance", 145),
            ("job", 185),
        ):
            _override(panels[panel_id], field, _WIDTH, width)


def _ensure_open_run_overview_link(status: dict[str, Any]) -> None:
    diagnostics_url = (
        "/d/bioetl-overview-v2/3-run-overview?${workflow:queryparam}"
        "&${pipeline:queryparam}&${run_type:queryparam}"
        "&${run_id:queryparam}&${__url_time_range}"
    )
    links = [
        link
        for link in status.get("links") or []
        if not (
            isinstance(link, dict)
            and (
                link.get("url") == diagnostics_url
                or link.get("title") == "Open Run Overview"
            )
        )
    ]
    links.append(
        {
            "title": "Open Run Overview",
            "url": diagnostics_url,
            "includeVars": False,
            "targetBlank": False,
        }
    )
    status["links"] = links


def _correct_provider_fleet_panel(
    panel: dict[str, Any], panel_id: int, fleet: str, empty: str
) -> None:
    for item in panel["fieldConfig"]["overrides"]:
        item["properties"] = [
            prop for prop in item["properties"] if prop["id"] != _WIDTH
        ]
    status_field = "Severity" if panel_id == 9102 else "Status"
    _override(panel, status_field, _WIDTH, 130)
    expr = f"{fleet} >= 1"
    if panel_id == 9102:
        expr = f"topk(4, {expr})"
    expr = f'label_replace(({expr}), "provider_target", "$1", "provider", "(.*)")'
    panel["targets"][0]["expr"] = f"({expr}) or {empty}"
    _override(
        panel,
        status_field,
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    "-1": {"text": "VALID EMPTY", "color": "text"},
                    "1": {"text": "WARN", "color": "orange"},
                    "2": {"text": "CRIT", "color": "red"},
                    "3": {"text": "UNKNOWN", "color": "gray"},
                },
            }
        ],
    )
    _override(panel, "provider_target", _HIDDEN, True)
    _override(
        panel,
        "Provider",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    "VALID EMPTY - fleet observed, no non-OK providers": {
                        "text": "No non-OK providers"
                    }
                },
            }
        ],
    )
    for link in panel["fieldConfig"].get("defaults", {}).get("links", []):
        link["url"] = link.get("url", "").replace(
            "${__data.fields.provider:percentencode}",
            "${__data.fields.provider_target:percentencode}",
        )
    panel["description"] = (
        "GLOBAL · Current fleet, independent of the selected Provider. "
        "VALID EMPTY requires every observed "
        "provider to have health evidence and current status OK. Missing coverage "
        "remains UNKNOWN; query failure is not a healthy empty fleet."
    )


def _correct_provider_cause_panel(panel: dict[str, Any]) -> None:
    for field in ("cause", "Cause"):
        _override(
            panel,
            field,
            "mappings",
            [
                {
                    "type": "value",
                    "options": {
                        "VALID EMPTY - FLEET coverage proven, no active provider causes": {
                            "text": "VALID EMPTY - no active causes"
                        },
                        "UNKNOWN - FLEET cause coverage unproven, restore provider telemetry": {
                            "text": "UNKNOWN - restore telemetry"
                        },
                    },
                }
            ],
        )
    # The synthetic verdict is a presence marker, not an event count.
    _override(panel, "Value", _HIDDEN, True)


def _correct_provider(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-provider-health-v2":
        return
    answer = panels.get(9461)
    if isinstance(answer, dict):
        runtime_link = {
            "title": OPEN_PIPELINE_DIAGNOSTICS_TITLE,
            "url": "/d/bioetl-overview-v2/3-run-overview?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&var-stage=$__all&${__url_time_range}",
            "targetBlank": False,
            "includeVars": False,
        }
        for links in (
            answer.setdefault("links", []),
            answer.setdefault("options", {}).setdefault("dataLinks", []),
        ):
            if not any(
                str(link.get("url", "")).startswith("/d/bioetl-runtime/")
                for link in links
                if isinstance(link, dict)
            ):
                links.append(dict(runtime_link))
    if 9401 not in panels or 9101 not in panels or 9107 not in panels:
        return
    # Sparse real counter observations (including a single zero) need a
    # marker; a line alone renders an indistinguishable empty chart.
    panels[32]["fieldConfig"]["defaults"]["custom"]["showPoints"] = "always"
    panels[32]["options"]["legend"].update(showLegend=True, displayMode="list")
    _override(
        panels[9101],
        "provider",
        _CELL,
        {"type": "auto", "wrapText": False},
    )
    for field in ("reason", "Reason", "Source state"):
        _override(
            panels[9107],
            field,
            _CELL,
            {"type": "auto", "wrapText": False},
        )
    _override(
        panels[9107],
        "reason",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    "observed_health_status": {"text": "Observed"},
                    "invalid_health_timestamp": {"text": "Bad time"},
                    "missing_health_status": {"text": "Missing"},
                },
            }
        ],
    )
    _override(panels[9107], "Provider", _WIDTH, 95)
    _override(panels[9107], "Source state", _WIDTH, 105)
    _override(panels[9107], "Status", _WIDTH, 100)
    panels[9401]["targets"] = [
        {
            "expr": 'count(bioetl_pstatus{provider=~"$provider"} == 0)',
            "legendFormat": "OK",
            "instant": True,
            "refId": "A",
        },
        {
            "expr": 'count(bioetl_pstatus{provider=~"$provider"} == 1)',
            "legendFormat": "WARN",
            "instant": True,
            "refId": "B",
        },
        {
            "expr": 'count(bioetl_pstatus{provider=~"$provider"} == 2)',
            "legendFormat": "CRIT",
            "instant": True,
            "refId": "C",
        },
        {
            "expr": 'count(bioetl_pstatus{provider=~"$provider"} == 3)',
            "legendFormat": "UNKNOWN",
            "instant": True,
            "refId": "D",
        },
    ]
    panels[9401]["fieldConfig"]["defaults"]["mappings"] = []
    panels[9401]["title"] = "Monitor Provider Status"
    panels[9401]["fieldConfig"]["defaults"]["noValue"] = "TELEMETRY MISSING"
    panels[9401]["description"] = (
        "CURRENT · выбранный провайдер, не история Run ID. "
        "Run ID — контекст навигации. "
        "UNKNOWN: нет или недостоверно наблюдение (в том числе invalid_health_timestamp). "
        f"TELEMETRY MISSING: нет серии. {QUERY_ERROR}: сбой запроса. "
        "Если провайдер не определён — выберите его. "
        "All — общий текущий статус; одна серия не означает полноту всего набора."
    )
    fleet = "max by (provider) (bioetl_provider_current_status)"
    health = "max by (provider) (bioetl_provider_health_status)"
    coverage = (
        f"((count({fleet}) > 0) * 0 + 1)"
        f" * absent({fleet} != 0)"
        f" * absent({fleet} unless on(provider) {health})"
    )
    empty = f'label_replace((({coverage}) * 0 - 1), "provider", "VALID EMPTY - fleet observed, no non-OK providers", "", "")'
    empty = f'label_replace({empty}, "provider_target", "$$__all", "", "")'
    for panel_id in (9102, 9112):
        _correct_provider_fleet_panel(panels[panel_id], panel_id, fleet, empty)
    for panel_id in (9103, 9113):
        _correct_provider_cause_panel(panels[panel_id])


def _correct_control_plane(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-control-plane-v1":
        return
    retention = panels[9416]
    # B repeated the full retention/hash verification only to rename a header.
    # Keep the evidence rows from A; their statuses already convey the result.
    retention["targets"] = [
        target for target in retention["targets"] if target.get("refId") != "B"
    ]
    retention["transformations"] = [
        transform
        for transform in retention.get("transformations", [])
        if not (
            transform.get("id") == "configFromData"
            and transform.get("options", {}).get("configRefId") == "B"
        )
    ]
    for item in retention["fieldConfig"]["overrides"]:
        if item["matcher"].get("options") in ("Check", "Status"):
            item["properties"] = [p for p in item["properties"] if p["id"] != _WIDTH]
    _override(retention, "check", _WIDTH, 125)
    _override(retention, "status", _WIDTH, 110)
    for field in ("check", "Check", "reason", "Reason"):
        _override(
            retention,
            field,
            _CELL,
            {"type": "auto", "wrapText": False},
        )
    for field in ("reason", "Reason"):
        _override(
            retention,
            field,
            "mappings",
            [
                {
                    "type": "value",
                    "options": {
                        "snapshot_evidence_not_required": {"text": "Not required"},
                    },
                }
            ],
        )
    _override(
        retention,
        "check",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    "required_evidence": {"text": "Evidence"},
                    "retention_policy": {"text": "Policy"},
                },
            }
        ],
    )
    for field in ("status", "Status"):
        _override(
            retention,
            field,
            "mappings",
            [
                {
                    "type": "value",
                    "options": {
                        "OK": {"text": "OK", "color": "green"},
                        "WARN": {"text": "WARN", "color": "orange"},
                        "WARNING": {"text": "WARN", "color": "orange"},
                        "ERROR": {"text": "ERROR", "color": "red"},
                        "UNKNOWN": {"text": "UNKNOWN", "color": "text"},
                        "INCOMPLETE": {"text": "INCOMPLETE", "color": "text"},
                    },
                }
            ],
        )
    if 892 in panels:
        panels[892]["description"] = (
            "CURRENT · Last checkpoint age, informational only; age does not change readiness. "
            "Missing evidence remains UNKNOWN. Pipeline-scoped, independent of Run ID."
        )
    for panel_id in (3, 104, 120, 101, 102, 103, 4, 137):
        panel = panels.get(panel_id)
        if panel is None:
            continue
        if "UNKNOWN" not in panel.get("description", ""):
            panel["description"] = panel.get("description", "") + (
                " Missing counter evidence is UNKNOWN; measured zero means no observed events."
            )
    if 5 in panels:
        panels[5]["description"] = (
            "TIME RANGE · Checkpoint compatibility decisions by outcome. "
            "An absent series is TELEMETRY MISSING and remains UNKNOWN. "
            "Run Type does not affect this panel."
        )


def _compact_table_base(uid: str, panel_id: int, panel: dict[str, Any]) -> None:
    custom = (
        panel.setdefault("fieldConfig", {})
        .setdefault("defaults", {})
        .setdefault("custom", {})
    )
    custom.setdefault("cellOptions", {"type": "auto"})["wrapText"] = False
    custom["wrapText"] = False
    panel.setdefault("options", {})["cellHeight"] = (
        "sm" if uid == "bioetl-incident-v1" and panel_id == 2010 else "lg"
    )
    for transform in panel.get("transformations", []):
        if transform.get("id") == "organize":
            transform.setdefault("options", {}).setdefault("excludeByName", {}).update(
                {"__name__": True, "job": True}
            )
            transform["options"]["excludeByName"]["action_dashboard_uid"] = False
    # Hide routing metadata visually while retaining it for data links.
    _override(panel, "action_dashboard_uid", _HIDDEN, True)
    # Reserve only compact categorical fields; explanations share free width.
    for item in panel.get("fieldConfig", {}).get("overrides", []):
        item["properties"] = [
            prop
            for prop in item["properties"]
            if prop["id"] not in {_WIDTH, "custom.minWidth"}
        ]
    widths = (
        (("Pipeline", 140),)
        if uid == "bioetl-overview-v2" and panel_id == 215
        else (("Status", 90), ("Severity", 90), ("Pipeline", 140))
    )
    for field, width in widths:
        _override(panel, field, _WIDTH, width)


def _correct_incident_table(panel: dict[str, Any], panel_id: int) -> None:
    # Keep the summary readable; duplicated/raw details remain in 22010.
    if panel_id == 2010:
        for field in ("Details", "Domain"):
            _override(panel, field, _HIDDEN, True)
    for field, width in (
        ("Rank", 50),
        ("Severity", 85),
        ("Confidence", 125),
        ("Action", 90),
    ):
        _override(panel, field, _WIDTH, width)
    if panel_id != 22010:
        return
    _override(panel, "Domain", _WIDTH, 100)
    # Grafana's linked-cell renderer forces ellipsis; keep the
    # dedicated Action link and render evidence as wrapping text.
    for field in ("Object", "Signal"):
        _override(panel, field, "links", [])
    for field in ("Object", "Signal", "Details"):
        _override(panel, field, "custom.wrapText", True)
        _override(panel, field, _CELL, {"type": "auto", "wrapText": True})


def _correct_run_explorer_index_compact(panel: dict[str, Any]) -> None:
    # The ten-run index stays compact; cell inspection exposes full IDs.
    custom = panel["fieldConfig"]["defaults"]["custom"]
    custom["wrapText"] = False
    custom["cellOptions"]["wrapText"] = False
    _override(panel, "selected", _WIDTH, 28)
    _override(panel, "Started", _WIDTH, 145)
    _override(
        panel,
        "Status",
        "mappings",
        [
            {
                "type": "value",
                "options": {"unfinished": {"text": "unfinished", "color": "gray"}},
            }
        ],
    )


def _correct_overview_action_table(
    panel: dict[str, Any], panels: dict[int, dict[str, Any]]
) -> None:
    panel["gridPos"]["h"] = 6
    panels[9603]["gridPos"].update(y=11, h=6)
    _override(panel, "Priority", _WIDTH, 90)
    _override(panel, "Action", _WIDTH, 125)
    _override(
        panel,
        "action_target",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    key: {"text": "Diagnostics", "color": "text"}
                    for key in ("runtime", "workflow")
                },
            }
        ],
    )
    _override(
        panel,
        "action_reason",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    f"{key}_evidence_missing": {"text": f"{label}: evidence missing"}
                    for key, label in (
                        ("control_plane", "Control Plane"),
                        ("runtime", "Runtime"),
                        ("gold", "Gold"),
                        ("dq", "DQ"),
                        ("provider", "Provider"),
                        ("workflow", "Workflow"),
                    )
                },
            }
        ],
    )


def _apply_table_uid_extras(
    uid: str, panel_id: int, panel: dict[str, Any], panels: dict[int, dict[str, Any]]
) -> None:
    if uid == "bioetl-incident-v1" and panel_id in (2010, 22010):
        _correct_incident_table(panel, panel_id)
    if uid == "bioetl-overview-v2" and panel_id == 9603:
        _override(panel, "Status", _WIDTH, 130)
    if uid == "bioetl-run-explorer-v1" and panel_id == 3010:
        _correct_run_explorer_index_compact(panel)
    if uid == "bioetl-overview-v2" and panel_id == 215:
        _correct_overview_action_table(panel, panels)


def _apply_table_targets(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    for panel_id in _TABLE_TARGETS.get(uid, ()):
        panel = panels.get(panel_id)
        if panel is None or panel.get("type") != "table":
            continue
        _compact_table_base(uid, panel_id, panel)
        _apply_table_uid_extras(uid, panel_id, panel, panels)
        panel["options"]["cellHeight"] = "sm"


def _organize_trust_reasons(trust: dict[str, Any]) -> None:
    for transform in trust.get("transformations", []):
        if transform.get("id") == "organize":
            options = transform["options"]
            options.setdefault("excludeByName", {})["reasons_display"] = True
            options["renameByName"].pop("reasons_display", None)
            options["renameByName"]["reasons_count"] = "Reason count"
            options["renameByName"]["processing_status"] = "Processing result"
            options["renameByName"]["trust_status"] = "Saved trust verdict"
            options["renameByName"]["evidence_observed_at"] = "Assessed at"
            options["renameByName"]["trust_reasons_action"] = "Action"
            options["indexByName"]["reasons_count"] = 2
            options["indexByName"]["trust_reasons_action"] = 4


def _organize_trust_details(details: dict[str, Any]) -> None:
    for transform in details.get("transformations", []):
        options = transform["options"]
        if transform["id"] == "filterFieldsByName":
            options["include"]["names"] = [
                {"reason": "reason_display", "verdict": "display_verdict"}.get(
                    name, name
                )
                for name in options["include"]["names"]
            ]
        elif transform["id"] == "organize":
            options["indexByName"]["reason_display"] = options["indexByName"].pop(
                "reason", 2
            )
            options["renameByName"].pop("reason", None)
            options["renameByName"]["reason_display"] = "Reason"
            options["indexByName"]["display_verdict"] = options["indexByName"].pop(
                "verdict", 1
            )
            options["renameByName"].pop("verdict", None)
            options["renameByName"]["display_verdict"] = "Status"


def _correct_control_plane_trust(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-control-plane-v1" or 9418 not in panels:
        return
    trust = panels[9418]
    trust["fieldConfig"]["defaults"]["custom"]["cellOptions"] = {
        "type": "auto",
        "wrapText": False,
    }
    _organize_trust_reasons(trust)
    _override(trust, "reasons_text", _HIDDEN, False)
    _override(trust, "reasons_text", "displayName", "Reasons")
    for field, width in (
        ("Processing result", 110),
        ("Saved trust verdict", 110),
        ("Reason count", 70),
    ):
        _override(trust, field, _WIDTH, width)
    for item in trust["fieldConfig"]["overrides"]:
        if item["matcher"].get("options") in {"Observed", "Assessed at"}:
            item["properties"] = [p for p in item["properties"] if p["id"] != _WIDTH]
    _override(trust, "Reason count", _CELL, {"type": "auto"})
    _override(trust, "Reason count", _HIDDEN, False)
    _override(trust, "Reason count", "noValue", "—")
    _override(trust, "Reason count", "links", [])
    _override(
        trust,
        "Reason count",
        "mappings",
        [{"type": "value", "options": {"0": {"text": "no"}}}],
    )
    _override(trust, "Action", "noValue", "")
    _override(
        trust,
        "Action",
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
    if 9451 in panels:
        details = panels[9451]
        _organize_trust_details(details)
        _override(details, "Reason", _CELL, {"type": "auto", "wrapText": True})
        _override(details, "Reason", _INSPECT, True)


def _dedupe_width_overrides(panels: dict[int, dict[str, Any]]) -> None:
    # A display-name alias must not reserve the same column's width twice.
    for panel in panels.values():
        width_fields = set()
        for override in panel.get("fieldConfig", {}).get("overrides", []):
            matcher = override.get("matcher", {})
            if matcher.get("id") != "byName":
                continue
            field = str(matcher.get("options", "")).casefold()
            properties = override.get("properties", [])
            if any(prop["id"] == _WIDTH for prop in properties):
                if field in width_fields:
                    override["properties"] = [
                        prop for prop in properties if prop["id"] != _WIDTH
                    ]
                width_fields.add(field)


def _correct_runtime_evidence_actions(panels: dict[int, dict[str, Any]]) -> None:
    """Explain saved evidence without changing its verdict or raw report."""
    if 9451 in panels:
        reasons = {
            "execution_success": "Processing completed",
            "standalone_pipeline": "Standalone pipeline; no workflow applies",
            "run_dq_threshold_evaluation": "Saved data-quality threshold evaluation",
            "run_preflight_provider_observation": "Saved provider preflight check",
            "run_gold_schema_validation": "Saved Gold schema validation",
        }
        _override(
            panels[9451],
            "Reason",
            "mappings",
            [
                {
                    "type": "value",
                    "options": {
                        code: {"text": label} for code, label in reasons.items()
                    },
                }
            ],
        )
    if 9403 in panels:
        panels[9403]["fieldConfig"]["defaults"]["links"] = [
            {
                "title": "Open saved run report",
                "url": (
                    "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/"
                    "pipeline-run-report-artifact?pipeline=${selected_pipeline:percentencode}"
                    "&run_id=${selected_run_id:percentencode}&format=pipeline_run_report_json"
                ),
                "targetBlank": True,
            }
        ]


def _correct_runtime(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-runtime":
        return
    _correct_runtime_evidence_actions(panels)
    if 9998 in panels:
        # Reserve room for long verdicts; evidence uses the remaining panel width.
        _override(panels[9998], "Result", _WIDTH, 125)
        _override(panels[9998], "Status", _WIDTH, 125)


_BRONZE_PERCENTAGE_DISPLAY = "% of Bronze"
_PROCESSED_RECORDS_NOVALUE = (
    "SELECT RUN — no exact Run ID selected. Choose this run in Run Explorer."
)
_PROCESSED_RECORDS_DESCRIPTION = (
    "SELECTED RUN · Saved accounting. In is the saved stage input. Out and losses "
    "are record counts from the ledger outcomes. Percentages use the Bronze output "
    "as denominator. N/A means the Bronze count is zero or the outcome does not "
    "apply. UNKNOWN means the value was not recorded. PARTIAL / QUERY ERROR "
    "means evidence could not be read. Open recorded losses for "
    "filtered, deduplicated and skipped records. Open stage details for the saved report. "
    "Empty is a coverage gap: required saved evidence is missing, not a pass. "
    + SOURCE_FAILURE_BRIEF
)

_DQ_STAGE_SPECS = (
    "[{'key':'01 Bronze','stage':'bronze','out':'01 bronze_records'},"
    "{'key':'02 Silver','stage':'silver','out':'02 silver_valid_records',"
    "'quarantined':'04 silver_quarantined_records','filtered':'03 silver_filtered_out_records',"
    "'deduplicated':'06 silver_deduplicated_records','skipped':'05 silver_skipped_records'},"
    "{'key':'03 Gold','stage':'gold','out':'07 gold_written_records',"
    "'excluded':'08 gold_excluded_by_contract_records',"
    "'quarantined':'09 gold_quarantined_records',"
    "'deduplicated':'11 gold_deduplicated_records','skipped':'10 gold_skipped_records'}]"
)
_DQ_STAGE_BALANCE = (
    "($rows := rows; $failed := status = 'unavailable'; "
    "$reason := $exists(reason) ? reason : ''; "
    "$reasonText := $reason = 'deadline_exceeded' ? 'SOURCE TIMEOUT' : "
    "($reason = 'capacity_exhausted' ? 'SOURCE QUEUE' : 'SOURCE ERROR'); "
    "$source := silver_deduplicated_source; $estimate := silver_deduplicated_estimate; "
    "$inputs := $type(stage_inputs) = 'array' ? stage_inputs : []; "
    "$input := function($stage) { ($n := $inputs[stage_id=$stage][0].records_in; "
    "$type($n) = 'number' ? $string($n) : 'UNKNOWN · PARTIAL') }; "
    "$cell := function($key,$field) { ($row := $rows[parameter=$key][0]; "
    "$v := $exists($row) ? $lookup($row,$field) : null; "
    "$exists($key) ? ($exists($v) and $v != null and $v != '' ? "
    "$trim($string($v)) : 'UNKNOWN') : 'N/A') }; "
    "$bronze := $cell('01 bronze_records','value'); "
    f"$stages := {_DQ_STAGE_SPECS}; "
    "selection = 'required' ? [] : [$map($stages, function($s) { "
    "{'parameter':$s.key,'count in':$failed ? 'UNKNOWN' : $input($s.stage),"
    "'value':$failed ? $reasonText : $cell($s.out,'value'),"
    "'excluded':$failed ? $reasonText : $cell($s.excluded,'value'),"
    "'quarantined':$failed ? $reasonText : $cell($s.quarantined,'value'),"
    "'losses':$failed ? 'UNKNOWN' : "
    "$cell($s.excluded,'value') & ' / ' & $cell($s.quarantined,'value'),"
    "'filtered':$failed ? $reasonText : $cell($s.filtered,'value'),"
    "'deduplicated':$failed ? $reasonText : $cell($s.deduplicated,'value'),"
    "'skipped':$failed ? $reasonText : $cell($s.skipped,'value'),"
    "'percentage':$failed ? 'UNKNOWN' : $bronze = '0' ? 'N/A' : "
    "($bronze = 'UNKNOWN' ? 'UNKNOWN' : $cell($s.out,'percentage'))}"
    " })])"
)
_DQ_ACCOUNTING_INPUTS = (
    "(verdict in ['SELECT RUN', 'NO RUNS', 'QUERY ERROR'] ? [] : ("
    "$f := $exists(quality_evidence.funnel) ? quality_evidence.funnel : []; "
    f"$stages := {_DQ_STAGE_SPECS}; "
    "[$map($stages, function($s) { "
    "($stage := $s.stage; "
    "{'parameter': $s.key, 'count in': $f[stage_id=$stage][0].records_in}) "
    "})[$type(`count in`) = 'number']]))"
)


def _dq_processed_records(panel: dict[str, Any]) -> None:
    """Read inputs and outcomes for one exact selection in a single frame."""
    target = panel["targets"][0]
    target.update(
        parser="backend",
        root_selector=_DQ_STAGE_BALANCE,
        url=(
            "/ops/observability/processed-records"
            "?pipeline=${pipeline:percentencode}&run_type=${run_type:csv}"
            "&run_id=${run_id:percentencode}&workflow=${workflow:csv}"
            "&require_exact_run=1&view=balance"
        ),
    )
    target.pop("uql", None)
    panel["targets"] = [target]
    columns = {
        "parameter": "Stage",
        "count in": "In (records)",
        "value": "Out (records)",
        "losses": "Excluded / Quarantined",
        "percentage": _BRONZE_PERCENTAGE_DISPLAY,
    }
    panel["transformations"] = [
        {
            "id": "organize",
            "options": {
                "excludeByName": dict.fromkeys(
                    (
                        "Time",
                        "excluded",
                        "quarantined",
                        "filtered",
                        "deduplicated",
                        "skipped",
                    ),
                    True,
                ),
                "indexByName": {name: index for index, name in enumerate(columns)},
                "renameByName": columns,
            },
        },
        {"id": "limit", "options": {"limitField": 3}},
    ]
    defaults = panel["fieldConfig"]["defaults"]
    defaults["custom"].update(
        align="right",
        cellOptions={"type": "auto", "wrapText": False},
        wrapText=False,
    )
    defaults["noValue"] = _PROCESSED_RECORDS_NOVALUE
    panel["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byName", "options": "Stage"},
            "properties": [
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "value",
                            "options": {
                                "01 Bronze": {"text": "Bronze"},
                                "02 Silver": {"text": "Silver"},
                                "03 Gold": {"text": "Gold"},
                            },
                        }
                    ],
                },
                {"id": "custom.align", "value": "left"},
            ],
        },
        {
            "matcher": {
                "id": "byRegexp",
                "options": "^(In|Out|Excluded|Quarantined|%)",
            },
            "properties": [{"id": "noValue", "value": "UNKNOWN"}],
        },
    ]
    panel["options"]["footer"]["enablePagination"] = False
    panel["options"]["sortBy"] = [{"desc": False, "displayName": "Stage"}]
    panel["options"]["cellHeight"] = "sm"
    panel["description"] = _PROCESSED_RECORDS_DESCRIPTION


def _correct_dq(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid == "bioetl-dq-v2" and 9403 in panels:
        _dq_processed_records(panels[9403])
        summary = panels[9406]
        summary["gridPos"].update(x=0, y=5, w=24, h=5)
        panels[9402]["gridPos"].update(x=0, y=10, w=14, h=8)
        if 9450 in panels:
            panels[9450]["gridPos"].update(x=0, y=18, w=24, h=1)
        summary["transformations"] = [
            {"id": "limit", "options": {"limitField": 1}},
            {
                "id": "filterFieldsByName",
                "options": {"include": {"names": ["verdict"]}},
            },
            {
                "id": "organize",
                "options": {"renameByName": {"verdict": _OVERALL_VERDICT_FIELD}},
            },
        ]
        summary["options"]["cellHeight"] = "sm"
        summary["fieldConfig"]["defaults"].setdefault("custom", {}).update(
            wrapText=False, inspect=True
        )
        for field in ("execution_state", _OVERALL_VERDICT_FIELD, "Trust", "Reason"):
            _override(summary, field, "custom.wrapText", False)
            _override(summary, field, _CELL, {"type": "auto", "wrapText": False})
    if uid != "bioetl-dq-v2" or 155 not in panels:
        return
    panels[10]["fieldConfig"]["defaults"]["noValue"] = (
        "No anomaly samples in range; telemetry may be absent"
    )
    soft = 'sum by (pipeline) (increase(bioetl_dq_soft_threshold_exceeded_total{pipeline=~"$pipeline"}[$__rate_interval]))'
    hard = 'sum by (pipeline) (increase(bioetl_dq_validation_failures_total{pipeline=~"$pipeline", severity="hard_fail"}[$__rate_interval]))'
    panels[155]["targets"][0]["expr"] = (
        f"round(sum({soft}) + sum({hard})) unless "
        f"(count({soft} unless on(pipeline) {hard}) or "
        f"count({hard} unless on(pipeline) {soft}))"
    )
    panels[155]["description"] = (
        "TIME RANGE · Total soft plus hard threshold events requires observations "
        "for both counters for every observed pipeline. A missing branch leaves the total UNKNOWN, not zero. "
        "Inspect each counter when coverage is incomplete; resets use increase."
        " Tooltip and inspection expose full series labels; full identifiers remain available."
    )


def _correct_overview(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-overview-v2":
        return
    provider_check = panels.get(9481)
    if provider_check is not None:
        defaults = provider_check.setdefault("fieldConfig", {}).setdefault(
            "defaults", {}
        )
        mappings = defaults.setdefault("mappings", [])
        value_mapping = next(
            (mapping for mapping in mappings if mapping.get("type") == "value"),
            None,
        )
        if value_mapping is None:
            value_mapping = {"type": "value", "options": {}}
            mappings.append(value_mapping)
        value_mapping.setdefault("options", {})[QUERY_ERROR] = {
            "text": QUERY_ERROR,
            "color": "red",
        }
        thresholds = defaults.setdefault("thresholds", {}).setdefault("steps", [])
        if thresholds:
            thresholds[0]["color"] = "gray"
    if 215 in panels:
        _override(panels[215], "Action", _WIDTH, 150)


def _correct_run_explorer(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    if uid != "bioetl-run-explorer-v1" or 3010 not in panels:
        return
    _override(
        panels[3010],
        "Pipeline",
        _CELL,
        {"type": "auto", "wrapText": False},
    )
    # Processing replaced Status; Severity is not a field in this table.
    # Keep presentation on the visible field, without reserving phantom widths.
    overrides = panels[3010]["fieldConfig"]["overrides"]
    status = next(
        (item for item in overrides if item["matcher"].get("options") == "Status"),
        None,
    )
    if status is not None:
        for prop in status["properties"]:
            _override(panels[3010], "Processing", prop["id"], prop["value"])
    overrides[:] = [
        item
        for item in overrides
        if item["matcher"].get("options") not in ("Status", "Severity")
    ]
    panels[3010]["options"].setdefault("footer", {}).update(
        enablePagination=False, countRows=False
    )
    _override(panels[3010], "Report", _WIDTH, 110)
    _override(panels[3010], "Replay readiness", _WIDTH, 50)
    _override(
        panels[3010],
        "Replay readiness",
        "links",
        [
            {
                "title": "Open 1. Trust",
                "url": "/d/bioetl-control-plane-v1/2-replay-readiness?var-workflow=${__data.fields.workflow_scope:percentencode}&var-pipeline=${__data.fields.Pipeline:percentencode}&var-run_type=${__data.fields.run_type:percentencode}&var-run_id=${__data.fields.run_id:percentencode}&${__url_time_range}",
                "includeVars": False,
            }
        ],
    )
    _override(
        panels[3010],
        "Workflow",
        _CELL,
        {"type": "auto", "wrapText": False},
    )
    _override(
        panels[3010],
        "Workflow",
        "mappings",
        [
            {
                "type": "value",
                "options": {"— (no workflow data)": {"text": "No workflow"}},
            }
        ],
    )


def _include_action_scope(routed_panel: dict[str, Any]) -> None:
    for transform in routed_panel.get("transformations", []):
        options = transform.get("options", {})
        if transform["id"] == "organize":
            options.setdefault("excludeByName", {})["action_scope"] = False
        elif transform["id"] == "filterFieldsByName":
            names = options.get("include", {}).get("names", [])
            if names and "action_scope" not in names:
                names.append("action_scope")


def _correct_routed_action_scope(uid: str, panels: dict[int, dict[str, Any]]) -> None:
    routed_panel_id = {
        "bioetl-overview-v2": 215,
        "bioetl-dq-v2": 9102,
    }.get(uid)
    if routed_panel_id not in panels:
        return
    routed_panel = panels[routed_panel_id]
    _include_action_scope(routed_panel)
    _override(routed_panel, "action_scope", _HIDDEN, True)


def apply_corrections(payload: dict[str, Any]) -> None:
    """Apply idempotent source-level corrections before dashboard serialization."""
    uid: str = payload.get("uid") or ""
    panels = {p["id"]: p for p in _panels(payload.get("panels", []))}
    _correct_action_panel(uid, panels)
    _apply_per_panel_corrections(panels)
    _stamp_scope_copy(uid, panels)
    _correct_incident(uid, panels)
    _correct_provider(uid, panels)
    _correct_control_plane(uid, panels)
    _apply_table_targets(uid, panels)
    _correct_control_plane_trust(uid, panels)
    _dedupe_width_overrides(panels)
    _correct_runtime(uid, panels)
    _correct_dq(uid, panels)
    _correct_overview(uid, panels)
    _correct_run_explorer(uid, panels)
    _correct_routed_action_scope(uid, panels)
