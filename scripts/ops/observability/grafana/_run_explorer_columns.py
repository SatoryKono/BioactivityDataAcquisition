"""Canonical Run Explorer fields, compact view, and dashboard display names."""

from __future__ import annotations

from typing import Any

from copy import deepcopy
from html import escape
from pathlib import Path

import yaml

from scripts.ops.observability.grafana.dashboard_context_links import (
    DASHBOARD_TITLES,
    RUN_EXPLORER_RESET_URL,
    build_handoff_url,
)

TITLES = {
    **DASHBOARD_TITLES,
    "bioetl-runtime": "Pipeline Diagnostics",
    "bioetl-provider-health-v2": "Provider Health",
}
_REPLAY_READINESS = "Replay Readiness"
_DATA_QUALITY = "Data Quality"
_CELL_OPTIONS_ID = "custom.cellOptions"
_RENAMES = {
    "1. Trust": _REPLAY_READINESS,
    "2. Overview": "Run Overview",
    "3. Pipeline Diagnostics": "Pipeline Diagnostics",
    "4. Provider Health": "Provider Health",
    "5. Data Quality": _DATA_QUALITY,
}
_QUERY_ERROR = "QUERY ERROR"
# DASH-COLOR-002: state colors are named Grafana theme tokens, so the same
# status keeps its hue in Dark and Light instead of a frozen literal.
_COLORS = {
    "OK": "green",
    "WARN": "orange",
    "ERROR": "red",
    "INCOMPLETE": "text",
    "IN PROGRESS": "blue",
    "N/A": "gray",
    _QUERY_ERROR: "red",
    "success": "green",
    "failed": "red",
    "fail": "red",
    "partial": "yellow",
    "running": "blue",
    "unfinished": "orange",
    "shutdown": "yellow",
    "dry_run": "purple",
    "unknown": "text",
    "TREE_MISSING": "red",
    "LAYOUT_UNHEALTHY": "red",
    "IDENTITY_UNHEALTHY": "red",
    "REPORT IDENTITY MISMATCH": "red",
    "UNSUPPORTED REPORT SCHEMA": "red",
    "REPORT INVALID": "red",
}
_RUN_ID_LABEL = "Run ID"
_STARTED_LABEL = "Started (browser time)"
_COLUMNS = {
    "workflow_id": ("Workflow", None, 80),
    "pipeline_label": ("Pipeline", None, 151),
    "provider": ("Provider", 60, 50),
    # Full UUID stays in the hidden identity field and Inspect; keep the preview bounded.
    "run_label": (_RUN_ID_LABEL, 96, 50),
    "started_at": (_STARTED_LABEL, None, 134),
    "duration_display": ("Duration", 70, 50),
    "status": ("Overview", 98, 95),
    "saved_evidence_status": ("Saved Evidence", None, 80),
    "data_quality_status": (_DATA_QUALITY, None, 80),
    "replay_readiness_status": (_REPLAY_READINESS, 88, 80),
}
_CONTEXT = "var-workflow=${__data.fields.workflow_scope:percentencode}&var-pipeline=${__data.fields.pipeline:percentencode}&var-run_type=${__data.fields.run_type:percentencode}&var-run_id=${__data.fields.run_id:percentencode}&${__url_time_range}"
_SELECT_RUN_URL = (
    "/d/bioetl-run-explorer-v1/1-run-explorer?" + _CONTEXT + "&var-lookup_run_id="
)
_OPS_HTTP = "BioETL Ops HTTP"
_NO_RUNS_LABEL = "NO RUNS"
_FILTER_ROOT = (
    "$exists(items) and $count(items) = 0 ? "
    f'[{{"text":"{_NO_RUNS_LABEL}","value":"-"}}] : items'
)


