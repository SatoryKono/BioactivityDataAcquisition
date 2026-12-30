"""Canonical saved-run summaries; current readiness remains a separate telemetry view."""

from __future__ import annotations

from copy import deepcopy

from scripts.ops.observability.grafana._source_ui_states import (
    SOURCE_ERROR,
    SOURCE_FAILURE_COPY,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    stamp_source_ui_value_map,
)
from scripts.ops.observability.grafana.dashboard_context_links import build_handoff_url

STATUS_URL = (
    "/ops/observability/selected-run-status"
    "?pipeline=${selected_pipeline}&run_id=${selected_run_id}"
    "&run_type=${run_type:csv}&workflow=${workflow:csv}"
)

_SELECTED_RUN_STAGES_TITLE = "Inspect Selected Run Stages"
_SAVED_PREFIX = "SELECTED RUN · "
_CUSTOM_WIDTH = "custom.width"
_CUSTOM_HIDDEN = "custom.hidden"
_CUSTOM_INSPECT = "custom.inspect"
_WRAP_TEXT = "custom.wrapText"
_CELL_OPTIONS = "custom.cellOptions"
_RUN_STATUS = "Run status"

DESCRIPTION = (
    "SELECTED RUN · Saved evidence for this Run ID. Missing checks are INCOMPLETE; "
    "missing selection is SELECT RUN. "
    + SOURCE_FAILURE_COPY
    + " N/A means explicitly inapplicable. "
    "This saved verdict does not authorize replay."
)
STATUS_DESCRIPTION = (
    "SELECTED RUN · Data Quality is the saved verdict of the Data Quality domain. "
    "Run verdict is the overall assessment of this Run ID. "
    "Processing is the ETL outcome. Trust is the saved Trust verdict and does not "
    "authorize replay. DQ reason explains the domain. Run reason covers the run. "
    "Inspect a long reason cell to read its complete explanation. "
    + DESCRIPTION.removeprefix(_SAVED_PREFIX)
)
_INCIDENT_STATUS_DESCRIPTION = (
    "SELECTED RUN · Overall verdict is the saved overall assessment of this Run ID. "
    "The Data Quality domain is assessed separately. "
    "Processing is the ETL outcome. Trust is the saved Trust verdict and does not "
    "authorize replay. " + DESCRIPTION.removeprefix(_SAVED_PREFIX)
)


def _panel(
    panel_id: int, title: str, grid: dict[str, int], *, domains: bool
) -> dict[str, object]:
    fields = (
        ["domain", "verdict"]
        if domains
        else [
            "execution_state",
            "verdict",
            "evidence_completeness",
            "rules_version",
        ]
    )
    return {
        "id": panel_id,
        "type": "table",
        "title": title,
        "gridPos": grid,
        "datasource": "BioETL Ops HTTP",
        "description": DESCRIPTION,
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
        "fieldConfig": {
            "defaults": {
                "noValue": "UNKNOWN",
                "unit": "none",
                "custom": {
                    "align": "left",
                    "cellOptions": {"type": "auto", "wrapText": False},
                    "inspect": True,
                },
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
                "root_selector": "domains" if domains else "summary",
                "url": STATUS_URL,
                "url_options": {"method": "GET", "data": ""},
            }
        ],
        "transformations": [
            {"id": "limit", "options": {"limitField": 6 if domains else 1}},
            {"id": "filterFieldsByName", "options": {"include": {"names": fields}}},
            {
                "id": "organize",
                "options": {
                    "indexByName": {name: index for index, name in enumerate(fields)},
                    "renameByName": {
                        "domain": "Domain",
                        "verdict": "Status",
                        "execution_state": "Result",
                        "evidence_completeness": "Evidence",
                        "rules_version": "Rules",
                    },
                },
            },
        ],
        "links": [],
    }


def recorded_loss_field_config(stage_overrides: list[dict]) -> dict:
    """Compact ledger cells at high zoom without changing the shared frame."""
    for stage in stage_overrides:
        stage["properties"].extend(
            [
                {"id": _WRAP_TEXT, "value": True},
                {"id": _CELL_OPTIONS, "value": {"type": "auto", "wrapText": True}},
            ]
        )
    labels = {
        "Run Explorer": "Explorer",
        SOURCE_TIMEOUT: "Timeout",
        SOURCE_ERROR: "Error",
        SOURCE_QUEUE: "Busy",
        "RUN NOT FOUND": "No run",
        "MANIFEST MISSING": "Missing",
        "SELECTOR CONFLICT — correct selection": "Conflict",
        "UNKNOWN": "Unknown",
    }
    return {
        "defaults": {
            "custom": {"inspect": True, "minWidth": 50},
            "noValue": "UNKNOWN",
            "mappings": [
                {
                    "type": "value",
                    "options": {key: {"text": val} for key, val in labels.items()},
                },
                {
                    "type": "regex",
                    "options": {
                        "pattern": "^Estimated difference: (.+)$",
                        "result": {"text": "≈$1"},
                    },
                },
            ],
        },
        "overrides": [
            *stage_overrides,
            {
                "matcher": {"id": "byName", "options": "Dedup basis"},
                "properties": [{"id": _CUSTOM_WIDTH, "value": 95}],
            },
        ],
    }


def _detail_fields(panel: dict, fields: list[str]) -> None:
    """Show evidence fields explicitly instead of exposing the entire API envelope."""
    if "completed_at" in fields:
        panel["transformations"].insert(
            0,
            {
                "id": "convertFieldType",
                "options": {
                    "conversions": [
                        {"targetField": "completed_at", "destinationType": "time"}
                    ]
                },
            },
        )
        panel["fieldConfig"]["overrides"].append(
            {
                "matcher": {"id": "byName", "options": "Completed"},
                "properties": [
                    {"id": "unit", "value": "time:YYYY-MM-DD HH:mm"},
                    {"id": _CUSTOM_WIDTH, "value": 175},
                ],
            }
        )
    for transform in panel["transformations"]:
        if transform["id"] == "filterFieldsByName":
            transform["options"]["include"]["names"] = fields
        if transform["id"] == "organize":
            transform["options"]["indexByName"] = {
                name: index for index, name in enumerate(fields)
            }
            transform["options"]["renameByName"].update(
                {
                    "reason": "Reason",
                    "action": "Action",
                    "evidence_ref": "Evidence reference",
                    "pipeline": "Pipeline",
                    "run_id": "Run ID",
                    "completed_at": "Completed",
                    "revision": "Revision",
                }
            )
    panel["fieldConfig"]["defaults"]["custom"]["cellOptions"]["wrapText"] = True
    panel["fieldConfig"]["defaults"]["custom"]["minWidth"] = 50
    panel["options"]["cellHeight"] = "sm" if panel["gridPos"]["h"] <= 6 else "lg"
    panel["options"]["footer"]["enablePagination"] = True


def _walk_panels(panels):
    for panel in panels:
        if isinstance(panel, dict):
            yield panel
            yield from _walk_panels(panel.get("panels", []))


