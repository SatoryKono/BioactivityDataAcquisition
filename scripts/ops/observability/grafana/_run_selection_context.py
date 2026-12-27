"""First-screen provenance for automatic and explicit run selection (LA-12)."""

from __future__ import annotations

# Share the offset-safe parser with Incident; never compare missing dates.
_OPERATOR_TIME_UNIT = "time:YYYY-MM-DD HH:mm"
_READ_AT = "Read at"
_SAVED_AT = "Saved at"
_SAVED_AGE = "Saved age"
_CELL_OPTIONS = "custom.cellOptions"
_CUSTOM_MIN_WIDTH = "custom.minWidth"
_WRAP_TEXT = "custom.wrapText"
_CUSTOM_WIDTH = "custom.width"

_TIMESTAMP_SECONDS = (
    "$secs := function($t){( "
    "$tail := $substring($t, 19); "
    "$rest := $substring($tail, 0, 1) = '.' ? $substringAfter($tail, '.') : ''; "
    "$zone := $contains($rest, 'Z') ? 'Z' : ($contains($rest, 'z') ? 'z' : "
    "($contains($rest, '+') ? '+' : '-')); "
    "$digits := $rest != '' ? $substringBefore($rest, $zone) : ''; "
    "$frac := $digits != '' ? $number('0.' & $digits) : 0; "
    "$sign := $contains($tail, '+') ? 1 : ($contains($tail, '-') ? -1 : 0); "
    "$off := $sign = 0 ? '' : ($contains($tail, '+') ? $substringAfter($tail, '+') : "
    "$substringAfter($tail, '-')); "
    "$oh := $off != '' ? $number($substring($off, 0, 2)) : 0; "
    "$om := $length($off) >= 4 ? $number($substring($off, $contains($off, ':') ? 3 : 2, 2)) : 0; "
    "$toMillis($substring($t, 0, 10))/1000 + $number($substring($t,11,2))*3600 "
    "+ $number($substring($t,14,2))*60 + $number($substring($t,17,2)) + $frac "
    "- $sign * ($oh*3600 + $om*60) )}; "
)

RUN_SELECTION_CONTEXT = (
    '($requested := "${run_id:percentencode}"; '
    "$auto := $requested in ['', '-', 'All', '$__all', '%24__all', '__all', '*', '%2A']; "
    "$hasRun := $type(run_id) = 'string' and run_id != '' and run_id != '-'; "
    '$requestedPipeline := "${pipeline:percentencode}"; '
    "$identityPipelineAll := $requestedPipeline in ['', 'All', '$__all', '%24__all', '.*', '*', '%2A', '.%2A']; "
    "$identityPipelineMismatch := $hasRun and $type(pipeline) = 'string' and $not($identityPipelineAll) "
    "and $encodeUrlComponent(pipeline) != $requestedPipeline; "
    "$savedAt := summary[0].evaluation_at; "
    + _TIMESTAMP_SECONDS
    + "$savedMillis := $type($savedAt) = 'string' ? ($savedAt != '' ? $secs($savedAt) * 1000 : null) : null; "
    "$savedAge := $type($savedMillis) = 'number' ? ($savedMillis <= $millis() "
    "? $floor(($millis() - $savedMillis) / 1000) : null) : null; "
    "[{'_bioetl_frame':'selection_context', "
    "'context': reason = 'exact_run_required' ? 'SELECT RUN' : "
    "$auto ? ($hasRun ? 'AUTO · latest run in scope' : "
    "(reason = 'no_runs_in_scope' ? 'NO RUN · empty scope' : 'Context unavailable')) "
    ": (reason = 'identity_mismatch' "
    "? ($identityPipelineAll ? 'EXPLICIT · Run identity mismatch — inspect evidence' "
    ": 'EXPLICIT · Run identity mismatch — check Pipeline or choose All') "
    ": ($identityPipelineMismatch ? 'EXPLICIT · Pipeline mismatch — choose All' "
    ": (reason = 'run_not_found' and $not($identityPipelineAll) "
    "? 'EXPLICIT · Run not found in Pipeline — choose All' : 'EXPLICIT · Run ID'))), "
    "'run_id': $type(run_id) = 'string' ? run_id : $requested, "
    "'execution_state': $type(execution_state) = 'string' and execution_state != '' "
    "? execution_state : 'UNKNOWN', "
    "'verdict': $type(verdict) = 'string' and verdict != '' ? verdict : 'UNKNOWN', "
    "'context_checked_at': $now(), "
    "'saved_assessment_at': $exists($savedAt) ? $savedAt : null, "
    "'assessment_age_seconds': $savedAge, "
    "'evidence_freshness': ($cache := status_cache; "
    "$saved := summary[0].evaluation_at; "
    "($cache.state = 'fresh' ? 'Cache FRESH' : $cache.state = 'stale' ? 'Cache STALE' : 'Cache UNKNOWN') "
    "& ($type($cache.fresh_seconds)='number' ? ' (fresh < ' & $string($cache.fresh_seconds) & ' s)' : '') "
    "& '; saved ' & ($saved ? $substring($saved,0,10) & ' ' & $substring($saved,11,5) & ' ' & ($substring($saved,-1)='Z' ? 'UTC' : $substring($saved,-6)) : 'Not recorded'))}])"
)


