"""Compact replay verdict with a separate, readable evidence table."""

from copy import deepcopy


REPLAY_SELECT_RUN = "SELECT RUN"
REPLAY_NEXT_ACTION = {
    REPLAY_SELECT_RUN: "Choose a Run ID in Run Explorer",
    "READY": "Review the passed checks before replay",
    "BLOCKED": "Resolve failed checks before replay",
    "INSUFFICIENT": "Review unverified checks and recover missing evidence",
    "UNSUPPORTED": "Review the supported replay modes",
    "QUERY ERROR": "Retry the evidence query",
}


def _map_replay_values(panel: dict, field: str, values: dict[str, str]) -> None:
    """Add display mappings while preserving the donor values and sort order."""
    overrides = panel["fieldConfig"]["overrides"]
    matcher = {"id": "byName", "options": field}
    override = next((item for item in overrides if item["matcher"] == matcher), None)
    if override is None:
        override = {"matcher": matcher, "properties": []}
        overrides.append(override)
    properties = override["properties"]
    properties[:] = [prop for prop in properties if prop["id"] != "mappings"]
    properties.append(
        {
            "id": "mappings",
            "value": [
                {
                    "type": "value",
                    "options": {key: {"text": value} for key, value in values.items()},
                }
            ],
        }
    )


def _bind_anchor_scope(evidence: dict) -> None:
    """Drop a retained frame as soon as the selected Run ID changes."""
    target = evidence["targets"][0]
    # Timeout responses can lack selected_run_id. Bind only the diagnostic
    # placeholder to the request. A real anchor needs the source's own ID.
    target["root_selector"] = (
        '($scope := selected_run_id; $requested := "${run_id:percentencode}"; '
        "[$map((" + target["root_selector"] + "), function($row){"
        "$merge([$row, {'context_run_id': $scope ? $encodeUrlComponent($scope) : "
        "($row.status = 'SELECT RUN' ? '-' : ($row.status in "
        "['SOURCE TIMEOUT','SOURCE ERROR','SOURCE QUEUE','TELEMETRY MISSING','UNKNOWN'] "
        "? $requested : null))}])})])"
    )
    field = "context_run_id"
    guard = {
        "fieldName": field,
        "config": {"id": "equal", "options": {"value": "${run_id:percentencode}"}},
    }
    transforms = evidence["transformations"]
    transforms[:] = [
        t
        for t in transforms
        if not (
            t["id"] == "filterByValue"
            and any(f.get("fieldName") == field for f in t["options"]["filters"])
        )
    ]
    transforms.insert(
        0,
        {
            "id": "filterByValue",
            "options": {"type": "include", "match": "all", "filters": [guard]},
        },
    )


