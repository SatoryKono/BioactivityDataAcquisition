"""Incident alert history and comparison tables."""

from __future__ import annotations

from copy import deepcopy

_HIDDEN = "custom.hidden"
_WIDTH = "custom.width"
_HISTORY_KEY = "history_key"
_CLOCK_KEY = "alert_clock_key"
_SCOPE_FIELDS = (
    '"alertname","pipeline","provider","instance","job","severity","run_type","entity",'
    '"stage","invariant","event_type","operation","replay_capability","strict_requirement","status","drift_type","layer","ref_type","store","metric","anomaly_type","table","adapter","rule_group","workflow","reason","service","container","name","project","stack"'
)
_SCOPE_VARIABLE = "alert_history"
_CAPTION_VARIABLE = "alert_history_caption"
_HISTORY_TITLE = "Alert State History"
_RUNBOOK_LINK = {
    "title": "Open alert runbook",
    "url": (
        "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main"
        "/docs/05-operations/runbooks/${__data.fields.alert_runbook}.md"
    ),
    "targetBlank": True,
}
_HISTORY_LINK = (
    "/d/bioetl-incident-v1/5-incident-workspace?${workflow:queryparam}"
    "&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}"
    "&${provider:queryparam}&timezone=${__timezone}"
    "&var-alert_history=${__data.fields.history_key:percentencode}"
    "&viewPanel=2006&${__url_time_range}"
)
_ALERT_HISTORY_DESCRIPTION = (
    "TIME RANGE · Alert states in the selected raw alert scope, or all alerts. "
    "The heading shows the alert rule and the object recorded in its scope. "
    "FIRING and PENDING show observed alert samples. No alert sample in either "
    "row refers to that state; use the coverage row to interpret the interval. "
    "No active alerts requires recent self-scrapes and successful evaluations "
    "across the configured alert groups. Telemetry missing marks coverage gaps. "
    "Query errors use Grafana's panel error indicator. The minimum query step "
    "is 30 seconds and the dashboard uses browser time. Old scope links must be "
    "reopened from the current alert list."
)
_ALERT_TABLE_DESCRIPTION = (
    " Select an alert name to open its history with the same raw alert scope and period. "
    "Since shows the active start for the raw alert scope using "
    "the dashboard timezone (browser time). Source start time can be Unknown."
    " Docker alert history is scoped by project and stack. Reopen history from the "
    "matching current row to refresh links created before this scope extension."
)


def alert_history_key(expression: str) -> str:
    """Derive the row scope before changing presentation labels."""
    joined = f'label_join({expression},"{_HISTORY_KEY}",";",{_SCOPE_FIELDS})'
    return f'label_replace({joined},"{_HISTORY_KEY}","$1;v2","{_HISTORY_KEY}","(.*)")'


def _alert_clock_key(expression: str) -> str:
    return f'label_join({expression},"{_CLOCK_KEY}",";","{_HISTORY_KEY}","alertstate")'


def scope_current_alerts(expression: str) -> str:
    """Retain the raw identity for the activation time lookup."""
    scope = f'label_join({expression},"scope_object"," / ","pipeline","provider","run_type","entity","project","stack")'
    scope = f'label_replace({scope},"scope_object","$1","scope_object","(.*?)( / )+$")'
    scope = f'label_replace({scope},"scope_object","$1 / $2","scope_object","^(.*) /  / (.*)$")'
    return _alert_clock_key(scope)


def _active_since() -> str:
    # ALERTS_FOR_STATE records ActiveAt in Unix seconds. Match before grouping
    # so instances in different alert states cannot donate one another's time.
    active = "(ALERTS * ignoring(alertstate) group_left() ALERTS_FOR_STATE)"
    alert_clock = _alert_clock_key(alert_history_key(active))
    current = _alert_clock_key(alert_history_key("bioetl_incident_alert_priority"))
    return (
        f"((1000 * min by ({_CLOCK_KEY}) ({alert_clock})) "
        f"and on ({_CLOCK_KEY}) {current}) "
        f"or on ({_CLOCK_KEY}) (group by ({_CLOCK_KEY}) ({current}) * 0)"
    )