def _shift_children(panel: dict, delta: int) -> None:
    for child in panel.get("panels", []):
        child["gridPos"]["y"] += delta
        _shift_children(child, delta)


def _stamp_selection_geometry(payload: dict, panel: dict) -> dict:
    """Keep the context card in its first-screen slot before later layout passes."""
    grid = dict(panel["gridPos"])
    if payload["uid"] == "bioetl-dq-v2":
        # Final DQ header geometry is stamped later; keep this pass from
        # parking identity below the fold or shrinking the context card.
        grid.update(x=0, y=0, w=14, h=4)
        by_id = {p["id"]: p for p in payload["panels"]}
        by_id[9402]["gridPos"].update(x=14, y=0, w=10, h=7)
        if 1000 in by_id:
            by_id[1000]["gridPos"].update(x=0, y=4, w=14, h=3)
        by_id[9406]["gridPos"].update(x=0, y=7, w=24, h=9)
        by_id[9403]["gridPos"].update(x=0, y=16, w=24, h=6)
        disclosure = by_id[9450]
        disclosure_delta = 22 - disclosure["gridPos"]["y"]
        disclosure["gridPos"]["y"] = 22
        _shift_children(disclosure, disclosure_delta)
        return grid
    grid["h"] = 5
    # Only the domains under the context banner move in this pass.
    next(p for p in payload["panels"] if p["id"] == 9002)["gridPos"].update(
        y=grid["y"] + grid["h"], h=8
    )
    return grid