# Fleet-wide unique panel titles (#14306): the same saved-run status surface
# is rendered on three boards, so every board names it in its own vocabulary.
SELECTED_RUN_STATUS_TITLE = "Review Selected Run Status"
SELECTED_RUN_STATUS_TITLES_BY_UID = {
    "bioetl-overview-v2": "Review Selected Run Status",
    "bioetl-dq-v2": "Review Selected Run Quality",
    "bioetl-incident-v1": "Review Selected Run Verdict",
}
SELECTED_RUN_STATUS_TITLES = frozenset(SELECTED_RUN_STATUS_TITLES_BY_UID.values())
_OVERVIEW_UID = "bioetl-overview-v2"
_CONTROL_PLANE_UID = "bioetl-control-plane-v1"
_CURRENT_PREFIX = "CURRENT · Fresh pipeline/run_type telemetry only. "


def _stamp_control_plane_copy(panel: dict[str, object], uid: object) -> None:
    if uid != _CONTROL_PLANE_UID:
        return
    if panel.get("id") == 9418:
        for target in panel.get("targets", []):
            target["url"] = STATUS_URL
            target["root_selector"] = "trust"
        panel["description"] = (
            "SELECTED RUN · processing_status is the saved ETL outcome. "
            "trust_status is the historical Trust assessment and does not "
            "authorize replay. Reason count is the number of saved remarks. "
            "Inspect the Reasons cell for the saved text, including multiple lines. "
            "Only the text returned by the source is available. "
            "Assessed at is when that assessment was recorded."
        )
    if panel.get("id") == 9403:
        description = str(panel.get("description") or "")
        panel["description"] = description.replace(
            "SELECTED RUN · CURRENT · ", _SAVED_PREFIX
        ).replace("Inspect Recent Runs", "Run Explorer")
    if panel.get("id") == 9421:
        panel["description"] = (
            "SELECTED RUN · Search persisted runs and choose one Run ID. "
            "This table does not score the Run ID already selected on this dashboard."
        )


def _rewrite_selected_run_tables(panel: dict[str, object], uid: object) -> None:
    title = panel.get("title")
    status_title = SELECTED_RUN_STATUS_TITLES_BY_UID.get(
        str(uid), SELECTED_RUN_STATUS_TITLE
    )
    if title == "Review Selected Run Summary":
        panel.update(
            _panel(
                panel["id"],
                status_title,
                panel["gridPos"],
                domains=False,
            )
        )
    elif title in SELECTED_RUN_STATUS_TITLES:
        panel.update(_panel(panel["id"], status_title, panel["gridPos"], domains=False))
        panel["description"] = (
            STATUS_DESCRIPTION
            if uid == "bioetl-dq-v2"
            else _INCIDENT_STATUS_DESCRIPTION
        )
    if uid == _OVERVIEW_UID and panel.get("id") == 9002:
        panel.update(_panel(9002, "Review Run Domains", panel["gridPos"], domains=True))


def _preserve_existing_links(
    panel: dict[str, object],
    old_links: object,
    old_data_links: object,
) -> None:
    if (
        panel.get("id") not in {9406, 9603, 9402, 9002}
        and panel.get("title") not in SELECTED_RUN_STATUS_TITLES
    ):
        return
    panel["links"] = old_links
    panel.setdefault("fieldConfig", {}).setdefault("defaults", {})["links"] = (
        old_data_links
    )


def _stamp_status_links(panel: dict[str, object], uid: object) -> None:
    if uid == _OVERVIEW_UID and panel.get("id") == 9002:
        panel["fieldConfig"]["defaults"]["links"] = [
            {
                "title": title,
                "url": build_handoff_url(target, source_uid=_OVERVIEW_UID),
                "targetBlank": False,
                "includeVars": False,
            }
            for title, target in (
                ("Open Replay Readiness", "bioetl-control-plane-v1"),
                ("Open Data Quality", "bioetl-dq-v2"),
                ("Open Provider Evidence", "bioetl-overview-v2"),
            )
        ]
        panel["fieldConfig"]["defaults"]["links"][-1]["url"] += "&viewPanel=9480"
    if panel.get("title") not in SELECTED_RUN_STATUS_TITLES:
        return
    panel["fieldConfig"]["defaults"]["links"] = [
        {
            "title": "Open Run Explorer",
            "url": "/d/bioetl-run-explorer-v1/1-run-explorer?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&${__url_time_range}",
            "targetBlank": False,
            "includeVars": False,
        }
    ]
    # Overview + Incident expose the portable Ops HTTP health CTA (DQ keeps its
    # own panel-level CTA) so shipped dashboards stay at exactly three.
    if uid in {"bioetl-incident-v1", "bioetl-overview-v2"}:
        panel["fieldConfig"]["defaults"]["links"] += [
            {
                "title": "Check BioETL Ops HTTP health",
                "url": "/api/datasources/proxy/uid/bioetl-ops-http/health/live",
                "targetBlank": True,
            }
        ]


_OVERVIEW_STATUS_FIELDS = (
    "execution_state",
    "run_parent_workflow",
    "saved_trust",
    "run_verdict",
    "run_reason_brief",
    "run_status_card",
)
_OVERVIEW_STATUS_RENAMES = {
    "execution_state": "Processing",
    "run_parent_workflow": "Parent workflow",
    "saved_trust": "Trust",
    "run_verdict": "Overall verdict",
    "run_reason_brief": "Reason",
    "run_status_card": _RUN_STATUS,
}
_OVERVIEW_HIDDEN_STATUS_COLUMNS = (
    "Processing",
    "Parent workflow",
    "Trust",
    "Overall verdict",
    "Reason",
)


def _overrides_by_name(panel: dict[str, object], name: str) -> list[dict[str, object]]:
    field_config = panel.setdefault("fieldConfig", {})
    if not isinstance(field_config, dict):
        field_config = {}
        panel["fieldConfig"] = field_config
    overrides = field_config.setdefault("overrides", [])
    if not isinstance(overrides, list):
        overrides = []
        field_config["overrides"] = overrides
    matched = [
        override
        for override in overrides
        if isinstance(override, dict)
        and isinstance(override.get("matcher"), dict)
        and override["matcher"].get("id") == "byName"
        and override["matcher"].get("options") == name
    ]
    if matched:
        return matched
    created: dict[str, object] = {
        "matcher": {"id": "byName", "options": name},
        "properties": [],
    }
    overrides.append(created)
    return [created]


def _set_override_property(
    override: dict[str, object], prop_id: str, value: object
) -> None:
    properties = override.setdefault("properties", [])
    if not isinstance(properties, list):
        properties = []
        override["properties"] = properties
    for prop in properties:
        if isinstance(prop, dict) and prop.get("id") == prop_id:
            prop["value"] = value
            return
    properties.append({"id": prop_id, "value": value})


def _drop_override_property(override: dict[str, object], prop_id: str) -> None:
    properties = override.get("properties")
    if not isinstance(properties, list):
        return
    override["properties"] = [
        prop
        for prop in properties
        if not (isinstance(prop, dict) and prop.get("id") == prop_id)
    ]


def _project_overview_status_fields(transforms: list[object]) -> tuple[bool, bool]:
    projected = False
    organized = False
    for transform in transforms:
        if not isinstance(transform, dict):
            continue
        if transform.get("id") == "filterFieldsByName":
            projected = _project_status_filter(transform) or projected
        elif transform.get("id") == "organize":
            organized = _organize_status_fields(transform) or organized
    return projected, organized


