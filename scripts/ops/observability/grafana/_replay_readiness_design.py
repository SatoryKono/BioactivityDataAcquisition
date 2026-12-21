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
        "SELECT RUN requests an explicit Run ID; UNKNOWN means the reply lacks required "
        "anchor evidence. P0 is critical where applicable. Parent Run and Manifest IDs "
        "apply to replay runs; composite identity applies to composite runs. "
        "Not applicable means the run does not require that anchor. "
        "A valid empty response shows No anchor evidence returned. "
        "A query error shows SOURCE TIMEOUT or SOURCE ERROR. Retry the evidence query. "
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
            "(status = 'scope_resolve_timeout' or status = 'evidence_build_timeout') ? "
            "[{'status':'SOURCE TIMEOUT','label':'Identity anchors',"
            "'value_full':'Retry the evidence query','present':null}] : "
            "(status = 'QUERY ERROR' or summary.overall_status = 'QUERY ERROR') ? "
            "[{'status':'SOURCE ERROR','label':'Identity anchors',"
            "'value_full':'Retry the evidence query','present':null}] : "
            "(status = 'SELECT RUN' or summary.overall_status = 'SELECT RUN') ? "
            "[{'status':'SELECT RUN','label':'Run selection','present':null,"
            f"'value_full':'{select_run_action}','why':'Exact run required'}}] : "
            "($count(rows) > 0 ? [$map(rows^(present ? 1 : 0, priority, name), "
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
    trust_target = panels[9418]["targets"][0]
    # The exact-run endpoint emits donor rows for SELECT RUN and unavailable states.
    # Reuse them so Dashboard datasource consumers receive the same frame types.
    trust_target.update(parser="backend", root_selector=_CP_DONOR)
    trust_target.pop("uql", None)


def apply_trust_action_display(payload: dict) -> None:
    """Only materialize a linked Action field when a saved reason exists."""
    trust = next(p for p in payload["panels"] if p.get("id") == 9418)
    expression = (
        '[presentation_trust.($base := $sift($, function($v,$k){$k != "trust_reasons_action"}); '
        '$merge([$base, ($type(reasons_count)="number" ? reasons_count > 0 : false) ? {"trust_reasons_action":"View trust reasons"} : '
        '{"trust_action_note": reasons_count = 0 ? "No trust issues" : "Not assessed"}]))]'
    )
    trust["targets"][0].update(
        parser="uql",
        root_selector="",
        uql='parse-json | jsonata "' + expression.replace('"', '\\"') + '"',
    )
    for transform in trust["transformations"]:
        options = transform["options"]
        if transform["id"] == "filterFieldsByName":
            names = options["include"]["names"]
            if "trust_action_note" not in names:
                names.append("trust_action_note")
        if transform["id"] == "organize":
            options["renameByName"].pop("trust_reasons_action", None)
            options["indexByName"]["trust_action_note"] = 4
    overrides = trust["fieldConfig"]["overrides"]
    if any(item["matcher"].get("options") == "Action" for item in overrides):
        overrides[:] = [
            item
            for item in overrides
            if item["matcher"].get("options") != "trust_reasons_action"
        ]
    for item in overrides:
        if item["matcher"].get("options") == "Action":
            item["matcher"]["options"] = "trust_reasons_action"
            item["properties"].append({"id": "displayName", "value": "Action"})
    overrides[:] = [
        item
        for item in overrides
        if item["matcher"].get("options") != "trust_action_note"
    ]
    overrides.append(
        {
            "matcher": {"id": "byName", "options": "trust_action_note"},
            "properties": [
                {"id": "displayName", "value": "Action"},
                {"id": "links", "value": []},
            ],
        }
    )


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