def _selected_history_key() -> str:
    # Grafana doublequote supplies a quoted PromQL string. Compare the original
    # scope literally, including dots in pipeline names or addresses.
    return 'label_replace(vector(1),"history_key",${alert_history:doublequote},"","")'


def _valid_history_selection() -> str:
    selected = _selected_history_key()
    return (
        f'(label_replace({selected},"valid_scope","1","history_key","(^$|.*;v2)") '
        'and on(valid_scope) label_replace(vector(1),"valid_scope","1","",""))'
    )


def _history_caption_query() -> str:
    """Resolve the display caption from the same raw scope as the history."""
    expr = (
        f'label_replace({_selected_history_key()},"caption","{_HISTORY_TITLE}","","")'
    )
    rule_and_object = "$1·$2"
    for pattern, caption in (
        ("([^;]+);.*", "$1"),
        ("([^;]+);;;;([^;]+);.*", rule_and_object),
        ("([^;]+);;;([^;]+);.*", rule_and_object),
        ("([^;]+);;([^;]+);.*", rule_and_object),
        ("([^;]+);([^;]+);.*", rule_and_object),
        ("([^;]+);([^;]+);([^;]+);.*", "$1·$2/$3"),
    ):
        expr = (
            f'label_replace({expr},"caption","{caption}","{_HISTORY_KEY}","{pattern}")'
        )
    return f"query_result({expr})"


def _focused_alerts(expression: str) -> str:
    keyed = alert_history_key(expression)
    scope = _selected_history_key()
    return (
        f"(({keyed} and on(history_key) {scope}) or "
        f"({keyed} and on() ({scope} and on(history_key) vector(1))))"
    )


def _recent_alerts(expression: str) -> str:
    return f"({expression} and (time() - timestamp(ALERTS) < 75))"


def _self_scrape() -> str:
    live = 'up{job="prometheus"}'
    return f"(max({live} and (time() - timestamp({live}) < 45)) == 1)"


def _history_coverage() -> str:
    return "(bioetl_alert_rules_coverage and (time() - timestamp(bioetl_alert_rules_coverage) < 45))"


def _update_field(
    panel: dict, field: str, values: dict, *, clear_width: bool = False
) -> None:
    overrides = panel["fieldConfig"]["overrides"]
    match = {"id": "byName", "options": field}
    item = next((item for item in overrides if item["matcher"] == match), None)
    if item is None:
        item = {"matcher": match, "properties": []}
        overrides.append(item)
    item["properties"] = [
        prop
        for prop in item["properties"]
        if prop["id"] not in values and not (clear_width and prop["id"] == _WIDTH)
    ]
    item["properties"].extend(
        {"id": key, "value": value} for key, value in values.items()
    )