def _project_status_filter(transform: dict[str, object]) -> bool:
    options = transform.setdefault("options", {})
    if not isinstance(options, dict):
        return False
    include = options.setdefault("include", {})
    if not isinstance(include, dict):
        return False
    include["names"] = list(_OVERVIEW_STATUS_FIELDS)
    return True


def _organize_status_fields(transform: dict[str, object]) -> bool:
    options = transform.setdefault("options", {})
    if not isinstance(options, dict):
        return False
    options["indexByName"] = {
        name: index for index, name in enumerate(_OVERVIEW_STATUS_FIELDS)
    }
    rename = options.setdefault("renameByName", {})
    if isinstance(rename, dict):
        stale_keys = [key for key in rename if key not in _OVERVIEW_STATUS_RENAMES]
        for stale in stale_keys:
            rename.pop(stale, None)
        rename.update(_OVERVIEW_STATUS_RENAMES)
    return True


def _append_missing_status_transforms(
    transforms: list[object], *, projected: bool, organized: bool
) -> None:
    if not projected:
        transforms.append(
            {
                "id": "filterFieldsByName",
                "options": {"include": {"names": list(_OVERVIEW_STATUS_FIELDS)}},
            }
        )
    if not organized:
        transforms.append(
            {
                "id": "organize",
                "options": {
                    "indexByName": {
                        name: index
                        for index, name in enumerate(_OVERVIEW_STATUS_FIELDS)
                    },
                    "renameByName": dict(_OVERVIEW_STATUS_RENAMES),
                },
            }
        )


def _stamp_status_card_overrides(panel: dict[str, object]) -> None:
    for name in _OVERVIEW_HIDDEN_STATUS_COLUMNS:
        for override in _overrides_by_name(panel, name):
            _set_override_property(override, _CUSTOM_HIDDEN, True)
            _drop_override_property(override, _CUSTOM_WIDTH)
    card = _overrides_by_name(panel, _RUN_STATUS)[0]
    _set_override_property(card, "displayName", _RUN_STATUS)
    _set_override_property(card, _CUSTOM_HIDDEN, False)
    _set_override_property(card, _CUSTOM_INSPECT, True)
    _set_override_property(card, _WRAP_TEXT, True)
    _set_override_property(card, _CELL_OPTIONS, {"type": "markdown", "wrapText": True})
    _drop_override_property(card, _CUSTOM_WIDTH)
    # Source Reason stays inspectable and keeps its operator mappings even
    # though the visible card is what the operator copies from the cell.
    for reason in _overrides_by_name(panel, "Reason"):
        _set_override_property(reason, _CUSTOM_INSPECT, True)
        _set_override_property(reason, _WRAP_TEXT, True)
        _set_override_property(
            reason, _CELL_OPTIONS, {"type": "auto", "wrapText": True}
        )


def stamp_overview_status_card(panel: dict[str, object]) -> None:
    """Show the 2×2 status card and keep the five source fields inspectable.

    Fixed column widths before Reason clipped the explanation at 200% zoom.
    The card is the only visible column; mappings on the hidden source columns
    stay in place for Inspect and for consumers that still read those fields.
    """
    transforms = panel.get("transformations")
    if not isinstance(transforms, list):
        transforms = []
        panel["transformations"] = transforms
    projected, organized = _project_overview_status_fields(transforms)
    _append_missing_status_transforms(
        transforms, projected=projected, organized=organized
    )
    options = panel.setdefault("options", {})
    if isinstance(options, dict):
        # Labels live inside the card. A one-line header would spend the
        # compact first-window height that Reason needs for wrapping.
        options["showHeader"] = False
        options["cellHeight"] = "sm"
    _stamp_status_card_overrides(panel)


def _stamp_overview_derived_panels(panel: dict[str, object], uid: object) -> None:
    if uid != _OVERVIEW_UID:
        return
    if panel.get("id") == 9603:
        panel["datasource"] = {"type": "datasource", "uid": "-- Dashboard --"}
        panel["targets"] = [{"panelId": 9002, "refId": "A", "withTransforms": False}]
        for transform in panel["transformations"]:
            if transform["id"] == "filterFieldsByName":
                transform["options"]["include"]["names"][1] = "run_verdict"
            if transform["id"] == "organize":
                transform["options"]["indexByName"].pop("verdict", None)
                transform["options"]["indexByName"]["run_verdict"] = 1
                transform["options"]["renameByName"]["run_verdict"] = "Status"
        stamp_overview_status_card(panel)
    if panel.get("id") == 215:
        panel["title"] = "Review First Action"
        panel["description"] = _CURRENT_PREFIX + str(
            panel.get("description", "")
        ).removeprefix(_CURRENT_PREFIX)


_STAGE_FIELDS = [
    "stage_id",
    "state",
    "reason",
    "records_in",
    "records_out",
    "duration_seconds",
    "source",
]
_STAGE_RENAMES = {
    "stage_id": "Stage",
    "state": "Status",
    "reason": "Reason",
    "records_in": "Records in",
    "records_out": "Records out",
    "duration_seconds": "Duration",
    "source": "Source",
}
_STAGE_DISPLAY_ORDER = [
    "stage_id",
    "state",
    "records_in",
    "records_out",
    "duration_seconds",
    "reason",
    "source",
]


def _stage_panel(
    grid: dict[str, int], *, title: str = _SELECTED_RUN_STAGES_TITLE
) -> dict[str, object]:
    """Saved stage rows for the selected Run ID. They precede domain evidence."""
    return {
        "id": 9460,
        "type": "table",
        "title": title,
        "gridPos": grid,
        "datasource": "BioETL Ops HTTP",
        "description": (
            "SELECTED RUN · Saved stage rows for the exact Run ID; "
            "the table shows at most 12 stages. "
            "SUCCESS with missing stage evidence stays INCOMPLETE. "
            "A recorded zero stays 0. An unknown count is empty, not 0. "
            "UNFINISHED means no terminal event. "
            "Prometheus does not change this table. " + SOURCE_FAILURE_COPY
        ),
        "options": {
            "showHeader": True,
            "cellHeight": "sm",
            "footer": {"show": False},
        },
        "fieldConfig": {
            "defaults": {
                "noValue": "UNKNOWN",
                "unit": "none",
                "custom": {
                    "align": "left",
                    "cellOptions": {"type": "auto", "wrapText": False},
                    "inspect": True,
                },
            },
            "overrides": [
                *[
                    {
                        "matcher": {"id": "byName", "options": field},
                        "properties": [
                            {"id": "displayName", "value": _STAGE_RENAMES[field]}
                        ],
                    }
                    for field in _STAGE_DISPLAY_ORDER
                ],
                {
                    "matcher": {"id": "byName", "options": "reason"},
                    "properties": [
                        {"id": _WRAP_TEXT, "value": True},
                        {
                            "id": _CELL_OPTIONS,
                            "value": {"type": "auto", "wrapText": True},
                        },
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "duration_seconds"},
                    "properties": [
                        {"id": "noValue", "value": "Not recorded"},
                        {"id": "unit", "value": "s"},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "records_in"},
                    "properties": [{"id": "noValue", "value": ""}],
                },
                {
                    "matcher": {"id": "byName", "options": "records_out"},
                    "properties": [{"id": "noValue", "value": ""}],
                },
                {
                    "matcher": {"id": "byName", "options": "source"},
                    "properties": [
                        {
                            "id": "mappings",
                            "value": [
                                {
                                    "type": "value",
                                    "options": {
                                        "report.funnel": {"text": "Open report"},
                                        "report.stage_timings": {"text": "Open report"},
                                    },
                                }
                            ],
                        },
                        {
                            "id": "links",
                            "value": [
                                {
                                    "title": "Open saved run report",
                                    "url": "/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/pipeline-run-report-artifact?pipeline=${selected_pipeline:percentencode}&run_id=${selected_run_id:percentencode}&format=pipeline_run_report_json",
                                    "targetBlank": True,
                                }
                            ],
                        },
                    ],
                },
            ],
        },
        "targets": [
            {
                "refId": "A",
                "type": "json",
                "source": "url",
                "parser": "backend",
                "format": "table",
                "root_selector": "stage_diagnostics",
                "url": STATUS_URL,
                "url_options": {"method": "GET", "data": ""},
            }
        ],
        "transformations": [
            {"id": "limit", "options": {"limitField": 12}},
            {
                "id": "filterFieldsByName",
                "options": {"include": {"names": _STAGE_FIELDS}},
            },
            {
                "id": "organize",
                "options": {
                    "indexByName": {
                        name: index for index, name in enumerate(_STAGE_FIELDS)
                    },
                },
            },
        ],
        "links": [],
    }