def stamp_exact_replay_queries(payload: dict) -> None:
    """Retain approved backend exact-run guards after legacy layout passes."""
    if payload.get("uid") != "bioetl-control-plane-v1":
        return
    from scripts.ops.observability.grafana.apply_phase25_srs_prr_budget import _CP_DONOR

    select_run_action = REPLAY_NEXT_ACTION[REPLAY_SELECT_RUN]

    panels = {panel["id"]: panel for panel in payload["panels"]}
    checks = panels[9423]
    # Fixed-height rows keep blockers visible. Pagination retains every check.
    checks["fieldConfig"]["defaults"]["custom"].update(
        wrapText=False, cellOptions={"type": "auto", "wrapText": False}
    )
    _map_replay_values(checks, "Result", {"n/a": "Not applicable"})
    _map_replay_values(
        checks,
        "Reason",
        {
            "exact_run_required": select_run_action,
            "deadline_exceeded": "Source timeout · retry the evidence query",
            "capacity_exhausted": "Source busy · retry the evidence query",
            "shutting_down": "Source busy · retry the evidence query",
            "request_failed": "Source error · retry the evidence query",
            "source_run_not_a_replay": "Source run is not a replay (source_run_not_a_replay)",
        },
    )
    evidence = panels[9408]
    _map_replay_values(evidence, "Result", {"N/A": "Not applicable"})
    evidence["description"] = (
        "SELECTED RUN · Identity anchors, missing first. Presence is not verification. "
        "Missing P0 anchors lead the list. Non-applicable anchors come last. "
        "SELECT RUN requests an explicit Run ID; UNKNOWN means the reply lacks required "
        "anchor evidence. P0 is critical where applicable. Parent Run and Manifest IDs "
        "apply to replay runs; composite identity applies to composite runs. "
        "Not applicable means the run does not require that anchor. "
        "Empty is a coverage gap. No anchor evidence returned means UNKNOWN. "
        "TELEMETRY MISSING means the selected run has no manifest. "
        "A datasource error shows SOURCE ERROR. Retry the evidence query after "
        "SOURCE TIMEOUT, SOURCE QUEUE or SOURCE ERROR. "
        "Exact Replay "
        "Checks determines readiness. Inspect a value to copy it in full. Exact Run ID "
        "selects evidence; the Workflow filter only narrows the run catalog. Catalog "
        "freshness does not establish evidence freshness."
    )
    evidence["fieldConfig"]["defaults"]["noValue"] = "—"
    evidence_target = evidence["targets"][0]
    evidence_target.update(
        parser="backend",
        root_selector=(
            "(status in ['scope_resolve_timeout','evidence_build_timeout'] or "
            "(status = 'unavailable' and reason = 'deadline_exceeded')) ? "
            "[{'status':'SOURCE TIMEOUT','label':'Identity anchors',"
            "'value_full':'Retry the evidence query','present':null}] : "
            "(status = 'unavailable' and reason in ['capacity_exhausted','shutting_down']) ? "
            "[{'status':'SOURCE QUEUE','label':'Identity anchors',"
            "'value_full':'Retry the evidence query','present':null}] : "
            "(status in ['unavailable','QUERY ERROR'] or summary.overall_status = 'QUERY ERROR') ? "
            "[{'status':'SOURCE ERROR','label':'Identity anchors',"
            "'value_full':'Retry the evidence query','present':null}] : "
            "summary.overall_status = 'TELEMETRY MISSING' ? "
            "[{'status':'TELEMETRY MISSING','label':'Run identity','present':null,"
            "'value_full':'Check the Run ID and saved manifest'}] : "
            "(status = 'SELECT RUN' or summary.overall_status = 'SELECT RUN') ? "
            "[{'status':'SELECT RUN','label':'Run selection','present':null,"
            f"'value_full':'{select_run_action}','why':'Exact run required'}}] : "
            "($count(rows) > 0 ? [$map(rows^(status = 'N/A' ? 2 : (present ? 1 : 0), "
            "priority, name), "
            "function($row){$merge([$row, {'why': $row.status = 'N/A' ? "
            "($row.name in ['replay_of_run_id','replay_of_manifest_id'] ? "
            "'Applies only to replay runs' : "
            "($row.name in ['composite_run_identity','component_run_ids','cross_validation_rule_ids'] ? "
            "'Applies only to composite runs' : $row.why)) : $row.why}])})] : "
            "[{'status':'UNKNOWN','label':'Identity anchors',"
            "'value_full':'No anchor evidence returned','present':null}])"
        ),
    )
    evidence_target.pop("uql", None)
    _bind_anchor_scope(evidence)
    trust_target = panels[9418]["targets"][0]
    # The exact-run endpoint emits donor rows for SELECT RUN and unavailable states.
    # Reuse them so Dashboard datasource consumers receive the same frame types.
    trust_target.update(parser="backend", root_selector=_CP_DONOR)
    trust_target.pop("uql", None)


TRUST_ROWS = (
    "[presentation_trust.($base := $sift($, function($v,$k){$k != 'trust_reasons_action'}); "
    "$merge([$base, {'reasons_text': trust_status = 'SELECT RUN' ? 'Choose a Run ID in Run Explorer' "
    ": (reasons_text ? reasons_text : (reasons_count = 0 ? 'No trust issues' : 'Not assessed')), "
    "'run_id': $$.run_id, '_bioetl_frame': 'trust'}]))]"
)


def apply_trust_action_display(payload: dict) -> None:
    """Expose saved reasons through native cell inspection on the selected run."""
    trust = next(p for p in payload["panels"] if p.get("id") == 9418)
    trust["targets"][0].update(
        parser="uql", root_selector="", uql=f'parse-json | jsonata "{TRUST_ROWS}"'
    )
    overrides = trust["fieldConfig"]["overrides"]
    overrides[:] = [
        item
        for item in overrides
        if item["matcher"].get("options")
        not in ("Action", "trust_reasons_action", "trust_action_note")
    ]
    trust["links"] = [
        link
        for link in trust.get("links", [])
        if "viewPanel=9418" not in link.get("url", "")
    ]


def configure_replay_verdict_display(card: dict) -> None:
    """Pass one named verdict field to Stat, retaining its recorded explanation."""
    card["options"].update(
        textMode="value_and_name",
        colorMode="value",
        reduceOptions={"values": False, "calcs": ["lastNotNull"], "fields": "/.*/"},
    )
    card["fieldConfig"]["overrides"] = []
    card["transformations"] = [
        {
            "id": "filterFieldsByName",
            "options": {"include": {"names": ["status_display", "explanation"]}},
        },
        {
            "id": "rowsToFields",
            "options": {
                "mappings": [
                    {"fieldName": "explanation", "handlerKey": "field.name"},
                    {"fieldName": "status_display", "handlerKey": "field.value"},
                ]
            },
        },
    ]