def apply_overall_verdict(payload: dict) -> None:
    """Keep the headline and status table bound to the same saved assessment."""
    if payload.get("uid") != "bioetl-overview-v2":
        return
    panels = payload["panels"]
    source = next(p for p in panels if p["id"] == 9603)
    next(p for p in panels if p["id"] == 99)["gridPos"].update(w=source["gridPos"]["x"])
    panel = {
        "id": 9604,
        "type": "stat",
        "title": "Review Overall Verdict",
        "description": (
            "SELECTED RUN · Saved overall verdict for the selected "
            f"{_RUN_ID_LABEL}, identical to Review Selected Run Status. "
            "This verdict does not authorize replay. Missing evidence remains "
            "UNKNOWN; request errors remain errors."
        ),
        "gridPos": {
            "x": source["gridPos"]["x"],
            "y": 2,
            "w": source["gridPos"]["w"],
            "h": 3,
        },
        "datasource": deepcopy(source["datasource"]),
        "targets": deepcopy(source["targets"]),
        "transformations": [
            {"id": "limit", "options": {"limitField": 1}},
            {
                "id": "filterFieldsByName",
                "options": {"include": {"names": ["run_verdict"]}},
            },
        ],
        "fieldConfig": {
            "defaults": {
                "unit": "none",
                "noValue": "UNKNOWN",
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            value: {
                                "text": (
                                    "SOURCE ERROR" if value == _QUERY_ERROR else value
                                ),
                                "color": color,
                            }
                            for value, color in {
                                "OK": "green",
                                "WARN": "orange",
                                "ERROR": "red",
                                "INCOMPLETE": "text",
                                "UNKNOWN": "gray",
                                "N/A": "gray",
                                _QUERY_ERROR: "red",
                                "SOURCE TIMEOUT": "orange",
                                "SOURCE QUEUE": "orange",
                                "SOURCE ERROR": "red",
                                "SELECT RUN": "gray",
                                _NO_RUNS_LABEL: "gray",
                            }.items()
                        },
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
                    "steps": [{"color": "green", "value": None}],
                },
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {
                "values": False,
                "calcs": ["lastNotNull"],
                "fields": "/.*/",
            },
            "orientation": "auto",
            "textMode": "value",
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "center",
        },
        "links": [
            {
                "title": "Open Run Domains",
                "url": build_handoff_url(
                    "bioetl-overview-v2", extras={"viewPanel": "9002"}
                ),
                "targetBlank": False,
                "includeVars": False,
            }
        ],
    }
    panels[:] = [p for p in panels if p["id"] != panel["id"]]
    panels.insert(2, panel)


def _rename_text(value: Any) -> Any:
    if isinstance(value, str):
        for old, new in _RENAMES.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [_rename_text(item) for item in value]
    if isinstance(value, dict):
        return {key: _rename_text(item) for key, item in value.items()}
    return value


def _hidden_catalog_properties() -> list[dict[str, Any]]:
    """Keep raw fields in the frame for row links across both table renderers."""
    return [
        {"id": "custom.hidden", "value": True},
        # TableNG registers the leaf path, not the whole hideFrom object.
        {"id": "custom.hideFrom.viz", "value": True},
    ]


def _compact_recent_run_columns(panel: dict, overrides: list[dict]) -> None:
    """Keep detail fields in Inspect and their exact-row actions in Run ID."""
    detail_fields = {
        "Workflow",
        "Provider",
        "Duration",
        "Saved Evidence",
        _DATA_QUALITY,
    }
    run_id = next(o for o in overrides if o["matcher"]["options"] == _RUN_ID_LABEL)
    actions = next(p["value"] for p in run_id["properties"] if p["id"] == "links")
    for override in overrides:
        if override["matcher"]["options"] not in detail_fields:
            continue
        properties = override["properties"]
        properties.extend(_hidden_catalog_properties())
        links: list[dict[str, Any]] = next(
            (p["value"] for p in properties if p["id"] == "links"), []
        )
        actions.extend(deepcopy(links))
        links.clear()
    panel["description"] += (
        " Compact view: Pipeline, Run ID, Started, Overview and Replay Readiness. "
        "Workflow, Provider, Duration, Saved Evidence and Data Quality remain in "
        "the table data inspector. Their handoff actions are also in the Run ID menu."
    )