def _alert_table(panel: dict, *, compact: bool) -> None:
    target = panel["targets"][0]
    if compact:
        since = {**deepcopy(target), "expr": _active_since(), "refId": "B"}
        panel["targets"] = [target, since]
    columns = (
        "severity",
        "alertstate",
        "alertname",
        "scope_object",
        "Value #B",
        "pipeline",
        "provider",
        "owner",
        "next_step",
    )
    primary_fields = (
        "severity",
        "alertstate",
        "alertname",
        "scope_object",
        "pipeline",
        "provider",
        "owner",
        "next_step",
        _HISTORY_KEY,
        "alert_runbook",
        "pipeline_context",
        "instance",
        "job",
    )
    indices = {
        name: index * 2 for index, name in enumerate((*columns, *primary_fields[8:]))
    }
    aliases = {f"{name} A": name for name in primary_fields}
    compact_excludes = (
        dict.fromkeys(("pipeline", "provider", "owner", "next_step"), True)
        if compact
        else {}
    )
    panel["transformations"] = [
        {"id": "joinByField", "options": {"byField": _CLOCK_KEY, "mode": "outer"}},
        {"id": "sortBy", "options": {"sort": [{"field": "Value", "desc": True}]}},
        {"id": "sortBy", "options": {"sort": [{"field": "Value #A", "desc": True}]}},
        {
            "id": "organize",
            "options": {
                "excludeByName": {
                    "Time": True,
                    "Time A": True,
                    "Time B": True,
                    "__name__": True,
                    "Value": True,
                    "Value #A": True,
                    **compact_excludes,
                    **dict.fromkeys(
                        (
                            field
                            for label in (
                                "run_type",
                                "entity",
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
                            )
                            for field in (label, f"{label} A")
                        ),
                        True,
                    ),
                },
                "indexByName": {
                    **indices,
                    **{alias: indices[name] + 1 for alias, name in aliases.items()},
                },
                "renameByName": {**aliases, "Value #B": "Since"},
            },
        },
    ]
    # Keep a panel-default incident runbook for the first-window alerts card.
    # Per-field history links stay on alertname; a static defaults link does not
    # invent a second per-row destination that needs a link menu.
    panel["fieldConfig"]["defaults"]["links"] = [
        {
            "title": "Open incident-response runbook",
            "url": (
                "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/"
                "docs/05-operations/runbooks/incident-response.md"
            ),
            "targetBlank": True,
        }
    ]
    _update_field(panel, "severity", {"links": [_RUNBOOK_LINK]})
    for field in (_HISTORY_KEY, _CLOCK_KEY, "pipeline_context"):
        _update_field(panel, field, {_HIDDEN: True})
    _update_field(
        panel,
        "alertname",
        {
            "custom.inspect": not compact,
            "links": [
                {
                    "title": "Open alert history",
                    "url": _HISTORY_LINK,
                    "targetBlank": False,
                    "includeVars": False,
                }
            ],
        },
    )
    _update_field(
        panel,
        "next_step",
        {"links": [_RUNBOOK_LINK]},
    )
    _update_field(
        panel,
        "Since",
        {
            "unit": "time:YYYY-MM-DD HH:mm",
            "displayName": "Since (dashboard time)",
            "noValue": "Unknown",
            "mappings": [{"type": "value", "options": {"0": {"text": "Unknown"}}}],
        },
    )
    _update_field(panel, "scope_object", {"displayName": "Pipeline / provider"})
    if compact:
        organize = panel["transformations"][-1]["options"]
        hidden = (
            *primary_fields[4:8],
            "alert_runbook",
            "pipeline_context",
            "instance",
            "job",
        )
        organize["excludeByName"].update(
            dict.fromkeys(
                (*hidden, *(f"{field} A" for field in hidden), _CLOCK_KEY), True
            )
        )
        _update_field(panel, "severity", {"links": []})
        panel["fieldConfig"]["defaults"]["custom"]["hidden"] = True
        _limit_comparison(panel)
        panel["description"] = panel["description"].replace(
            "All returned alerts remain available through pagination; the row count includes every alert.",
            "Shows the first three alerts. Open Browse Global Alerts for the complete list.",
        )
        for field, width in (
            ("severity", 88),
            ("alertstate", 96),
            ("alertname", 260),
            ("Since", 129),
        ):
            _update_field(panel, field, {_HIDDEN: False, _WIDTH: width})
        _update_field(panel, "scope_object", {_HIDDEN: False}, clear_width=True)
    else:
        _update_field(
            panel,
            "alertname",
            {_WIDTH: 300, "custom.cellOptions": {"type": "auto", "wrapText": True}},
        )
        _update_field(panel, "provider", {_WIDTH: 132})
    panel["description"] = panel["description"].removesuffix(_ALERT_TABLE_DESCRIPTION)
    panel["description"] += _ALERT_TABLE_DESCRIPTION
    if current := panel["options"].get("bioetlCurrentPresentation"):
        current["description"] = current["description"].removesuffix(
            _ALERT_TABLE_DESCRIPTION
        )
        current["description"] += _ALERT_TABLE_DESCRIPTION


def _limit_comparison(panel: dict) -> None:
    transforms = panel["transformations"]
    transforms[:] = [item for item in transforms if item["id"] != "limit"]
    transforms.append({"id": "limit", "options": {"limitField": 3}})
    panel["options"]["enablePagination"] = False
    panel["options"]["footer"]["enablePagination"] = False