def apply_replay_readiness_design(payload: dict) -> None:
    if payload.get("uid") != "bioetl-control-plane-v1":
        return
    panels = payload["panels"]
    card = next((p for p in panels if p.get("id") == 9422), None)
    row = next((p for p in panels if p.get("id") == 902), None)
    if card is None:
        return
    card.update(type="stat", title="Review Exact Replay Readiness")
    from scripts.ops.observability.grafana._source_ui_states import (
        SOURCE_FAILURE_COPY,
        stamp_source_ui_value_map,
    )

    card["description"] = (
        "SELECTED RUN · Saved exact-replay assessment, not CURRENT health. "
        "OK/WARN/CRIT palette: READY=OK, INSUFFICIENT=WARN, BLOCKED=CRIT. "
        "UNSUPPORTED/UNKNOWN/INCOMPLETE use neutral text. SELECT RUN means no Run ID is "
        "selected. "
        + SOURCE_FAILURE_COPY
        + " UNKNOWN means no assessed value, never READY. Open replay checks for basis."
        " Occurrence-only versus semantic drift still requires exact-run evidence;"
        " current write-risk telemetry is not proof for this run."
        " This saved assessment does not authorize replay."
    )
    card["options"] = {
        "orientation": "horizontal",
        "textMode": "value_and_name",
        "colorMode": "value",
        "graphMode": "none",
        "justifyMode": "center",
        "text": {"valueSize": 28, "titleSize": 16},
    }
    # Prefer status_display (F-03 TIMEOUT/QUEUE/ERROR) so QUERY ERROR→SOURCE ERROR
    # value maps do not collapse distinct source failures. Canonical verdict stays
    # in the frame for contracts; the card renders the presentation label.
    colors = {
        "READY": "green",
        "BLOCKED": "red",
        "INSUFFICIENT": "orange",
        "UNSUPPORTED": "gray",
        REPLAY_SELECT_RUN: "gray",
        "QUERY ERROR": "red",
        "UNKNOWN": "gray",
        "INCOMPLETE": "gray",
    }
    value_options = {
        state: {
            "text": state,
            "color": color,
        }
        for state, color in colors.items()
    }
    stamp_source_ui_value_map(value_options)
    card["fieldConfig"] = {
        "defaults": {
            "unit": "none",
            "noValue": "UNKNOWN",
            "mappings": [
                {
                    "type": "value",
                    "options": value_options,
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
    }
    configure_replay_verdict_display(card)
    card["links"] = [
        {
            "title": "Review Exact Replay Checks",
            "includeVars": False,
            "url": "/d/bioetl-control-plane-v1/2-replay-readiness?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&viewPanel=9423&${__url_time_range}",
            "targetBlank": False,
        }
    ]
    card["fieldConfig"]["defaults"]["links"] = deepcopy(card["links"])
    if row is None:
        return
    children = row.setdefault("panels", [])
    children[:] = [p for p in children if p.get("id") != 9423]
    target = deepcopy(card["targets"][0])
    target["root_selector"] = "replay_checks"
    bottom = max(
        (p["gridPos"]["y"] + p["gridPos"]["h"] for p in children),
        default=row["gridPos"]["y"] + 1,
    )
    children.append(
        {
            "id": 9423,
            "type": "table",
            "title": "Review Exact Replay Checks",
            "description": (
                "SELECTED RUN · One row per readiness check for this Run ID. "
                "Fail blocks replay. Unknown is not a pass. "
                "Valid-empty check output stays VALID EMPTY. " + SOURCE_FAILURE_COPY
            ),
            "datasource": card["datasource"],
            "targets": [target],
            "gridPos": {"x": 0, "y": bottom, "w": 24, "h": 8},
            "options": {
                "showHeader": True,
                "cellHeight": "lg",
                "footer": {"show": False, "enablePagination": True},
            },
            "transformations": [
                {
                    "id": "organize",
                    "options": {
                        "indexByName": {
                            "code": 0,
                            "result": 1,
                            "reason": 2,
                            "evidence_ref": 3,
                        },
                        "renameByName": {
                            "code": "Check",
                            "result": "Result",
                            "reason": "Reason",
                            "evidence_ref": "Evidence reference",
                        },
                    },
                }
            ],
            "fieldConfig": {
                "defaults": {
                    "noValue": "—",
                    "custom": {
                        "align": "left",
                        "inspect": True,
                        "wrapText": True,
                        "cellOptions": {"type": "auto", "wrapText": True},
                    },
                },
                "overrides": [
                    {
                        "matcher": {"id": "byName", "options": "Check"},
                        "properties": [
                            {
                                "id": "mappings",
                                "value": [
                                    {
                                        "type": "value",
                                        "options": {
                                            "manifest_not_recorded": {
                                                "text": "manifest for this run was not recorded"
                                            }
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        }
    )