def apply_run_explorer_columns(payload: dict[str, Any]) -> None:
    """Run last so older readability passes cannot restore obsolete columns."""
    payload.update(_rename_text(payload))
    if payload.get("uid") in TITLES:
        payload["title"] = TITLES[payload["uid"]]
    apply_overall_verdict(payload)
    if payload.get("uid") != "bioetl-run-explorer-v1":
        return
    _apply_run_explorer_templating(payload)
    panels = {panel["id"]: panel for panel in payload["panels"]}
    # Grafana stacks the navigation and scope banner at narrow widths. Leave
    # only the navigation before the catalog so a launch is visible at 200%.
    if nav := panels.get(1000):
        nav["gridPos"].update(x=0, y=0, w=24, h=2)
        panels[1]["gridPos"].update(x=0, y=32, w=24, h=3)
    else:
        panels[1]["gridPos"].update(x=0, y=0, w=24, h=2)
    panels[1]["options"]["content"] = (
        '<div style="padding:0 6px;border-left:4px solid #6b7280;'
        "font-size:16px;line-height:20px;white-space:normal;"
        'overflow-wrap:anywhere;box-sizing:border-box">'
        f'<a href="{escape(RUN_EXPLORER_RESET_URL)}">'
        "<strong>Reset filters</strong></a> · "
        "Last 20 launches · independent of the time range · "
        "Run ID / Details for evidence and quality"
        "</div>"
    )
    panels[1]["description"] = (
        "Browse the latest 20 launches across All pipelines by start time. "
        "Workflow and Run Type filter the list. The dashboard time picker does "
        "not filter this table. Reset filters clears Workflow, Pipeline, Run Type, "
        "Run ID and lookup Run ID, and keeps the time range. "
        "Running means a recorded start without a terminal event, not a live "
        "health probe. REPORT MISSING means no final report is available. "
        "Defaults All / All / All and run_id=- select no exact run. "
        "A selected row is saved evidence, not a verified quality or replay verdict. "
        "Effective refresh: 60s; timezone: browser."
    )
    panel = panels[3010]
    catalog = yaml.safe_load(
        (
            Path(__file__).resolve().parents[4]
            / "docs/03-guides/dashboards/contracts/run-explorer-http-catalog.yaml"
        ).read_text(encoding="utf-8")
    )
    recent = next(item for item in catalog["panels"] if item["id"] == 3010)
    panel["title"] = recent["title"]
    panel["targets"][0]["url"] = recent["url"]
    panel["gridPos"].update(y=2, h=30)
    payload["panels"].sort(
        key=lambda item: (item["gridPos"]["y"], item["gridPos"]["x"])
    )
    panel["options"]["enablePagination"] = False
    panel["options"].setdefault("footer", {})["enablePagination"] = False
    panel["description"] = (
        "GLOBAL · BROWSE the launch catalog filtered by Workflow/Pipeline/Run Type. "
        "With no exact run selected, browse the matching launches in this catalog. "
        "Last 20 launches, newest Started first, independent of the time range. "
        "Started includes the browser UTC offset. Adaptive Details also shows ISO UTC. "
        "Review Run Identity in Run Overview gives the saved start time and UTC offset. "
        "All twenty rows fit the wide table without pagination or internal scrolling; "
        "scroll the page to see the complete catalog. "
        "Workflow and Pipeline open passports. Run ID selects the launch. "
        "Open report is a separate action in the Run ID menu or Adaptive Details. "
        "Pipeline shows the full canonical name, including the provider prefix. "
        "The full UUID is available when focusing the Adaptive Run ID link, in the cell tooltip "
        "and cell inspection without widening the column or wrapping the row. "
        "A source identity mismatch is visible even when the catalog returns matching runs. "
        "Invalid artifact identity or schema cannot provide the Overview outcome; "
        "a terminal ledger outcome is explicitly marked ledger. "
        "Overview is processing status, not replay readiness. "
        "Saved Evidence, Data Quality and Replay Readiness use exact-run verified evidence. "
        "N/A means unsupported/legacy assessment. INCOMPLETE means missing required evidence. "
        "IN PROGRESS requires an explicit assessment queue/running signal and is never inferred. "
        "QUERY ERROR is a source failure; VALID EMPTY means no matching launches. "
        "Rows are artifact-backed: a tree_missing index means saved run artifacts are absent; "
        "verify backing with verify_report_bind.py. "
        "Running is a recorded state, not proof of current liveness. The Run ID menu shows Open report or REPORT MISSING before opening the exact report lookup."
    )
    hidden = [
        "pipeline",
        "run_id",
        "workflow_scope",
        "run_type",
        "started_at_iso",
        "report_url",
        "report_label",
        "identity_check",
        "status_source",
        "workflow_passport_url",
        "workflow_passport_path",
        "pipeline_passport_url",
        "pipeline_passport_path",
    ]
    names = [*_COLUMNS, *hidden, "catalog_label", "index_label"]
    # Phase 4.3 / F-29: drop unused overview/diagnostics/provider/quality_handoff
    # JSONata fields — they were filtered out by filterFieldsByName and polluted
    # the Infinity payload for no UI gain.
    panel["targets"][0]["root_selector"] = recent["root_selector"]
    panel["transformations"] = [
        {
            "id": "convertFieldType",
            "options": {
                "conversions": [
                    {"targetField": "started_at", "destinationType": "time"}
                ]
            },
        },
        {"id": "filterFieldsByName", "options": {"include": {"names": names}}},
        {
            "id": "organize",
            "options": {
                "indexByName": {name: i for i, name in enumerate(names)},
                "renameByName": {name: value[0] for name, value in _COLUMNS.items()},
                "excludeByName": {
                    "json_path": True,
                    "markdown_path": True,
                    "row_kind": True,
                },
            },
        },
        {"id": "limit", "options": {"limitField": 20}},
    ]
    defaults = panel["fieldConfig"]["defaults"]
    defaults.update(
        noValue=(
            "UNKNOWN — required launch evidence is unavailable. "
            "QUERY ERROR means the backend request failed, not an empty fleet."
        ),
        color={"mode": "fixed", "fixedColor": "text"},
    )
    defaults["custom"].update(
        minWidth=50, wrapText=False, cellOptions={"type": "auto", "wrapText": False}
    )
    links = {
        "Workflow": (
            "Workflow passport",
            "${__data.fields.workflow_passport_url:raw}",
        ),
        "Pipeline": (
            "Pipeline passport",
            "${__data.fields.pipeline_passport_url:raw}",
        ),
        _RUN_ID_LABEL: (
            "${__data.fields.report_label} · ${__data.fields.run_id}",
            "${__data.fields.report_url:raw}",
        ),
        "Provider": (
            "Provider Evidence",
            "/d/bioetl-overview-v2/3-run-overview?" + _CONTEXT + "&viewPanel=9480",
        ),
        "Overview": (
            # Canonical board-level label (#14306): one signature per addressee.
            "Open Run Overview",
            "/d/bioetl-overview-v2/3-run-overview?" + _CONTEXT,
        ),
        "Saved Evidence": (
            "Saved Evidence",
            "/d/bioetl-control-plane-v1/2-replay-readiness?"
            + _CONTEXT
            + "&viewPanel=9418",
        ),
        _DATA_QUALITY: (
            "Open Data Quality",
            "/d/bioetl-dq-v2/4-data-quality?" + _CONTEXT,
        ),
        _REPLAY_READINESS: (
            "Open Replay Readiness",
            "/d/bioetl-control-plane-v1/2-replay-readiness?" + _CONTEXT,
        ),
    }
    _inspect_columns = frozenset({"Workflow", "Pipeline", _RUN_ID_LABEL})
    overrides: list[dict[str, Any]] = []
    for name, width, min_width in _COLUMNS.values():
        properties: list[dict[str, Any]] = [
            {"id": "custom.minWidth", "value": min_width},
            {
                "id": "custom.inspect",
                "value": name in _inspect_columns,
            },
        ]
        if width is not None:
            properties.append({"id": "custom.width", "value": width})
        if name in links:
            title, url = links[name]
            link_items = [
                {
                    "title": title,
                    "url": url,
                    "includeVars": False,
                    "targetBlank": name in _inspect_columns,
                }
            ]
            if name == _RUN_ID_LABEL:
                link_items.insert(
                    0,
                    {
                        "title": "Select this run",
                        "url": _SELECT_RUN_URL,
                        "includeVars": False,
                        "targetBlank": False,
                    },
                )
            properties.append({"id": "links", "value": link_items})
        if name == _RUN_ID_LABEL:
            properties.extend(
                [
                    {"id": "custom.wrapText", "value": False},
                    {
                        "id": _CELL_OPTIONS_ID,
                        "value": {"type": "auto", "wrapText": False},
                    },
                    {"id": "custom.tooltip.field", "value": "run_id"},
                ]
            )
        if name == "Pipeline":
            properties.append({"id": "custom.tooltip.field", "value": "pipeline"})
            # Native TableNG needs a line-break opportunity inside identifiers.
            # Only the display processor sees this mapping. Links use raw fields.
            properties.append(
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "regex",
                            "options": {
                                "pattern": "/_/g",
                                "result": {"text": "_\u200b"},
                            },
                        }
                    ],
                }
            )
        if name in {"Overview", "Saved Evidence", _DATA_QUALITY, _REPLAY_READINESS}:
            properties.extend(
                [
                    {
                        "id": _CELL_OPTIONS_ID,
                        "value": {
                            "type": "color-text",
                            "mode": "basic",
                            "wrapText": False,
                        },
                    },
                    {
                        "id": "mappings",
                        "value": [
                            {
                                "type": "value",
                                "options": {
                                    s: {
                                        "text": s
                                        if s
                                        in {
                                            "OK",
                                            "N/A",
                                            "ERROR",
                                            "REPORT IDENTITY MISMATCH",
                                            "UNSUPPORTED REPORT SCHEMA",
                                            "REPORT INVALID",
                                        }
                                        else s.lower(),
                                        "color": c,
                                    }
                                    for s, c in _COLORS.items()
                                },
                            }
                        ],
                    },
                ]
            )
        elif name in links:
            properties.append(
                {"id": "color", "value": {"mode": "fixed", "fixedColor": "blue"}}
            )
        if name == _STARTED_LABEL:
            properties.append({"id": "unit", "value": "time:YYYY-MM-DD HH:mm [UTC]Z"})
        if name == "Workflow":
            properties.append(
                {
                    "id": _CELL_OPTIONS_ID,
                    "value": {"type": "auto"},
                }
            )
        if name == "Duration":
            properties.append({"id": "noValue", "value": "UNKNOWN"})
        overrides.append(
            {"matcher": {"id": "byName", "options": name}, "properties": properties}
        )
    for name in hidden:
        properties = _hidden_catalog_properties()
        # Empty passport URLs must not inherit the panel noValue sentence.
        # Grafana substitutes that text into the data-link href and opens
        # Page not found for a launch with no bound workflow.
        if name in {"workflow_passport_url", "pipeline_passport_url"}:
            properties.append({"id": "noValue", "value": ""})
        overrides.append(
            {
                "matcher": {"id": "byName", "options": name},
                "properties": properties,
            }
        )
    overrides.append(
        {
            "matcher": {"id": "byName", "options": "status"},
            "properties": [
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "value",
                            "options": {
                                s: {"text": s, "color": c} for s, c in _COLORS.items()
                            },
                        }
                    ],
                }
            ],
        }
    )
    # Keep the Adaptive catalog labels without attaching the Native data links.
    for field, label in (("catalog_label", "Pipeline"), ("index_label", "Overview")):
        overrides.append(
            {
                "matcher": {"id": "byName", "options": field},
                "properties": [
                    {"id": "displayName", "value": label},
                    {"id": "links", "value": []},
                ],
            }
        )
    _compact_recent_run_columns(panel, overrides)
    panel["fieldConfig"]["overrides"] = overrides
    # TableNG and SelectorShell both sort the field produced by organize.
    panel["options"]["sortBy"] = [{"displayName": _STARTED_LABEL, "desc": True}]
    for item in panel.get("links") or []:
        if item.get("title") == "Open Run Explorer":
            item["url"] = RUN_EXPLORER_RESET_URL