def _stamp_alert_range(history: dict) -> None:
    target = history["targets"][0]
    active = _focused_alerts(
        _recent_alerts('ALERTS{alertname=~"BioETL.*",alertstate=~"firing|pending"}')
    )
    firing = _focused_alerts(
        _recent_alerts('ALERTS{alertname=~"BioETL.*",alertstate="firing"}')
    )
    pending = _focused_alerts(
        _recent_alerts('ALERTS{alertname=~"BioETL.*",alertstate="pending"}')
    )
    coverage = _history_coverage()
    scrape = _self_scrape()
    target["expr"] = (
        f"({firing} and on() {scrape}) or (({pending} * 2) and on() {scrape})"
    )
    target["interval"] = "30s"
    history["targets"] = [
        target,
        {
            **deepcopy(target),
            "refId": "B",
            "expr": (
                f"(((count({active}) > 0) * 0 + 3) or vector(4)) and on() ({coverage})"
                f" and on() {_valid_history_selection()}"
                f" or on() ((vector(1) unless on() {_valid_history_selection()}) * 0 + 6)"
                " or on() vector(5)"
            ),
            "legendFormat": "Alert history coverage",
        },
    ]
    defaults = history["fieldConfig"]["defaults"]
    # DASH-COPY-001 requires an empty-state token (UNKNOWN/empty/…) in noValue.
    defaults["noValue"] = "UNKNOWN · History unavailable"
    defaults["custom"]["axisWidth"] = 360
    overrides = history["fieldConfig"]["overrides"]
    event_match = {"id": "byFrameRefID", "options": "A"}
    overrides[:] = [
        override for override in overrides if override["matcher"] != event_match
    ]
    overrides.append(
        {
            "matcher": event_match,
            "properties": [{"id": "noValue", "value": "No alert sample"}],
        }
    )
    defaults["mappings"][0]["options"].update(
        {
            "3": {"text": "ALERT OBSERVED", "color": "blue"},
            "4": {"text": "No active alerts", "color": "green"},
            "5": {"text": "Telemetry missing", "color": "gray"},
            "6": {"text": "STALE LINK · Reopen alert", "color": "orange"},
        }
    )
    history["title"] = f"Track ${{{_CAPTION_VARIABLE}}}"
    history["description"] = _ALERT_HISTORY_DESCRIPTION
    history["links"] = [
        {
            "title": "Show history for all alerts",
            "url": (
                "/d/bioetl-incident-v1/5-incident-workspace?${workflow:queryparam}"
                "&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}"
                "&${provider:queryparam}&timezone=${__timezone}"
                "&var-alert_history=&viewPanel=2006&${__url_time_range}"
            ),
            "targetBlank": False,
            "includeVars": False,
        }
    ]