def _run_duration_panel(grid: dict[str, int]) -> dict[str, object]:
    """Calculate total elapsed time from the selected run's saved timestamps."""
    expression = (
        "($s := summary[0]; $start := $s.started_at ? $toMillis($s.started_at) : null; "
        "$end := $s.completed_at ? $toMillis($s.completed_at) : null; "
        "[{'Run duration': $start != null and $end != null and $end >= $start "
        "? ($end - $start) / 1000 : null}])"
    )
    return {
        "id": 9463,
        "type": "stat",
        "title": "Review Total Run Duration",
        "description": "SELECTED RUN · Completed at minus started at, as in Run Explorer. This is the entire run, not individual stage timing. No selection stays SELECT RUN; missing timestamps stay UNKNOWN.",
        "gridPos": grid,
        "datasource": "BioETL Ops HTTP",
        "fieldConfig": {
            "defaults": {
                "unit": "s",
                "decimals": 2,
                "noValue": "Not recorded",
                "color": {"mode": "thresholds"},
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "green", "value": None}],
                },
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "none",
            "graphMode": "none",
            "textMode": "value",
        },
        "targets": [
            {
                "refId": "A",
                "type": "json",
                "source": "url",
                "parser": "uql",
                "format": "table",
                "url": STATUS_URL,
                "url_options": {"method": "GET", "data": ""},
                "uql": 'parse-json | jsonata "' + expression + '"',
            }
        ],
    }


ROW_9450_DESCRIPTION = (
    f"Expand for saved stage rows ({_SELECTED_RUN_STAGES_TITLE}), domain verdicts "
    "(Inspect Selected Run Domains), full identity (Inspect Selected Run Identity), "
    "and recorded losses (Inspect Recorded Losses) of the selected Run ID."
)
ROW_9450_DQ_DESCRIPTION = (
    f"Expand for saved stage rows ({_SELECTED_RUN_STAGES_TITLE}), domain verdicts "
    "(Inspect Selected Run Domains), and recorded losses (Inspect Recorded Losses) "
    "of the selected Run ID. Canonical run identity stays on Inspect Run Identity."
)

# Fleet-wide unique panel titles (#14306): the saved-run evidence block is
# rendered on Data Quality and Incident Workspace. Each board names the block
# and its children after the surface that owns the evidence.
SAVED_RUN_EVIDENCE_TITLES_BY_UID = {
    "bioetl-overview-v2": {
        "row": "Review Saved Run Evidence",
        "stages": "Review Selected Run Stages",
        "domains": "Review Selected Run Domains",
        "identity": "Review Saved Run Identity",
    },
    "bioetl-dq-v2": {
        "row": "Inspect Saved Run Evidence",
        "stages": _SELECTED_RUN_STAGES_TITLE,
        "domains": "Inspect Selected Run Domains",
        "identity": "Inspect Selected Run Identity",
    },
    "bioetl-incident-v1": {
        "row": "Inspect Saved Run Evidence · Data Quality",
        "stages": f"{_SELECTED_RUN_STAGES_TITLE} · Data Quality",
        "domains": "Inspect Selected Run Domains · Data Quality",
        "identity": "Inspect Selected Run Identity · Run Overview",
    },
}


def _append_saved_run_evidence_row(
    panels: list[object],
    *,
    include_identity: bool = True,
    include_duration: bool = False,
    uid: str = "",
) -> None:
    panels[:] = [
        panel
        for panel in panels
        if not isinstance(panel, dict) or panel.get("id") != 9450
    ]
    y = max(
        (
            panel.get("gridPos", {}).get("y", 0) + panel.get("gridPos", {}).get("h", 1)
            for panel in panels
        ),
        default=0,
    )
    offset = 3 if include_duration else 0
    titles = SAVED_RUN_EVIDENCE_TITLES_BY_UID.get(uid, {})
    stages = _stage_panel(
        {"x": 0, "y": y + 1 + offset, "w": 24, "h": 8},
        title=titles.get("stages", _SELECTED_RUN_STAGES_TITLE),
    )
    details = _panel(
        9451,
        titles.get("domains", "Inspect Selected Run Domains"),
        {"x": 0, "y": y + 9 + offset, "w": 24, "h": 10},
        domains=True,
    )
    _detail_fields(details, ["domain", "verdict", "reason", "action", "evidence_ref"])
    children: list[object] = [stages, details]
    if include_duration:
        children.insert(0, _run_duration_panel({"x": 0, "y": y + 1, "w": 24, "h": 3}))
    if include_identity:
        summary = _panel(
            9452,
            titles.get("identity", "Inspect Selected Run Identity"),
            {"x": 0, "y": y + 19 + offset, "w": 24, "h": 8},
            domains=False,
        )
        _detail_fields(
            summary,
            [
                "pipeline",
                "run_id",
                "completed_at",
                "rules_version",
                "revision",
                "evidence_completeness",
            ],
        )
        children.append(deepcopy(summary))
    elif uid == _CONTROL_PLANE_UID:
        empty = (
            "SELECT RUN if no Run ID is selected. "
            "SOURCE TIMEOUT / SOURCE QUEUE / SOURCE ERROR if the source failed."
        )
        details["description"] = (
            "SELECTED RUN · Domain reasons for this Run ID. "
            "Open this table from View trust reasons only when the reason count is greater than zero."
        )
        details["fieldConfig"]["defaults"]["noValue"] = empty
        stages["fieldConfig"]["defaults"]["noValue"] = empty
    panels.append(
        {
            "id": 9450,
            "type": "row",
            "title": titles.get("row", "Inspect Saved Run Evidence"),
            "collapsed": True,
            "description": (
                ROW_9450_DQ_DESCRIPTION
                if uid == "bioetl-dq-v2"
                else ROW_9450_DESCRIPTION
            ),
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
            "panels": children,
        }
    )