def _infinity_filter_query(url: str) -> dict[str, object]:
    return {
        "queryType": "infinity",
        "refId": "variable",
        "infinityQuery": {
            "format": "table",
            "parser": "backend",
            "root_selector": _FILTER_ROOT,
            "type": "json",
            "source": "url",
            "url_options": {"method": "GET", "data": ""},
            "url": url,
            "columns": [
                {"selector": "text", "text": "__text", "type": "string"},
                {"selector": "value", "text": "__value", "type": "string"},
            ],
        },
    }


def _http_filter_variable(
    *,
    name: str,
    label: str,
    url: str,
    description: str,
    include_all: bool = True,
    multi: bool = False,
    sort: int = 0,
) -> dict[str, object]:
    return {
        "allValue": ".*",
        "current": {"selected": True, "text": "All", "value": "$__all"},
        "datasource": _OPS_HTTP,
        "definition": url,
        "description": description,
        "hide": 0,
        "includeAll": include_all,
        "label": label,
        "multi": multi,
        "name": name,
        "options": [],
        "query": _infinity_filter_query(url),
        "refresh": 1,
        "regex": "",
        "skipUrlSync": False,
        "sort": sort,
        "tagValuesQuery": "",
        "tags": [],
        "tagsQuery": "",
        "type": "query",
        "useTags": False,
    }