def stamp_run_selection_context(payload: dict) -> None:
    """Replace the old static scope banner; retain its identity and layout slot."""
    panel_id = {"bioetl-overview-v2": 99, "bioetl-dq-v2": 9400}.get(payload.get("uid"))
    if panel_id is None:
        return
    panel = next(p for p in payload["panels"] if p.get("id") == panel_id)
    grid = _stamp_selection_geometry(payload, panel)
    panel.clear()
    panel.update(
        {
            "id": panel_id,
            "title": (
                "Review Selected Run Context"
                if payload["uid"] == "bioetl-dq-v2"
                else "Review Run Context"
            ),
            "type": "table",
            "gridPos": grid,
            "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
            "description": (
                "SELECTED RUN · SELECT RUN prompts for an exact Run ID. "
                "EXPLICIT keeps the requested Run ID "
                "and shows evidence for that run only. A concrete Pipeline limits the exact "
                "lookup. To retry across pipelines, set Pipeline to All while keeping Run ID. "
                "Context checked at is this Grafana query evaluation time, not run "
                "start, browser click, server cache load or catalog freshness. Refresh "
                "re-evaluates the displayed context. UNKNOWN is missing evidence; request failure "
                "is Source unavailable. This context assesses that run only, not a fleet verdict. "
                "TIME RANGE telemetry never proves this run. Empty is a coverage gap, "
                "not a pass. Backend failure indicates an unavailable source and must "
                "not be interpreted as an empty successful response."
            ),
            "targets": [
                {
                    "refId": "A",
                    "panelId": 9002 if payload["uid"] == "bioetl-overview-v2" else 9406,
                    "withTransforms": False,
                    "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
                }
            ],
            "options": {
                "showHeader": True,
                "cellHeight": "sm",
                "footer": {"show": False},
            },
            "fieldConfig": {
                "defaults": {
                    "noValue": "Not verified",
                    "custom": {
                        "align": "left",
                        "minWidth": 50,
                        "inspect": True,
                        "wrapText": False,
                        "cellOptions": {"type": "auto", "wrapText": False},
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": "Evidence freshness"},
                        "properties": [
                            {
                                "id": _CELL_OPTIONS,
                                "value": {"type": "color-text", "wrapText": False},
                            },
                            {
                                "id": "mappings",
                                "value": [
                                    {
                                        "type": "regex",
                                        "options": {
                                            "pattern": "^Cache STALE.*",
                                            "result": {"color": "orange"},
                                        },
                                    },
                                    {
                                        "type": "regex",
                                        "options": {
                                            "pattern": "^Cache UNKNOWN.*",
                                            "result": {"color": "gray"},
                                        },
                                    },
                                ],
                            },
                        ],
                    },
                    {
                        "matcher": {"id": "byName", "options": "Context checked at"},
                        "properties": [
                            {"id": "unit", "value": _OPERATOR_TIME_UNIT},
                        ],
                    },
                ],
            },
            "transformations": [
                {
                    "id": "filterByValue",
                    "options": {
                        "type": "include",
                        "match": "all",
                        "filters": [
                            {
                                "fieldName": "_bioetl_frame",
                                "config": {
                                    "id": "equal",
                                    "options": {"value": "selection_context"},
                                },
                            }
                        ],
                    },
                },
                {"id": "limit", "options": {"limitField": 1}},
                {
                    "id": "filterFieldsByName",
                    "options": {
                        "include": {
                            "names": [
                                "context",
                                "context_checked_at",
                                "evidence_freshness",
                            ]
                        }
                    },
                },
                {
                    "id": "convertFieldType",
                    "options": {
                        "conversions": [
                            {
                                "targetField": "context_checked_at",
                                "destinationType": "time",
                            }
                        ]
                    },
                },
                {
                    "id": "organize",
                    "options": {
                        "indexByName": {
                            "context": 0,
                            "context_checked_at": 1,
                            "evidence_freshness": 2,
                        },
                        "renameByName": {
                            "context": "Context",
                            "context_checked_at": "Context checked at",
                            "evidence_freshness": "Evidence freshness",
                        },
                    },
                },
            ],
            "links": [],
        }
    )
    _apply_saved_clock_projection(panel, panel_id)


def _configure_context_fields(panel: dict, *, overview: bool) -> None:
    """Project the saved clocks and preserve the raw query clock name on Overview."""
    names = [
        "context",
        "context_checked_at",
        "saved_assessment_at",
        "assessment_age_seconds",
    ]
    for transform in panel["transformations"]:
        options = transform["options"]
        if transform["id"] == "filterFieldsByName":
            options["include"]["names"] = names
        elif transform["id"] == "convertFieldType":
            options["conversions"].append(
                {"targetField": "saved_assessment_at", "destinationType": "time"}
            )
        elif transform["id"] == "organize":
            options["indexByName"] = {name: index for index, name in enumerate(names)}
            options["renameByName"] = dict(
                zip(
                    names,
                    [
                        "Context",
                        _READ_AT,
                        _SAVED_AT,
                        _SAVED_AGE,
                    ],
                    strict=True,
                )
            )
            if overview:
                del options["renameByName"]["context_checked_at"]