_PROVIDER_HEALTH_UID = "bioetl-provider-health-v2"
_DROP_PROVIDER_PANEL_IDS = frozenset(
    {
        9002,
        9401,
        9101,
        9104,
        9107,
        9102,
        9111,
        9112,
        9103,
        9113,
        114,
        106,
        107,
        108,
        109,
        1,
        2,
        7,
        31,
        32,
        102,
        104,
        105,
        110,
        111,
        112,
        113,
        115,
        91,
        9105,
        9106,
        9404,
        9450,
        9451,
        9452,
    }
)


def _without_panel_ids(panels: list[object], dropped: frozenset[int]) -> list[object]:
    kept: list[object] = []
    for panel in panels:
        if not isinstance(panel, dict):
            kept.append(panel)
            continue
        if panel.get("id") in dropped:
            continue
        children = panel.get("panels")
        if isinstance(children, list):
            panel["panels"] = _without_panel_ids(children, dropped)
            if panel.get("type") == "row" and not panel["panels"]:
                continue
        kept.append(panel)
    return kept


def _provider_check_panel(
    panel_id: int,
    title: str,
    grid: dict[str, int],
    fields: list[str],
    *,
    limit: int | None,
) -> dict:
    panel = _panel(panel_id, title, grid, domains=False)
    panel["description"] = (
        "SELECTED RUN · Saved provider check for this Run ID. "
        "PRESENT means applicable saved evidence exists, not that the check passed. "
        "Run ID is always set on this dashboard. A report without a provider id is not OK. "
        "Valid-empty evidence stays VALID EMPTY. " + SOURCE_FAILURE_COPY
    )
    panel["targets"][0]["root_selector"] = "provider_checks"
    labels = {
        "provider": "Provider",
        "check_result": "Check result",
        "evidence": "Evidence",
        "observed_at": "Observed at",
    }
    transforms = [
        item
        for item in panel["transformations"]
        if not (limit is None and item.get("id") == "limit")
    ]
    for item in transforms:
        if item.get("id") == "limit" and limit is not None:
            item["options"]["limitField"] = limit
        if item.get("id") == "filterFieldsByName":
            item["options"]["include"]["names"] = fields
        if item.get("id") == "organize":
            item["options"]["indexByName"] = {
                name: index for index, name in enumerate(fields)
            }
            item["options"]["renameByName"] = {name: labels[name] for name in fields}
    panel["transformations"] = transforms
    return panel


_PROVIDER_SELECTOR_URL = (
    "/ops/observability/selected-run-status?pipeline=${selected_pipeline}"
    "&run_id=${selected_run_id}&run_type=${run_type:csv}&workflow=${workflow:csv}"
)
_PROVIDER_SELECTOR_ROOT = (
    "$exists(provider_options) and $count(provider_options) > 0 "
    '? provider_options : [{"text":"unknown","value":"unknown"}]'
)


def _bind_provider_variable_to_run(variable: dict) -> None:
    """Options come from the selected run. All is not a choice."""
    variable["includeAll"] = False
    variable["allValue"] = None
    variable["type"] = "query"
    variable["datasource"] = "BioETL Ops HTTP"
    variable["definition"] = _PROVIDER_SELECTOR_URL
    variable["refresh"] = 1
    variable["sort"] = 0
    variable["multi"] = False
    variable["current"] = {"selected": True, "text": "unknown", "value": "unknown"}
    variable["description"] = (
        "Provider for the selected Run ID. Options are the saved run participants. "
        "All is not available. Run ID is always set on this dashboard."
    )
    variable["query"] = {
        "queryType": "infinity",
        "refId": "variable",
        "infinityQuery": {
            "format": "table",
            "parser": "backend",
            "root_selector": _PROVIDER_SELECTOR_ROOT,
            "type": "json",
            "source": "url",
            "url_options": {"method": "GET", "data": ""},
            "url": _PROVIDER_SELECTOR_URL,
            "columns": [
                {"selector": "text", "text": "__text", "type": "string"},
                {"selector": "value", "text": "__value", "type": "string"},
            ],
        },
    }