def _apply_run_explorer_templating(payload: dict[str, Any]) -> None:
    variables = {item["name"]: item for item in payload["templating"]["list"]}
    variables["workflow"] = _http_filter_variable(
        name="workflow",
        label="Workflow",
        url="/ops/control-plane/filter-options?dimension=workflow&response_shape=options",
        description=(
            "Browse scope from the local control-plane catalog. Default All "
            "includes every workflow. Filters the recent-launches table."
        ),
        sort=1,
    )
    for dimension in ("pipeline", "run_type"):
        selector = variables[dimension]
        query = selector.get("query", {}).get("infinityQuery", {})
        if query.get("source") != "inline":
            selector["query"] = _infinity_filter_query(str(selector["definition"]))
    variables["run_type"]["multi"] = False
    variables["lookup_run_id"]["description"] = (
        "Exact UUID within the current Workflow/Pipeline/Run Type, including "
        "launches older than the latest twenty. Does not replace Selected Run until "
        "a matching row is found. Clear to browse recent launches."
    )
    provider = variables.get("provider_for_pipeline")
    if provider is not None:
        provider["description"] = (
            "Hidden selector: provider for a concrete Pipeline. Unused when "
            "Pipeline is All ($__all / .*). Table Provider handoff uses the row field."
        )
    payload["templating"]["list"] = list(variables.values())