def apply_alert_history(dashboard: dict, panels: dict[int, dict]) -> None:
    """Link alert rows to a scoped range with explicit coverage."""
    # The fleet reads one timezone (#14303): browser time, like the other four
    # dashboards. UTC-native log and alert payloads keep their own field unit.
    dashboard["timezone"] = "browser"
    variables = dashboard["templating"]["list"]
    if not any(variable["name"] == _SCOPE_VARIABLE for variable in variables):
        variables.append(
            {
                "name": _SCOPE_VARIABLE,
                "label": "Alert history scope",
                "description": (
                    "Hidden scope key set by alert links. "
                    "An empty key shows all alerts for the selected period."
                ),
                "type": "textbox",
                "hide": 2,
                "query": "",
                "current": {"text": "", "value": ""},
                "skipUrlSync": False,
            }
        )
    caption = _history_caption_query()
    variables[:] = [item for item in variables if item["name"] != _CAPTION_VARIABLE]
    variables.append(
        {
            "name": _CAPTION_VARIABLE,
            "label": "Alert history caption",
            "type": "query",
            "datasource": {"type": "prometheus", "uid": "prometheus"},
            "hide": 2,
            "definition": caption,
            "query": {"query": caption, "refId": "StandardVariableQuery"},
            "regex": '/caption="([^"]+)"/',
            "refresh": 2,
            "skipUrlSync": True,
            "multi": False,
            "includeAll": False,
            "options": [],
            "current": {"text": _HISTORY_TITLE, "value": _HISTORY_TITLE},
            "description": "Display only. Derived from the exact history scope retained by alert links.",
        }
    )
    suspect = panels[2010]
    for field in (
        "Severity",
        "Event freshness",
        "owner",
        "next_step",
        "Pipeline",
        "Provider",
        "Details",
        "Domain",
        "action_dashboard_uid",
        "incident_scope",
        "route_pipeline",
        "action_scope",
    ):
        _update_field(suspect, field, {_HIDDEN: True})
    suspect["fieldConfig"]["defaults"]["custom"]["wrapHeaderText"] = False
    _update_field(
        suspect, "Object", {"displayName": "Scope / object"}, clear_width=True
    )
    _update_field(suspect, "Signal", {_WIDTH: 172})
    _update_field(suspect, "Action", {_WIDTH: 94})
    _update_field(suspect, "Confidence", {"displayName": "Verification"})
    organize = next(
        t["options"] for t in suspect["transformations"] if t["id"] == "organize"
    )
    columns = ("Rank", "object", "signal", "confidence", "action")
    names = dict.fromkeys(
        (*columns, *organize["indexByName"], *organize["renameByName"])
    )
    organize["indexByName"] = {name: index for index, name in enumerate(names)}
    comparison_metadata = (
        "freshness",
        "Value",
        "pipeline",
        "provider",
        "action_detail",
        "domain",
        "action_dashboard_uid",
        "owner",
        "next_step",
        "incident_scope",
        "route_pipeline",
    )
    excluded = organize["excludeByName"]
    for name in comparison_metadata:
        excluded.pop(name, None)
    excluded.update(dict.fromkeys(comparison_metadata, True))
    _limit_comparison(suspect)
    full_suspects = panels[22010]
    _update_field(full_suspects, "Severity", {_HIDDEN: False})
    full_suspects["transformations"] = deepcopy(full_suspects["transformations"])
    full_organize = next(
        t["options"] for t in full_suspects["transformations"] if t["id"] == "organize"
    )
    full_exclusions = full_organize["excludeByName"]
    routing_fields = {
        "action_dashboard_uid",
        "action_scope",
        "incident_scope",
        "route_pipeline",
        "route_context",
    }
    for field in comparison_metadata:
        if field not in routing_fields:
            full_exclusions.pop(field, None)
    full_exclusions.update(dict.fromkeys(routing_fields, True))
    full_exclusions["run_type"] = False
    run_type_label = "Run Type"
    full_organize["renameByName"]["run_type"] = run_type_label
    ordered = dict.fromkeys(
        (
            "Rank",
            "object",
            "signal",
            "run_type",
            "domain",
            *full_organize["indexByName"],
        )
    )
    full_organize["indexByName"] = {name: index for index, name in enumerate(ordered)}
    _update_field(
        full_suspects, run_type_label, {_HIDDEN: False, "noValue": "All / unspecified"}
    )
    _update_field(full_suspects, "Domain", {_HIDDEN: False})
    overrides = full_suspects["fieldConfig"]["overrides"]
    run_type_override = next(
        item
        for item in overrides
        if item["matcher"] == {"id": "byName", "options": run_type_label}
    )
    # Event freshness is rebuilt on every render; keep the new override's
    # serialized position deterministic without removing its other properties.
    overrides.remove(run_type_override)
    overrides.append(run_type_override)
    previous = "All returned suspects remain available through pagination; the row count includes every suspect."
    summary = "Shows the three highest-ranked suspects. Open all suspects (no row truncation) for the complete list."
    suspect["description"] = suspect["description"].replace(previous, summary)
    if current := suspect["options"].get("bioetlCurrentPresentation"):
        current["description"] = current["description"].replace(previous, summary)
    _stamp_alert_range(panels[2006])
    _alert_table(panels[2005], compact=True)
    _alert_table(panels[22005], compact=False)