def _style_provider_check(panels: list[dict]) -> None:
    by_id = {panel["id"]: panel for panel in panels}
    if 9400 in by_id:
        by_id[9400]["gridPos"].update(x=0, y=2, w=15, h=3)
    review = by_id[9461]
    review["gridPos"].update(x=15, y=2, w=9, h=3)
    review["type"] = "stat"
    review["description"] = (
        "SELECTED RUN · Table summary of saved provider evidence for this Run ID "
        "(verdict via check_result_display). Provider evidence is saved evidence, not live state. "
        "Cached Bronze (provider API not called) shows NOT PROBED. Missing evidence stays "
        "UNKNOWN. OK/WARN/CRIT color the saved check verdict, not live fleet health."
        " SELECT RUN means no Run ID is selected. " + SOURCE_FAILURE_COPY
    )
    # Align with Review Provider Evidence: display field, not raw check_result.
    review["transformations"] = [
        {"id": "limit", "options": {"limitField": 1}},
        {
            "id": "filterFieldsByName",
            "options": {"include": {"names": ["check_result_display"]}},
        },
    ]
    review["options"] = {
        "reduceOptions": {
            "calcs": ["lastNotNull"],
            "fields": "/^check_result_display$/",
            "values": True,
        },
        "colorMode": "background",
        "graphMode": "none",
        "textMode": "value",
    }
    review["fieldConfig"] = {
        "defaults": {
            "noValue": "UNKNOWN",
            "mappings": [
                {
                    "type": "value",
                    "options": {
                        "OK": {"text": "OK", "color": "green"},
                        "HEALTHY": {"text": "HEALTHY", "color": "green"},
                        "WARN": {"text": "WARN", "color": "orange"},
                        "DEGRADED": {"text": "DEGRADED", "color": "orange"},
                        "ERROR": {"text": "ERROR", "color": "red"},
                        "FAIL": {"text": "FAIL", "color": "red"},
                        "FAILING": {"text": "FAILING", "color": "red"},
                        "CRIT": {"text": "CRIT", "color": "red"},
                        "UNKNOWN": {"text": "UNKNOWN", "color": "gray"},
                        "N/A": {"text": "N/A", "color": "gray"},
                        "—": {"text": "NOT PROBED", "color": "gray"},
                        "SELECT RUN": {"text": "SELECT RUN", "color": "gray"},
                        _NO_RUNS_LABEL: {
                            "text": _NO_RUNS_LABEL,
                            "color": "gray",
                        },
                        "INCOMPLETE": {"text": "INCOMPLETE", "color": "text"},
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
                "steps": [{"color": "gray", "value": None}],
            },
        },
        "overrides": [],
    }
    stamp_source_ui_value_map(
        review["fieldConfig"]["defaults"]["mappings"][0]["options"]
    )
    evidence = by_id[9460]
    evidence["gridPos"].update(y=5)
    if not any(t["id"] == "convertFieldType" for t in evidence["transformations"]):
        evidence["transformations"].insert(
            0,
            {
                "id": "convertFieldType",
                "options": {
                    "conversions": [
                        {"targetField": "observed_at", "destinationType": "time"}
                    ]
                },
            },
        )
    evidence["fieldConfig"]["overrides"] = [
        {
            "matcher": {"id": "byName", "options": "Observed at"},
            "properties": [{"id": "unit", "value": "time:YYYY-MM-DD HH:mm"}],
        }
    ]
    for panel_id in (9402, 9403):
        if panel_id in by_id:
            by_id[panel_id]["gridPos"]["y"] = 10


def prune_provider_health_panels(payload: dict[str, object]) -> None:
    """Drop Provider Health panels that do not assess the selected Run ID."""
    if payload.get("uid") != _PROVIDER_HEALTH_UID:
        return
    panels = payload.get("panels")
    if not isinstance(panels, list):
        return
    payload["panels"] = _without_panel_ids(panels, _DROP_PROVIDER_PANEL_IDS)
    payload["description"] = (
        "SELECTED RUN. Saved provider evidence for this Run ID. "
        "Fleet and current telemetry are not on this page."
    )
    panels = payload["panels"]
    lifted: list[dict] = []

    def _lift(items: list[object]) -> None:
        for panel in items:
            if not isinstance(panel, dict):
                continue
            children = panel.get("panels")
            if isinstance(children, list):
                kept_children = []
                for child in children:
                    if isinstance(child, dict) and child.get("id") in {9402, 9403}:
                        lifted.append(child)
                    else:
                        kept_children.append(child)
                panel["panels"] = kept_children
                _lift(kept_children)

    _lift(panels)
    panels[:] = [
        panel
        for panel in panels
        if not (
            isinstance(panel, dict)
            and panel.get("type") == "row"
            and not panel.get("panels")
        )
    ]
    panels.extend(lifted)
    for panel in panels:
        if isinstance(panel, dict) and panel.get("id") == 9400:
            options = panel.setdefault("options", {})
            options["content"] = (
                '<div style="padding:4px 10px;border-left:4px solid #6b7280;'
                "font-size:16px;line-height:1.2;white-space:normal;"
                'overflow-wrap:anywhere;max-width:96ch">'
                "SELECTED RUN · Provider evidence is the saved check for this Run ID. "
                "Fleet and current telemetry are not shown here.</div>"
            )
            options["bioetlDisplayTitle"] = "Understand Selected Run"
            panel["description"] = (
                "SELECTED RUN · Run ID is always set. "
                "Provider evidence is the saved check for this run. "
                "Fleet and current telemetry are not shown here."
            )
    templating = payload.get("templating")
    if isinstance(templating, dict):
        variables = templating.get("list")
        if isinstance(variables, list):
            for variable in variables:
                if isinstance(variable, dict) and variable.get("name") == "provider":
                    _bind_provider_variable_to_run(variable)
    panels[:] = [
        panel
        for panel in panels
        if not isinstance(panel, dict) or panel.get("id") not in {9460, 9461, 9462}
    ]
    evidence = _provider_check_panel(
        9460,
        "Review Provider Evidence",
        {"x": 0, "y": 7, "w": 24, "h": 5},
        ["provider", "check_result", "evidence", "observed_at"],
        limit=None,
    )
    evidence.setdefault("options", {}).setdefault("footer", {})["enablePagination"] = (
        True
    )
    review = _provider_check_panel(
        9461,
        "Review Provider Check",
        {"x": 0, "y": 4, "w": 24, "h": 3},
        ["check_result", "evidence"],
        limit=1,
    )
    review.setdefault("fieldConfig", {}).setdefault("defaults", {})["noValue"] = (
        "UNKNOWN"
    )
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        if panel.get("id") == 9400:
            panel["gridPos"] = {"x": 0, "y": 2, "w": 24, "h": 2}
        if panel.get("id") == 9402:
            panel["gridPos"] = {"x": 0, "y": 12, "w": 12, "h": 5}
            panel.setdefault("options", {}).setdefault("footer", {})[
                "enablePagination"
            ] = True
        if panel.get("id") == 9403:
            panel["gridPos"] = {"x": 12, "y": 12, "w": 12, "h": 5}
            panel.setdefault("options", {}).setdefault("footer", {})[
                "enablePagination"
            ] = True
    panels.extend([review, evidence])
    _style_provider_check(panels)


def stamp_selected_run_panels(payload: dict[str, object]) -> None:
    """Replace selected-run summaries through the generator, keeping CURRENT distinct."""
    panels = payload.get("panels", [])
    uid = payload.get("uid")
    if uid == "bioetl-incident-v1":
        # These handoffs are rebuilt with the saved evidence row, then promoted
        # to the root by apply_incident. Do not keep their previous text copies.
        panels[:] = [
            panel
            for panel in panels
            if not isinstance(panel, dict) or panel.get("id") not in {9452, 9460}
        ]
    for panel in _walk_panels(panels):
        if not isinstance(panel, dict):
            continue
        old_links = deepcopy(panel.get("links", []))
        old_data_links = deepcopy(
            panel.get("fieldConfig", {}).get("defaults", {}).get("links", [])
        )
        _stamp_control_plane_copy(panel, uid)
        if uid == _OVERVIEW_UID and panel.get("id") in {9006, 9003, 9004, 9005, 9013}:
            panel["description"] = str(panel.get("description", "")).replace(
                "as Review Domain Status", "as Review All Domain Status (CURRENT)"
            )
        _rewrite_selected_run_tables(panel, uid)
        _preserve_existing_links(panel, old_links, old_data_links)
        _stamp_status_links(panel, uid)
        _stamp_overview_derived_panels(panel, uid)
    prune_provider_health_panels(payload)
    panels = payload.get("panels", [])
    if uid in {
        "bioetl-overview-v2",
        "bioetl-control-plane-v1",
        "bioetl-provider-health-v2",
    }:
        payload["panels"] = [
            panel
            for panel in panels
            if not isinstance(panel, dict) or panel.get("id") != 9450
        ]
    elif uid != "bioetl-run-explorer-v1":
        _append_saved_run_evidence_row(
            panels,
            # Data Quality keeps identity actions on first-screen panel 9402.
            include_identity=uid not in {_CONTROL_PLANE_UID, "bioetl-dq-v2"},
            include_duration=uid == "bioetl-runtime",
            uid=str(uid),
        )


# A2 empty-catalog client fallback (rev7 §3.2): same label as API finalize when
# filter-options returns items=[]. Keep SELECT RUN only as A1 regression maps.
_NO_RUNS_LABEL = "NO RUNS"
SELECTOR_ROWS = (
    "$exists(items) and $count(items) = 0 ? "
    f'[{{"text":"{_NO_RUNS_LABEL}","value":"-"}}] : '
    "[$map(items, function($item) { $type($item.text) = 'string' ? ("
    r"$label := $replace($item.text, / \[STALE catalog\]$/, ''); "
    "$parts := $split($label, ' · '); "
    "$run := $item.value; "
    "$catalogRun := $count($parts) = 4 and $parts[3] = $run "
    "and $type($run) = 'string' and $length($run) = 36; "
    "$owner := $parts[1]; "
    "$ownerLabel := $length($owner) > 11 ? $substring($owner, 0, 11) & '…' : $owner; "
    "$compactLabel := $catalogRun ? $join([$substring($parts[0], 0, 21), "
    "$ownerLabel, $substring($parts[2], 0, 10), $substring($run, 0, 8)], ' · ') : $label; "
    "$merge([$item, {'text': $compactLabel}])) : $item })]"
)


RUN_CATALOG_STATUS_VARIABLE = "run_catalog_status"
CATALOG_AVAILABILITY_VARIABLE = "selector_catalog_availability"
SELECTED_CONTEXT_VARIABLE = "selected_context_snapshot"
_DASHBOARD_SNAPSHOT_FLAG = "dashboard_snapshot=1"
SCOPE_CATALOG_VARIABLES = {
    "workflow": "workflow_catalog_snapshot",
    "pipeline": "pipeline_catalog_snapshot",
    "run_type": "run_type_catalog_snapshot",
    "run_id": RUN_CATALOG_STATUS_VARIABLE,
}
RUN_CATALOG_SNAPSHOT_ROWS = (
    '($state := catalog.state; $options := $state = "unavailable" '
    '? [{"text":"Catalog unavailable","value":"-"}] : '
    f"({SELECTOR_ROWS}); "
    "$empty := $exists(items) and ($count(items) = 0 or "
    '($count(items) = 1 and items[0].value = "-" and '
    "$contains($string(items[0].text), /^NO RUNS/))); "
    '$effective := $state = "fresh" and $empty ? "empty" : $state; '
    '$label := $effective = "unavailable" ? "UNAVAILABLE" : '
    '$effective = "stale" ? "STALE" : $effective = "empty" ? "EMPTY" : '
    '$effective = "fresh" ? "FRESH" : "N/A"; '
    '[{"text":$label,"value":$string({"items":$options,"state":$effective,'
    '"observed_at":catalog.observed_at})}])'
)
RUN_CATALOG_INLINE_DATA = "${run_catalog_status:raw}"
# A failed options refresh preserves Grafana's existing selection. The hidden
# snapshot still succeeds so the separate status badge can report the failure.
CATALOG_OPTIONS_ROWS = (
    '(state = "unavailable" ? $error("Selector catalog unavailable") : items)'
)
RUN_EXPLORER_OPTIONS_ROWS = (
    '(state = "unavailable" ? $error("Selector catalog unavailable") : '
    '$distinct([items.{"text": text, "value": value}]))'
)
_RUN_CATALOG_EMPTY = '{"items":[{"text":"Catalog unavailable","value":"-"}]}'
_CATALOG_AVAILABILITY_FIELDS = (
    '($unavailable := snapshots[state = "unavailable"]; '
    '$stale := snapshots[state = "stale"]; '
    "$seen := $exists($unavailable) ? $unavailable[0].observed_at : "
    "$exists($stale) ? $stale[0].observed_at : null; "
    '$label := $exists($unavailable) ? "UNAVAILABLE" : '
    '$exists($stale) ? "STALE" : $exists(snapshots[state = "empty"]) ? "EMPTY" : '
    '$count(snapshots[state = "fresh"]) = $count(snapshots) ? "FRESH" : "N/A"; '
    '$status := $label = "UNAVAILABLE" ? "Catalog unavailable" : '
    '$label = "EMPTY" ? "No runs for the selected scope" : '
    '$label = "STALE" ? "Stale catalog" : '
    '$label = "FRESH" ? "Fresh catalog" : "Catalog status pending"; '
    '$time := $seen ? $replace($substring($seen, 0, 16), "T", " ") & " UTC"; '
    '$detail := $time ? $status & " · last read " & $time : $status; '
    '$display := $label = "STALE" and $time ? $label & " · " & $time : $label; '
)
_CATALOG_AVAILABILITY_ROWS = _CATALOG_AVAILABILITY_FIELDS + (
    '[{"text":$display,"value":$detail}])'
)
_SELECTION_CATALOG_AVAILABILITY_ROWS = _CATALOG_AVAILABILITY_FIELDS + (
    '$failed := selection.state = "unavailable"; '
    '$reason := "Selection check unavailable (" & selection.reason & ") · " & $detail; '
    '[{"text":$failed ? "CHECK UNAVAILABLE" : $display,'
    '"value":$failed ? $reason : $detail}])'
)
_SELECTED_CONTEXT_ROWS = (
    '($snapshot := {"selected":selected,"requested":requested,"state":state,"reason":reason}; '
    '[{"text":"Selection","value":$string($snapshot)}])'
)
_SELECTED_CONTEXT_EMPTY = (
    '{"state":"pending","requested":{"pipeline":"All","run_id":"-"}}'
)
SELECTOR_COLUMNS = [
    {"selector": field, "text": f"__{field}", "type": "string"}
    for field in ("text", "value")
]


def render_run_catalog_badge(*, retry_href: str) -> str:
    """Expose one catalog status and a same-scope manual retry."""
    label = "${selector_catalog_availability:text}"
    detail = "${selector_catalog_availability:raw}"
    # Right-aligned status + Retry slot on desktop (w=24); wraps cleanly to the
    # second line inside the h=2 rail at narrow/200% viewports while the outer
    # rail keeps the 100px top-right reserve for Grafana's floating toolbar.
    return (
        '<div class="bioetl-run-catalog" '
        'style="display:flex;align-items:center;gap:6px;margin-left:auto;max-width:100%">'
        '<span class="bioetl-run-catalog-status" role="status" '
        f'title="{detail}" aria-label="{detail}" '
        'style="display:inline-block;min-width:72px;padding:1px 6px;'
        "box-sizing:border-box;align-self:center;"
        "text-align:center;white-space:normal;"
        "font:600 16px/18px Arial,Liberation Sans,sans-serif;"
        'border:1px solid currentColor;border-radius:4px">'
        f"{label}</span>"
        '<a class="bioetl-run-catalog-retry" aria-label="Retry catalog" '
        'title="Retry catalog while preserving the selected run and time range" '
        f'href="{retry_href}" target="_top" '
        'style="display:inline-block;padding:2px 4px;align-self:center;'
        "box-sizing:border-box;border-radius:4px;"
        "font:600 16px/20px Arial,Liberation Sans,sans-serif;"
        'text-decoration:underline">Retry</a></div>'
    )


def _catalog_snapshot_variable(selector: dict, query: dict, *, name: str) -> dict:
    """Read the status and options for one selector from the same response."""
    infinity = query["infinityQuery"]
    if _DASHBOARD_SNAPSHOT_FLAG not in infinity["url"]:
        infinity["url"] += "&" + _DASHBOARD_SNAPSHOT_FLAG
    infinity["root_selector"] = RUN_CATALOG_SNAPSHOT_ROWS
    current = {"selected": True, "text": "N/A", "value": _RUN_CATALOG_EMPTY}
    return {
        "name": name,
        "type": "query",
        "datasource": deepcopy(selector["datasource"]),
        "definition": infinity["url"],
        "description": "Options and catalog availability from one scoped response.",
        "query": query,
        "refresh": selector["refresh"],
        "hide": 2,
        "skipUrlSync": True,
        "allowCustomValue": False,
        "current": current,
        "options": [dict(current)],
    }


def _stamp_catalog_snapshot(
    variables: list[dict],
    selector: dict,
    previous: dict | None,
    *,
    name: str,
    options_rows: str,
) -> dict | None:
    query = selector.get("query")
    if not isinstance(query, dict) or "infinityQuery" not in query:
        return None
    infinity = query["infinityQuery"]
    if infinity.get("source") == "inline":
        if previous is None:
            return None
        query = previous["query"]
    if (
        not query["infinityQuery"]
        .get("url", "")
        .startswith("/ops/control-plane/filter-options?")
    ):
        return None

    snapshot = _catalog_snapshot_variable(selector, deepcopy(query), name=name)
    variables.insert(variables.index(selector), snapshot)
    data = "${" + name + ":raw}"
    infinity.update(source="inline", url="", data=data, root_selector=options_rows)
    infinity.pop("url_options", None)
    selector["definition"] = data
    selector["regex"] = ""
    if selector["name"] == "run_id":
        selector["allowCustomValue"] = True
    return snapshot


def _catalog_availability(snapshots: list[dict], *, selected_context: bool) -> dict:
    """Summarize selector responses without reading the catalog again."""
    status = deepcopy(snapshots[0])
    catalog_data = ",".join("${" + snapshot["name"] + ":raw}" for snapshot in snapshots)
    data = '{"snapshots":[' + catalog_data + "]"
    if selected_context:
        data += ',"selection":${selected_context_snapshot:raw}'
    infinity = status["query"]["infinityQuery"]
    infinity.update(
        source="inline",
        url="",
        data=data + "}",
        root_selector=(
            _SELECTION_CATALOG_AVAILABILITY_ROWS
            if selected_context
            else _CATALOG_AVAILABILITY_ROWS
        ),
    )
    infinity.pop("url_options", None)
    current = {"selected": True, "text": "N/A", "value": "Catalog status pending"}
    status.update(
        name=CATALOG_AVAILABILITY_VARIABLE,
        definition=infinity["data"],
        description="Combined availability of the visible catalog selectors.",
        current=current,
        options=[dict(current)],
    )
    return status


def _stamp_requested_identity_variable(variable: dict) -> None:
    """Project one identity field from the same selection snapshot as its sibling."""
    field = "pipeline" if variable["name"] == "selected_pipeline" else "run_id"
    empty = "unknown" if field == "pipeline" else "-"
    usable = f'$exists($v) and $v != "" and $v != "{empty}"'
    if field == "pipeline":
        usable += ' and $not($lowercase($string($v)) in ["all", "$__all", ".*", "-"])'
    data = "${selected_context_snapshot:raw}"
    infinity = variable["query"]["infinityQuery"]
    infinity.update(
        source="inline",
        url="",
        data=data,
        root_selector=(
            f"($v := selected.{field}; $id := {usable} "
            f"? $v : requested.{field}; "
            '[{"text":$string($id),"value":$string($id)}])'
        ),
    )
    infinity.pop("url_options", None)
    variable.update(
        definition=data,
        description=(
            "Resolved saved-run identity from the shared snapshot. "
            "When unavailable, use the original request without claiming evidence."
        ),
    )


def _stamp_selected_context(variables: list[dict], by_name: dict[str, dict]) -> bool:
    if not {"selected_pipeline", "selected_run_id"} <= by_name.keys():
        return False
    run_id = by_name["selected_run_id"]
    snapshot = deepcopy(by_name.get(SELECTED_CONTEXT_VARIABLE, run_id))
    infinity = snapshot["query"]["infinityQuery"]
    url = infinity.get("url", "").replace("&allow_stale=1", "")
    if not url.startswith("/ops/control-plane/selector-context?"):
        return False
    if _DASHBOARD_SNAPSHOT_FLAG not in url:
        url += "&" + _DASHBOARD_SNAPSHOT_FLAG
    infinity.update(url=url, root_selector=_SELECTED_CONTEXT_ROWS)
    current = {"selected": True, "text": "Selection", "value": _SELECTED_CONTEXT_EMPTY}
    snapshot.update(
        name=SELECTED_CONTEXT_VARIABLE,
        label="Selected Run Context",
        allowCustomValue=False,
        definition=url,
        description="Both identity variables and their availability use this response.",
        current=current,
        options=[dict(current)],
    )
    variables.insert(variables.index(run_id), snapshot)
    _stamp_requested_identity_variable(run_id)
    _stamp_requested_identity_variable(by_name["selected_pipeline"])
    return True


def _stamp_http_selector_columns(variable: dict) -> None:
    query = variable.get("query")
    if not isinstance(query, dict):
        return
    infinity = query.get("infinityQuery", {})
    url = infinity.get("url", "")
    if not url.startswith("/ops/control-plane/filter-options?"):
        return
    url = url.replace("response_shape=list", "response_shape=options")
    if "allow_stale=" not in url:
        url += "&allow_stale=1"
    url = url.replace("&label_style=plain", "")
    infinity["url"] = url
    infinity["parser"] = "backend"
    infinity["root_selector"] = SELECTOR_ROWS
    infinity["columns"] = deepcopy(SELECTOR_COLUMNS)
    variable["definition"] = url
    description = variable.get("description", "")
    for sentence in (
        " A [STALE catalog] label identifies an option served from a stale "
        "catalog snapshot; it does not describe source-data freshness.",
        " A [STALE catalog] label indicates a stale catalog snapshot, "
        "not source-data freshness.",
    ):
        description = description.replace(sentence, "")
    if description:
        variable["description"] = description


def stamp_selector_columns(payload: dict[str, object]) -> None:
    """Keep Infinity variable frames typed even when the catalog is empty."""
    variables = payload.get("templating", {}).get("list", [])
    by_name = {variable["name"]: variable for variable in variables}
    generated = {
        *SCOPE_CATALOG_VARIABLES.values(),
        CATALOG_AVAILABILITY_VARIABLE,
        SELECTED_CONTEXT_VARIABLE,
    }
    variables[:] = [
        variable for variable in variables if variable["name"] not in generated
    ]
    for variable in variables:
        _stamp_http_selector_columns(variable)
    selected_context = _stamp_selected_context(variables, by_name)

    snapshots = []
    for selector, name in SCOPE_CATALOG_VARIABLES.items():
        if selector in by_name:
            snapshot = _stamp_catalog_snapshot(
                variables,
                by_name[selector],
                by_name.get(name),
                name=name,
                options_rows=(
                    RUN_EXPLORER_OPTIONS_ROWS
                    if selector == "run_id"
                    and payload.get("uid") == "bioetl-run-explorer-v1"
                    else CATALOG_OPTIONS_ROWS
                ),
            )
            if snapshot is not None:
                snapshots.append(snapshot)
    if snapshots:
        variables.append(
            _catalog_availability(snapshots, selected_context=selected_context)
        )