def _apply_saved_clock_projection(panel: dict, panel_id: int) -> None:
    """Show the saved assessment clock and its age instead of cache freshness."""
    overview = panel_id == 99
    _configure_context_fields(panel, overview=overview)
    context_time_unit = (
        "time:YYYY-MM-DD HH:mm [UTC]Z" if overview else _OPERATOR_TIME_UNIT
    )
    # Allow both clock columns to flex and wrap in the half-width Overview card.
    saved_age_width = 80 if overview else 84
    panel["fieldConfig"]["overrides"].extend(
        [
            {
                "matcher": {"id": "byName", "options": "Context"},
                "properties": [
                    {"id": _CUSTOM_MIN_WIDTH, "value": 70 if overview else 134},
                    {"id": _WRAP_TEXT, "value": True},
                    {
                        "id": _CELL_OPTIONS,
                        "value": {"type": "auto", "wrapText": True},
                    },
                ],
            },
            {
                "matcher": {
                    "id": "byName",
                    "options": "context_checked_at" if overview else _READ_AT,
                },
                "properties": [
                    {"id": "unit", "value": context_time_unit},
                    *([] if overview else [{"id": _CUSTOM_WIDTH, "value": 142}]),
                    {"id": _CUSTOM_MIN_WIDTH, "value": 72 if overview else 142},
                    {"id": _WRAP_TEXT, "value": True},
                    {
                        "id": _CELL_OPTIONS,
                        "value": {"type": "auto", "wrapText": True},
                    },
                ],
            },
            {
                "matcher": {"id": "byName", "options": _SAVED_AT},
                "properties": [
                    {"id": "unit", "value": context_time_unit},
                    {"id": "noValue", "value": "Not recorded"},
                    *([] if overview else [{"id": _CUSTOM_WIDTH, "value": 142}]),
                    {"id": _CUSTOM_MIN_WIDTH, "value": 72 if overview else 142},
                    {"id": _WRAP_TEXT, "value": True},
                    {
                        "id": _CELL_OPTIONS,
                        "value": {"type": "auto", "wrapText": True},
                    },
                ],
            },
            {
                "matcher": {
                    "id": "byName",
                    "options": _SAVED_AGE,
                },
                "properties": [
                    {"id": "unit", "value": "s"},
                    {"id": "noValue", "value": "Not recorded"},
                    {"id": "color", "value": {"mode": "fixed", "fixedColor": "text"}},
                    {"id": _CUSTOM_WIDTH, "value": saved_age_width},
                    {"id": _CUSTOM_MIN_WIDTH, "value": saved_age_width},
                    *([{"id": _WRAP_TEXT, "value": True}] if overview else []),
                ],
            },
        ]
    )
    panel["description"] += (
        " Saved at is the persisted assessment clock, and Saved age is elapsed time since that clock. "
        "No cadence or freshness threshold for the run's source data is provided by this endpoint: source freshness remains Not verified. "
        "The reader cache policy does not establish source freshness and is available only in raw context inspection."
    )
    _finalize_selection_panel(panel, panel_id)


def _finalize_selection_panel(panel: dict, panel_id: int) -> None:
    if panel_id == 99:
        panel["description"] += (
            " context_checked_at is the query evaluation clock. Both clocks display the effective UTC offset. "
            "The saved run's start clock is shown in Review Run Identity."
        )
        return
    if panel_id != 9400:
        return
    panel["description"] += (
        " EXPLICIT is the selection context, not a success verdict. "
        "Saved age is elapsed evidence age, not source freshness."
    )
    # Drop overrides for columns this card no longer displays.
    panel["fieldConfig"]["overrides"] = [
        override
        for override in panel["fieldConfig"]["overrides"]
        if override.get("matcher", {}).get("options")
        in {"Context", _READ_AT, _SAVED_AT, _SAVED_AGE}
    ]
    # Keep the four field labels and values visible without a table header.
    panel["type"] = "stat"
    panel["fieldConfig"]["defaults"]["color"] = {"mode": "thresholds"}
    panel["options"] = {
        "graphMode": "none",
        "orientation": "vertical",
        "wideLayout": True,
        "textMode": "value_and_name",
        "text": {"titleSize": 14, "valueSize": 16},
        "colorMode": "value",
        "reduceOptions": {
            "calcs": ["lastNotNull"],
            "fields": "/.*/",
            "values": False,
        },
    }
