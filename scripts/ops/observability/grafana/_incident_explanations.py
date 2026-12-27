"""Operator-facing context for global incident evidence tables."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from urllib.parse import parse_qs

import yaml

from scripts.ops.observability.grafana._incident_alert_history import (
    alert_history_key,
    scope_current_alerts,
)
from scripts.ops.observability.grafana.dashboard_context_links import (
    DASHBOARD_TITLES,
    DashboardContext,
    build_handoff_url,
    canonical_link_label,
)

_RECORDED_AT = "Recorded at"
_EVENT_FRESHNESS = "Event freshness"
_GLOBAL_CURRENT = "GLOBAL / CURRENT"
_GLOBAL_RANGE = "GLOBAL / TIME RANGE"
_OPERATOR_TIME_UNIT = "time:YYYY-MM-DD HH:mm"

_WIDTH = "custom.width"
_CELL_OPTIONS = "custom.cellOptions"
_CUSTOM_HIDDEN = "custom.hidden"
_NOT_PROVIDED = "Not provided"
_NOT_VERIFIED = "Not verified"
_SEE_RUNBOOK = "See runbook"
_UNKNOWN_NOT_RECORDED = "UNKNOWN · not recorded"
_CELL_NO_WRAP = {"type": "auto", "wrapText": False}


def _alert_provider_rows() -> str:
    """Enrich providers while preserving the original alert label scope."""
    metric = "bioetl_incident_alert_priority"
    infrastructure = f'{metric}{{provider="",pipeline="",alertname="BioETLDockerRuntimeProbeMissing"}}'
    missing = alert_history_key(f'({metric}{{provider=""}} unless {infrastructure})')
    provided = alert_history_key(f'{metric}{{provider!=""}}')
    infrastructure = alert_history_key(infrastructure)
    mapping = 'group by(pipeline,provider)(bioetl_workflow_pipeline_expected{pipeline!="",provider!="",provider!="unknown"} > 0)'
    unique = f"({mapping} and on(pipeline) (count by(pipeline)({mapping}) == 1))"
    return (
        f"({provided} or "
        f"({missing} * on(pipeline) group_left(provider) {unique}) or "
        f"({missing} unless on(pipeline) {unique}) or "
        f'label_replace({infrastructure},"provider","N/A — Infrastructure","",""))'
    )


# Grafana strips overflow-wrap and unitless line heights from text panels.
_INCIDENT_SCOPE_BANNER = (
    '<div style="max-width:96ch;white-space:normal;padding:4px 10px;'
    "border-left:4px solid #6b7280;font-size:16px;line-height:20px;"
    'word-wrap:break-word;overflow-wrap:anywhere">'
    "SELECTED SCOPE · CURRENT: ${workflow:text} / ${pipeline:text} / ${run_type:text}. "
    "Run ID does not filter Scope Status. GLOBAL Ranked Suspects stay fleet-wide. Unverified signals.<br>"
    '<a href="/d/bioetl-incident-v1/5-incident-workspace?viewPanel=9491&amp;${workflow:queryparam}&amp;${pipeline:queryparam}&amp;${run_type:queryparam}&amp;${run_id:queryparam}&amp;${__url_time_range}">Inspect Telemetry Coverage</a> · '
    '<a href="/d/bioetl-incident-v1/5-incident-workspace?viewPanel=22011&amp;${workflow:queryparam}&amp;${pipeline:queryparam}&amp;${run_type:queryparam}&amp;${run_id:queryparam}&amp;${__url_time_range}">Stage metrics</a>'
    "</div>"
)
_INCIDENT_SCOPE_DESCRIPTION = (
    "SELECTED SCOPE versus GLOBAL Ranked Suspects. "
    "CURRENT Scope Status uses the selected workflow, pipeline and run type; "
    "Run ID does not filter this Prometheus card. "
    "GLOBAL Ranked Suspects stay fleet-wide: Pipeline and Run ID changes do not narrow them. "
    "The derived Provider selector does not filter Scope Status or Ranked Suspects. "
    "Inspect Provider Alerts keeps its existing provider filter. "
    "SELECTED RUN uses HTTP-backed evidence for one exact run; run_id never filters Prometheus. "
    "Suspects are not verified causes. "
    "VALID EMPTY is an empty suspect list, not proof of a healthy fleet. "
    "Telemetry gaps remain UNKNOWN. "
    "Run coverage: IN RANGE / OUT OF RANGE / UNKNOWN. Set range to run when OUT OF RANGE. "
    "Effective refresh: 60s · timezone: browser."
)


def stamp_incident_scope_banner(panel: dict) -> None:
    """Label selected scope separately from GLOBAL ranked suspects."""
    panel.setdefault("options", {})["content"] = _INCIDENT_SCOPE_BANNER
    panel["description"] = _INCIDENT_SCOPE_DESCRIPTION


def explain_incident(panels: dict[int, dict], override) -> None:
    """Keep global evidence and row navigation independent of selected history."""
    stamp_incident_scope_banner(panels[9400])
    if 2001 in panels:
        panels[2001]["description"] = (
            "The ranked suspect is the first answer. Cause is not confirmed. "
            "PENDING has not fired. Check telemetry coverage before interpreting gaps. "
            "Open Runtime blocker diagnostics for fleet blockers. The first collapsed "
            "rows lead to coverage and the full global lists."
        )
        incident = "/d/bioetl-incident-v1/5-incident-workspace"
        context = (
            "&${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
            "&${run_id:queryparam}&${__url_time_range}"
        )
        panels[2001]["options"]["content"] = (
            '<div style="font-size:16px;line-height:1.2">Inspect ranked suspects. '
            f'<a href="{incident}?viewPanel=9491{context}">Inspect Telemetry Coverage</a> · '
            f'<a href="{incident}?viewPanel=22011{context}">Stage metrics</a>.</div>'
        )
    for panel_id, description in (
        (
            2020,
            "Expand for alert state history and the impact note. "
            "These rows do not replace the ranked suspect.",
        ),
        (
            32010,
            "Expand for the full global suspect table. "
            "The first screen already shows the ranked subset.",
        ),
        (
            32005,
            "Expand for the full global alert table. "
            "The first screen already shows Monitor Global Alerts.",
        ),
        (
            9700,
            "Expand for current workflow evidence. "
            "This table is not the selected Run ID verdict.",
        ),
    ):
        row = panels.get(panel_id)
        if isinstance(row, dict):
            row["description"] = description
    if 32010 in panels:
        panels[32010]["title"] = "Browse Global Suspects"
    if 32005 in panels:
        panels[32005]["title"] = "Browse Global Alerts"
    _explain_ranked_suspects(panels, override)
    _explain_global_alerts(panels, override)
    _measurements(panels)


def _set_field_hidden(panel: dict, field: str, *, hidden: bool, override) -> None:
    """Replace any existing custom.hidden property for ``field``."""
    overrides = panel.get("fieldConfig", {}).get("overrides", [])
    field_override = next(
        (o for o in overrides if o.get("matcher", {}).get("options") == field),
        None,
    )
    if field_override is None:
        override(panel, field, _CUSTOM_HIDDEN, hidden)
        return
    props = field_override.get("properties", [])
    props[:] = [p for p in props if p.get("id") != _CUSTOM_HIDDEN]
    props.append({"id": _CUSTOM_HIDDEN, "value": hidden})


def _configure_confidence(panel: dict, override) -> None:
    override(panel, "Confidence", "displayName", "Cause verification")
    override(panel, "Confidence", _WIDTH, 155)
    override(panel, "Confidence", "noValue", _NOT_VERIFIED)
    override(
        panel,
        "Confidence",
        _CELL_OPTIONS,
        {"type": "color-text", "wrapText": False},
    )
    override(
        panel,
        "Confidence",
        "mappings",
        [
            {
                "type": "value",
                "options": {
                    "UNVERIFIED": {"text": _NOT_VERIFIED},
                    "UNVERIFIED_STALE": {"text": _NOT_VERIFIED, "color": "orange"},
                },
            }
        ],
    )


def _configure_owner_next_step(panel: dict, override) -> None:
    for field, display in (("owner", "Owner"), ("next_step", "Next step")):
        override(panel, field, "displayName", display)
        override(panel, field, "noValue", _SEE_RUNBOOK)
        override(panel, field, _CELL_OPTIONS, dict(_CELL_NO_WRAP))
        _set_field_hidden(panel, field, hidden=False, override=override)


_CATALOG_PATH = "bioetl-run-explorer-v1/1-run-explorer"
_GLOBAL_SIGNAL_PATH = "bioetl-incident-v1/5-incident-workspace?viewPanel=22011"
_ROUTE_KEY = "[A-Za-z0-9_][A-Za-z0-9_.-]*"


def _ranked_row_handoff(expr: str) -> str:
    """Build a row route from trusted, URL-safe evidence labels."""
    # Prometheus expands $1, etc. in label_replace. $$ emits a literal dollar.
    unselected = (
        f"{_CATALOG_PATH}?var-pipeline=$1&var-workflow=$$__all&var-run_type=$$__all"
    )
    scoped = unselected.replace("var-run_type=$$__all", "var-run_type=$2")
    # The ranked metrics only attribute a pipeline. A separate saved-evidence
    # request is required to identify a run without reusing a foreign selection.
    expr = f'label_join({expr},"route_context","|","route_pipeline","run_type")'
    for path, field, pattern in (
        (_GLOBAL_SIGNAL_PATH, "", ""),
        (unselected, "route_pipeline", f"({_ROUTE_KEY})"),
        (scoped, "route_context", f"({_ROUTE_KEY})[|]({_ROUTE_KEY})"),
    ):
        expr = f'label_replace({expr},"action","{path}","{field}","{pattern}")'
    return f'label_replace({expr},"incident_scope","GLOBAL","","")'


def _configure_ranked_action(panel: dict, override) -> None:
    override(
        panel,
        "Action",
        "links",
        [
            {
                "title": "Open suspect diagnostics",
                "url": "/d/${__value.raw}&var-run_id=-&${__url_time_range}",
                "targetBlank": False,
                "includeVars": False,
            }
        ],
    )
    action = next(
        item
        for item in panel["fieldConfig"]["overrides"]
        if item["matcher"].get("options") == "Action"
    )
    action["properties"] = [
        item for item in action["properties"] if item["id"] != "mappings"
    ]
    action["properties"].append(
        {
            "id": "mappings",
            "value": [
                {
                    "type": "regex",
                    "options": {"pattern": pattern, "result": {"text": text}},
                }
                for pattern, text in (
                    (f"^{_CATALOG_PATH}[?].*$", "Choose run"),
                    ("^bioetl-incident-v1/.*$", "Inspect signals"),
                )
            ],
        }
    )
    for transform in panel["transformations"]:
        if transform["id"] == "organize":
            options = transform["options"]
            options["excludeByName"]["route_context"] = True
    override(panel, "incident_scope", "displayName", "Scope")
    _set_field_hidden(panel, "incident_scope", hidden=True, override=override)
    override(panel, "Signal", "links", [])
    panel["links"] = [
        link
        for link in panel.get("links", [])
        if link.get("title", "").startswith("Show all")
    ]
    panel["fieldConfig"]["defaults"]["links"] = []


def _ranked_suspect_description(*, summary: bool) -> str:
    text = (
        "GLOBAL / TIME RANGE · All pipelines; independent of selected Pipeline, Provider and Run ID. "
        "Severity is rule urgency, not cause verification. UNVERIFIED means rule triggered; cause not confirmed. "
        "Unverified suspects are not verified causes. VALID EMPTY is an empty suspect list, not proof of a healthy fleet. "
        "All rows use the same GLOBAL scope. "
        "Recording sample time is not event time. Missing telemetry remains UNKNOWN. "
        "Choose run opens the catalog for the signal pipeline. The ranked metrics "
        "do not identify a run. For exact run evidence, use Inspect Selected Run. "
        "Inspect signals opens global measurements when no pipeline is identified. "
        "Browser Back restores the previous Incident filters."
    )
    if summary:
        return (
            text + " Summary shows up to two rows; open all rows for complete evidence."
        )
    return (
        text
        + " Run Type is the recorded row scope; All / unspecified means no run type was recorded."
        " Choose run uses that row's pipeline and run type (All when unspecified)."
        " Rank distinguishes each returned observation; repeated Object, Signal, Run Type and Domain rows "
        "show repeated observations, whose multiplicity is the number of matching ranks, not unique causes."
    )


_NAMED_ALERT_RUNBOOKS = (
    ("BioETLPipelineInfrastructureValidationFailed", "pipeline-failure-critical"),
    ("BioETLDataFreshnessLagCritical", "pipeline-failure-dq"),
)


def _stamp_named_alert_runbooks(expr: str) -> str:
    """Point the two critical alerts at their own runbook, owner and next step."""
    for alertname, stem in _NAMED_ALERT_RUNBOOKS:
        expr = (
            f'label_replace({expr},"alert_runbook","{stem}","alertname","{alertname}")'
        )
    return (
        "label_replace(label_replace(label_replace("
        f'{expr},"owner","BioETL Team","alertname",'
        '"BioETLPipelineInfrastructureValidationFailed|BioETLDataFreshnessLagCritical"),'
        '"next_step","Open pipeline-failure-critical.md","alertname",'
        '"BioETLPipelineInfrastructureValidationFailed"),'
        '"next_step","Open pipeline-failure-dq.md","alertname",'
        '"BioETLDataFreshnessLagCritical")'
    )


def _stamp_ranked_suspect_expr(panel: dict, *, summary: bool) -> None:
    if not summary:
        # Legacy Dashboard-DS consumers inherit their donor. CURRENT detail
        # consumers deliberately own the same query at their own current clock.
        if "panelId" in panel["targets"][0]:
            panel["targets"][0].pop("expr", None)
        return
    # Grafana 12 VARIABLE_REGEX leaves an unknown `$name` unchanged. This
    # dashboard has no variable `1`, so `$1` reaches Prometheus and Expand
    # inserts capture group 1. `$$1` is not an escape: the extra `$` stays
    # and Expand emits the literal `$1`.
    base = (
        "label_replace(label_replace(label_replace(label_replace(label_replace(label_replace(label_replace("
        "bioetl_incident_ranked_evidence,"
        '"object","$1","object","(.*) / $"),'
        '"route_pipeline",".*","pipeline","unknown"),'
        '"owner","BioETL Team","reason","infrastructure_failed"),'
        '"next_step","Open pipeline-failure-critical.md","reason","infrastructure_failed"),'
        '"owner","See runbook","owner","^$"),'
        '"next_step","See runbook","next_step","^$"),'
        '"freshness","Not verified: no event timestamp","","")'
    )
    panel["targets"][0]["expr"] = _ranked_row_handoff(base)


def _explain_ranked_suspects(panels: dict[int, dict], override) -> None:
    for pid in (2010, 22010):
        panel = panels[pid]
        summary = pid == 2010
        panel["title"] = (
            "Inspect Ranked Suspects" if summary else "Inspect Global Suspects (Full)"
        )
        _stamp_ranked_suspect_expr(panel, summary=summary)
        panel["description"] = _ranked_suspect_description(summary=summary)
        _configure_confidence(panel, override)
        _configure_owner_next_step(panel, override)
        _configure_ranked_action(panel, override)
        if summary:
            panel["links"] = [
                {
                    "title": "Show all rows and total (summary: up to 2)",
                    "url": "/d/bioetl-incident-v1/5-incident-workspace?${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&viewPanel=22010&${__url_time_range}",
                    "targetBlank": False,
                    "includeVars": False,
                }
            ]


def _explain_global_alerts(panels: dict[int, dict], override) -> None:
    for pid in (2005, 22005):
        panel = panels[pid]
        panel["title"] = (
            "Monitor Global Alerts" if pid == 2005 else "Monitor Global Alerts (Full)"
        )
        # Query-local presentation label also creates a field when every row
        # lacks provider; original ALERTS labels remain untouched.
        if pid == 2005:
            # A temporary label guards the presentation rewrite on both name
            # and empty pipeline; provider identifiers remain unchanged.
            scoped = f'label_join({_alert_provider_rows()},"pipeline_context",";","alertname","pipeline")'
            scoped = f'label_replace({scoped},"pipeline","N/A — Docker infrastructure","pipeline_context","BioETLDockerRuntimeProbeMissing;")'
            panel["targets"][0]["expr"] = (
                f'label_replace(label_replace(({scoped}),"pipeline",'
                f'"{_NOT_PROVIDED}","pipeline","^$"),"provider",'
                f'"{_NOT_PROVIDED}","provider","^$")'
            )
            expr = panel["targets"][0]["expr"]
            with_runbooks = _stamp_named_alert_runbooks(
                f'label_replace(label_replace({expr},"alert_runbook",'
                '"incident-response","",""),"alert_runbook","docker-stability",'
                '"alertname","BioETLDockerRuntimeProbeMissing")'
            )
            panel["targets"][0]["expr"] = scope_current_alerts(with_runbooks)
        else:
            panel["targets"][0].pop("expr", None)
        panel["description"] = (
            "GLOBAL / CURRENT · All pipelines; independent of selected Pipeline, Provider and Run ID. "
            "Provider preserves the alert label or uses an unambiguous configured pipeline mapping. Not provided means missing or ambiguous attribution, not unknown provider health. N/A — Infrastructure is not a provider. "
            "Pipeline: N/A — Docker infrastructure for the Docker probe alert without a pipeline label; Not provided for other alerts without that label. "
            "FIRING and PENDING retain their original alert state."
        )
        override(panel, "provider", "noValue", _NOT_PROVIDED)
        override(panel, "provider", _WIDTH, 190)
        override(panel, "provider", "displayName", "Provider")
        override(
            panel,
            "provider",
            "mappings",
            [{"type": "value", "options": {"chembl": {"text": "ChEMBL"}}}],
        )
        override(panel, "pipeline_context", _CUSTOM_HIDDEN, True)
        override(panel, "pipeline", "displayName", "Pipeline")
        override(panel, "pipeline", "noValue", _NOT_PROVIDED)
        override(panel, "pipeline", "links", [])
        override(panel, "alert_runbook", _CUSTOM_HIDDEN, True)
        override(panel, "owner", "displayName", "Owner")
        override(panel, "owner", "noValue", _SEE_RUNBOOK)
        override(panel, "next_step", "displayName", "Next step")
        override(panel, "next_step", "noValue", _SEE_RUNBOOK)
        override(
            panel,
            "alertname",
            "links",
            [
                {
                    "title": "Open alert runbook",
                    "url": "https://github.com/SatoryKono/BioactivityDataAcquisition/blob/main/docs/05-operations/runbooks/${__data.fields.alert_runbook}.md",
                    "targetBlank": True,
                }
            ],
        )
        override(panel, "severity", "displayName", "Severity")


def _measurements(panels: dict[int, dict]) -> None:
    """Retain stage and show the exact operands used by the runtime rules."""
    targets = []
    for ref, metric, signal, window, comparator, threshold, unit in (
        (
            "A",
            "max_over_time(bioetl_stage_lag_seconds[15m])",
            "stage_lag",
            "15m maximum",
            ">=",
            "300",
            "s",
        ),
        (
            "B",
            'bioetl_stage_backlog_records{stage!="validation"}',
            "stage_backlog",
            "instant",
            ">",
            "0",
            "records",
        ),
    ):
        expr = f"max by (pipeline, run_type, stage) ({metric}) {comparator} {threshold}"
        for label, value in {
            "signal": signal,
            "window": window,
            "threshold": f"{comparator} {threshold} {unit} ({window})",
            "unit": unit,
            "observation_time": _NOT_PROVIDED,
            "publication_time": _NOT_PROVIDED,
            "freshness": f"{_NOT_VERIFIED}: observed/published timestamps not provided",
        }.items():
            expr = f'label_replace({expr},"{label}","{value}","","")'
        targets.append(
            {
                "refId": ref,
                "expr": f'label_join({expr},"scope"," / ","pipeline","run_type","stage")',
                "instant": True,
                "range": False,
                "format": "table",
            }
        )
    detail = {
        "id": 22011,
        "type": "table",
        "title": "Inspect Global Signal Measurements",
        "description": "GLOBAL / TIME RANGE · Exact runtime rule operands at the same query evaluation time. Lag uses a 15m maximum; backlog uses the latest non-validation sample. Validation backlog is a separate signal, validation_backlog; this table does not represent the BioETLStageBacklogActive alert window. Event and publication timestamps are not provided by these gauges: freshness and current run liveness cannot be verified. Persisted gauges can outlive a finished run or exporter restart. Evaluation time is not observation time. Empty successful result means no matching threshold crossings; query failures are errors.",
        "gridPos": {"x": 0, "y": 37, "w": 24, "h": 10},
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": [
            {**targets[0], "expr": " or ".join(f"({t['expr']})" for t in targets)}
        ],
        "transformations": [
            {"id": "merge", "options": {}},
            {
                "id": "organize",
                "options": {
                    "excludeByName": dict.fromkeys(
                        (
                            "__name__",
                            "pipeline",
                            "run_type",
                            "stage",
                            "observation_time",
                            "publication_time",
                        ),
                        True,
                    ),
                    "indexByName": {
                        "scope": 0,
                        "signal": 3,
                        "Value": 4,
                        "unit": 5,
                        "threshold": 6,
                        "window": 7,
                        "freshness": 8,
                        "observation_time": 9,
                        "publication_time": 10,
                        "Time": 11,
                    },
                    "renameByName": {
                        "pipeline": "Pipeline",
                        "run_type": "Run type",
                        "stage": "Stage",
                        "signal": "Signal",
                        "Value": "Value",
                        "unit": "Unit",
                        "threshold": "Threshold",
                        "window": "Window",
                        "freshness": "Freshness",
                        "observation_time": "Observed",
                        "publication_time": "Published",
                        "Time": "Evaluated",
                        "scope": "Scope",
                    },
                },
            },
        ],
        "fieldConfig": {
            "defaults": {
                "noValue": _NOT_PROVIDED,
                "unit": "none",
                "custom": {
                    "align": "left",
                    "minWidth": 50,
                    "inspect": True,
                    "cellOptions": {"type": "auto", "wrapText": True},
                },
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": name},
                    "properties": [{"id": _WIDTH, "value": width}],
                }
                for name, width in (
                    ("Scope", 185),
                    ("Signal", 85),
                    ("Value", 75),
                    ("Unit", 75),
                    ("Threshold", 100),
                    ("Window", 90),
                    ("Freshness", 165),
                    ("Evaluated", 160),
                )
            ],
        },
        "options": {
            "showHeader": True,
            "cellHeight": "lg",
            "footer": {"enablePagination": True},
        },
    }
    detail["fieldConfig"]["overrides"].extend(
        [
            {
                "matcher": {"id": "byName", "options": "Signal"},
                "properties": [
                    {
                        "id": "mappings",
                        "value": [
                            {
                                "type": "value",
                                "options": {
                                    "stage_lag": {"text": "Stage lag"},
                                    "stage_backlog": {"text": "Stage backlog"},
                                },
                            }
                        ],
                    }
                ],
            },
            {
                "matcher": {"id": "byName", "options": "Value"},
                "properties": [{"id": "decimals", "value": 3}],
            },
        ]
    )
    row = panels.get(2099) or panels[2020]
    row["panels"] = [p for p in row["panels"] if p["id"] != 22011] + [detail]


def stage_clock_query() -> str:
    """One row per observed stage clock; missing clocks stay the -1 sentinel."""
    observed_scope = (
        "group by(pipeline,run_type,stage)("
        "bioetl_stage_snapshot_observed_timestamp_seconds or "
        "bioetl_stage_lag_seconds or bioetl_stage_backlog_records)"
    )
    threshold_scope = (
        "group by(pipeline,run_type,stage)("
        "(max by(pipeline,run_type,stage)(max_over_time(bioetl_stage_lag_seconds[15m])) >= 300) or "
        '(max by(pipeline,run_type,stage)(bioetl_stage_backlog_records{stage!="validation"}) > 0))'
    )
    observed = "max by(pipeline,run_type,stage)((bioetl_stage_snapshot_observed_timestamp_seconds > 0) <= time())"
    published = 'max by(pipeline,run_type)((push_time_seconds{job="bioetl",pipeline!="",run_type!=""} > 0) <= time())'
    missing = f"({observed_scope} * 0 - 1)"
    clocks = (
        (
            "Latest stage projection",
            f"((({observed} and on(pipeline,run_type,stage) {observed_scope}) * 1000) or {missing})",
            "Application projection; not input-record event time",
        ),
        (
            "Gateway publication",
            f"((({observed_scope} * on(pipeline,run_type) group_left {published}) * 1000) or {missing})",
            "Pushgateway job=bioetl; not stage observation time",
        ),
        (
            "Input-record event",
            missing,
            "Not instrumented; no source event clock in these metrics",
        ),
    )
    rows = []
    for clock, expr, basis in clocks:
        expr = f'label_replace({expr},"clock","{clock}","","")'
        expr = f'label_replace({expr},"basis","{basis}","","")'
        rows.append(f'label_join({expr},"scope"," / ","pipeline","run_type","stage")')
    marker = (
        "label_replace(label_replace(label_replace("
        f"((count({observed_scope}) > 0) unless on() (count({threshold_scope}) > 0)) "
        '* 0 - 1,"clock","Threshold crossings","",""),'
        '"basis","No threshold crossing; observed stage clocks are listed","",""),'
        '"scope","observed stages","","")'
    )
    return " or ".join(f"({row})" for row in rows) + f" or ({marker})"


def add_stage_source_clocks(payload: dict) -> None:
    """Attach a bounded clock drilldown to the existing diagnostic row."""
    detail = {
        "id": 22012,
        "type": "table",
        "title": "Inspect Stage Snapshot Clocks",
        "description": (
            "GLOBAL / CURRENT · Observed pipeline / run type / stage clocks, including stages below the Signal Measurements threshold. "
            "When no stage crosses lag >= 300 or non-validation backlog > 0, the Threshold crossings row states that explicitly. "
            "Stage lag is elapsed run time sampled when backlog is nonzero, not the age of the oldest source record; retained lag does not keep increasing. "
            "Latest stage projection is the application's latest snapshot clock, only when emitted; it does not date the selected 15m maximum, which may belong to an earlier projection. Gateway publication is the retained job=bioetl push time, not event, scrape or run-start time. "
            "Input-record event time is not instrumented. Missing, zero or future clocks remain UNKNOWN; a recent publication never fills a missing observation. "
            "Do not associate a newer backfill or an entity-level processing anchor with an old incremental stage snapshot. Dates use dashboard timezone. "
            "Legacy snapshots cannot establish their producing run or input-event freshness. Cause verification remains separate."
        ),
        "gridPos": {"x": 0, "y": 47, "w": 24, "h": 10},
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": [
            {
                "refId": "A",
                "expr": stage_clock_query(),
                "datasource": {"type": "prometheus", "uid": "prometheus"},
                "instant": True,
                "range": False,
                "format": "table",
            }
        ],
        "transformations": [
            {
                "id": "organize",
                "options": {
                    "excludeByName": dict.fromkeys(
                        ("__name__", "pipeline", "run_type", "stage", "Time"), True
                    ),
                    "indexByName": {"scope": 0, "clock": 1, "Value": 2, "basis": 3},
                    "renameByName": {
                        "scope": "Scope",
                        "clock": "Clock",
                        "Value": _RECORDED_AT,
                        "basis": "Basis",
                    },
                },
            }
        ],
        "fieldConfig": {
            "defaults": {
                "noValue": _UNKNOWN_NOT_RECORDED,
                "unit": "none",
                "custom": {
                    "align": "left",
                    "minWidth": 50,
                    "inspect": True,
                    "wrapText": True,
                    "cellOptions": {"type": "auto", "wrapText": True},
                },
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": name},
                    "properties": [{"id": _WIDTH, "value": width}],
                }
                for name, width in (
                    ("Scope", 360),
                    ("Clock", 180),
                    (_RECORDED_AT, 230),
                    ("Basis", 420),
                )
            ]
            + [
                {
                    "matcher": {"id": "byName", "options": _RECORDED_AT},
                    "properties": [
                        {"id": "unit", "value": _OPERATOR_TIME_UNIT},
                        {
                            "id": "mappings",
                            "value": [
                                {
                                    "type": "value",
                                    "options": {
                                        "-1": {
                                            "text": _UNKNOWN_NOT_RECORDED,
                                            "color": "text",
                                        }
                                    },
                                },
                                {
                                    "type": "special",
                                    "options": {
                                        "match": "null+nan",
                                        "result": {
                                            "text": _UNKNOWN_NOT_RECORDED,
                                            "color": "gray",
                                        },
                                    },
                                },
                            ],
                        },
                    ],
                }
            ],
        },
        "options": {
            "showHeader": True,
            "cellHeight": "lg",
            "enablePagination": True,
            "footer": {"enablePagination": True},
        },
    }
    row = next((p for p in payload["panels"] if p["id"] == 2099), None) or next(
        p for p in payload["panels"] if p["id"] == 2020
    )
    row["panels"] = [p for p in row["panels"] if p["id"] != 22012] + [detail]
    measurements = next(p for p in row["panels"] if p["id"] == 22011)
    measurements["links"] = [
        {
            "title": "Inspect stage snapshot clocks",
            "url": "/d/bioetl-incident-v1/5-incident-workspace?viewPanel=22012"
            "&${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}"
            "&${run_id:queryparam}&${__url_time_range}",
            "targetBlank": False,
            "includeVars": False,
        }
    ]


def preserve_evidence_rows(panel: dict) -> None:
    panel["transformations"] = [
        item for item in panel.get("transformations", []) if item["id"] != "limit"
    ]
    panel["options"].setdefault("footer", {})["enablePagination"] = True
    panel["options"]["enablePagination"] = True


def _mark_absent_samples(item: dict) -> None:
    defaults = item.setdefault("fieldConfig", {}).setdefault("defaults", {})
    defaults["noValue"] = "UNKNOWN · no samples"
    for mapping in defaults.get("mappings", []):
        if (
            mapping.get("type") == "special"
            and mapping.get("options", {}).get("match") == "null"
        ):
            mapping["options"]["result"] = {"text": "UNKNOWN", "color": "gray"}


def _explain_missing_samples(items: list[dict]) -> None:
    for item in items:
        if item["id"] == 9991:
            item["options"]["content"] = (
                '<div style="font-size:16px;line-height:20px">UNKNOWN means no matching samples or an unpublished reason. Check Observability Signals and <a href="/d/bioetl-incident-v1/5-incident-workspace?viewPanel=2461&amp;${workflow:queryparam}&amp;${pipeline:queryparam}&amp;${run_type:queryparam}&amp;${__url_time_range}">missing stage signals</a>. Query time is not event time.</div>'
            )
        if item.get("type") in {"stat", "gauge", "bargauge"}:
            _mark_absent_samples(item)
        if item["id"] in {9996, 9997}:
            item["description"] = item["description"].replace(
                ", including when an empty selected-range result is rendered through noValue",
                " in observed counter samples; missing samples remain UNKNOWN",
            )
        _explain_missing_samples(item.get("panels", []))


def _urgency_label(panel: dict) -> None:
    """Change the display label while retaining the canonical Severity field."""
    matches = [
        o
        for o in panel["fieldConfig"]["overrides"]
        if o.get("matcher", {}).get("options") in {"Severity", "Signal urgency"}
    ]
    properties = {p["id"]: p for override in matches for p in override["properties"]}
    properties["displayName"] = {"id": "displayName", "value": "Diagnostic priority"}
    # Ranked-runtime rules encode failing=2 / degraded=1. These are ranking
    # scores, not the warning/critical severity labels on ALERTS. In particular,
    # a 300s stage lag produces a warning alert, not a verified critical cause.
    properties["mappings"] = {
        "id": "mappings",
        "value": [
            {
                "type": "value",
                "options": {
                    "0": {"text": "UNKNOWN", "color": "gray"},
                    "1": {"text": "ELEVATED", "color": "orange"},
                    "2": {"text": "HIGH", "color": "red"},
                },
            }
        ],
    }
    normalized = {
        "matcher": {"id": "byName", "options": "Severity"},
        "properties": [properties[key] for key in sorted(properties)],
    }
    kept = [o for o in panel["fieldConfig"]["overrides"] if o not in matches]
    kept.insert(1, normalized)
    kept = [o for o in kept if o.get("matcher", {}).get("options") != _EVENT_FRESHNESS]
    kept.append(
        {
            "matcher": {"id": "byName", "options": _EVENT_FRESHNESS},
            "properties": [
                {"id": "custom.hidden", "value": False},
                {"id": _WIDTH, "value": 140},
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "value",
                            "options": {
                                "Not verified: no event timestamp": {
                                    "text": "UNKNOWN · no event time"
                                }
                            },
                        }
                    ],
                },
                {
                    "id": _CELL_OPTIONS,
                    "value": {"type": "auto", "wrapText": True},
                },
            ],
        }
    )
    panel["fieldConfig"]["overrides"] = kept
    for item in panel.get("transformations", []):
        if item["id"] == "organize":
            item["options"]["renameByName"].update(
                Value="Severity", freshness=_EVENT_FRESHNESS
            )
            order = item["options"]["indexByName"]
            fields = [
                name for name in sorted(order, key=order.get) if name != "freshness"
            ]
            fields.insert(fields.index("confidence") + 1, "freshness")
            item["options"]["indexByName"] = {
                name: index for index, name in enumerate(fields)
            }


def apply_global_suspect_handoffs(payload: dict) -> None:
    """Route global rows using their attributed scope, never the page Run ID."""
    from scripts.ops.observability.grafana._dashboard_state_followup import override

    contract_path = (
        Path(__file__).resolve().parents[4]
        / "docs/03-guides/dashboards/contracts/navigation-links.yaml"
    )
    with contract_path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)["selection_serialization"][
            "global_suspect_handoffs"
        ]
    if payload["uid"] != config["source_uid"]:
        return
    for panel in _walk_panels(payload["panels"]):
        route = config["rows"].get(str(panel["id"]))
        if route is None:
            continue
        field = route["field"]
        row_value = "${__data.fields." + field + ":percentencode}"
        scope = route["scope"]
        context = dict(config["reset"])
        extras = {"viewPanel": str(route["target_panel"])}
        if scope == "pipeline":
            context["pipeline"] = row_value
            extras["lookup_run_id"] = ""
            guidance = "Open the pipeline cell to choose a run. The signal does not identify an exact Run ID."
        elif scope == "provider":
            extras["provider"] = row_value
            guidance = "Open the provider cell for provider diagnostics. The signal has no pipeline or Run ID."
        else:
            raise ValueError(f"Unsupported global suspect scope: {scope}")
        url = build_handoff_url(
            route["target_uid"],
            source_uid=config["source_uid"],
            context=DashboardContext(**context),
            template=False,
            extras=extras,
        )
        panel["fieldConfig"]["defaults"].pop("links", None)
        override(
            panel,
            field,
            links=[
                {
                    "title": route["label"],
                    "url": url,
                    "includeVars": False,
                    "targetBlank": False,
                }
            ],
        )
        panel["description"] = (
            "TIME RANGE · GLOBAL signals at the selected period end. "
            "The selected pipeline and Run ID do not filter these rows. "
            + guidance
            + " Inspect the selected run verdict separately to return to that run. "
            "Empty signals require telemetry coverage verification. All matching cause keys "
            "are included; scroll the table to inspect the complete list. The footer counts "
            "all returned rows."
        )


def apply_incident_evidence_clocks(payload, panels):
    """Retain every current suspect and explain missing event clocks and samples."""
    add_stage_source_clocks(payload)
    for item in _walk_panels(payload["panels"]):
        if item["id"] in {907, 893}:
            item["description"] = item["description"].replace(
                "TIME RANGE · CURRENT", "CURRENT"
            )
        elif item["id"] == 2460:
            _configure_stage_progress(item)
        elif item["id"] == 8807:
            item["description"] = item["description"].replace(
                "CURRENT · TIME RANGE", "TIME RANGE"
            )
        elif item["id"] == 22011:
            _configure_current_measurements(item)
    suspect = panels[2010]
    _stamp_ranked_suspect_expr(suspect, summary=True)
    organize = next(t for t in suspect["transformations"] if t["id"] == "organize")
    organize["options"]["renameByName"]["freshness"] = _EVENT_FRESHNESS
    _urgency_label(suspect)
    preserve_evidence_rows(suspect)
    suspect["description"] = (
        suspect["description"]
        .replace(_GLOBAL_RANGE, _GLOBAL_CURRENT)
        .replace(
            "Summary shows up to two rows; open all rows for complete evidence.",
            "All returned suspects remain available through pagination; the row count includes every suspect. Severity is retained even when cause and event freshness are Not verified.",
        )
    )
    suspect["links"][0]["title"] = "Open all suspects (no row truncation)"
    suspect["description"] += (
        " Diagnostic priority HIGH=2 / ELEVATED=1 is ranking, not Prometheus alert severity. "
        "Neither this rank nor FIRING verifies a cause or an event timestamp."
    )
    preserve_evidence_rows(panels[2005])
    fleet = panels.get(8808)
    if fleet:
        _explain_missing_samples(fleet.get("panels", []))
    _configure_incident_detail_rows(payload["panels"])


_INCIDENT_RUNBOOK_TITLES = {
    "incident-response.md": "Open Incident Response Runbook",
    "observability-checklist.md": "Open Observability Checklist",
    "checkpoint-debugging.md": "Open Checkpoint Debugging Runbook",
    "run-manifest-inspection.md": "Open Run Manifest Inspection",
    "pipeline-failure-dq.md": "Open DQ Failure Runbook",
    "traceability-signal-ownership.md": "Open Traceability Signal Ownership",
}
_INCIDENT_VIEW_TITLES = {
    "242": "Inspect active blocker",
    "9101": "Inspect top blockers",
    "9701": "Expand current workflow evidence",
    "22005": "Expand all global alerts (no row truncation)",
}
_WORKSPACE_TARGETS = ("bioetl-control-plane-v1", "bioetl-overview-v2", "bioetl-dq-v2")


def _canonical_board_label(uid: str, query: str) -> str | None:
    """Return the one canonical board-level label for an addressee (#14306)."""
    if uid in _WORKSPACE_TARGETS:
        return canonical_link_label(uid)
    if uid == "bioetl-run-explorer-v1" and "${run_id:queryparam}" in query:
        return canonical_link_label("bioetl-run-explorer-v1")
    return None


def _incident_link_title(url: str) -> str | None:
    """Keep drilldowns and the Run Explorer scope reset distinct from handoffs."""
    path, _, query = url.partition("?")
    if "/docs/05-operations/runbooks/" in path:
        return _INCIDENT_RUNBOOK_TITLES.get(path.rsplit("/", 1)[-1])
    if not path.startswith("/d/"):
        return None
    uid = path.split("/")[2]
    params = parse_qs(query)
    if "viewPanel" in params:
        if uid != "bioetl-incident-v1":
            return None
        return _INCIDENT_VIEW_TITLES.get(params["viewPanel"][0])
    return _canonical_board_label(uid, query)


def _align_handoff_strip(panel: dict) -> None:
    """Keep the numbered portfolio titles on the Incident handoff strip."""
    panel["description"] = (
        "Links to 3. Run Overview, 4. Data Quality, and 2. Replay Readiness. "
        "Review DQ, Control Plane, and provider alerts in Inspect Fleet Outcomes & Provider Alerts (8808). "
        "For freshness, see Inspect Entities Stale Over 24h (7) in Inspect Fleet Storage, Process & Audit (8815). "
        "Zero is conclusive only when the corresponding telemetry anchor is present."
    )
    options = panel.get("options", {})
    for uid in _WORKSPACE_TARGETS:
        title = DASHBOARD_TITLES[uid]
        options["content"] = options["content"].replace(
            f"<b>{title.partition('. ')[2]}</b>", f"<b>{title}</b>"
        )


def _align_panel_links(panel: dict) -> None:
    """Align the link titles of one panel with the canonical destination names."""
    defaults = panel.get("fieldConfig", {}).get("defaults", {})
    for links in (
        panel.get("links", []),
        defaults.get("links", []),
        panel.get("options", {}).get("dataLinks", []),
    ):
        unique = []
        for link in links:
            if title := _incident_link_title(link.get("url", "")):
                link["title"] = title
            # Different authoring labels can converge on the same action.
            # Keep each menu independent of other fields and the panel.
            if link not in unique:
                unique.append(link)
        links[:] = unique


def align_incident_link_titles(panels: list[dict]) -> None:
    """Use the same destination names for nested cards, data links and navigation."""
    for panel in _walk_panels(panels):
        if panel.get("id") == 1000:
            # The navigation bus keeps the numbered dashboard titles.
            continue
        if panel.get("id") == 2542:
            _align_handoff_strip(panel)
        _align_panel_links(panel)


def _walk_panels(items):
    for item in items:
        yield item
        yield from _walk_panels(item.get("panels", []))


def _configure_stage_progress(item: dict) -> None:
    preserve_evidence_rows(item)
    # Direct Grafana 13 table rendering uses the top-level option;
    # retain the legacy footer option for native dashboard migration.
    item["options"]["enablePagination"] = True
    item["options"]["sortBy"] = [{"displayName": "Lag", "desc": True}]
    item["description"] = item["description"].replace(
        "CURRENT stage snapshots and TIME RANGE-independent 5m throughput.",
        "CURRENT · Stage snapshots and fixed 5m throughput; the historical dashboard range does not set this clock.",
    )
    item["description"] = item["description"].replace(
        "Maximum observed value per stage across selected run types; inspect one Run Type for exact values.",
        "One row per observed pipeline / run type / stage. All returned groups remain available through pagination, sorted by lag; missing measures stay UNKNOWN. Inspect Selected Run separately for exact-run evidence.",
    )


def _configure_current_measurements(item: dict) -> None:
    # This drilldown explains the CURRENT ranked answer. It must not
    # evaluate its 15m operands at a historical dashboard end.
    item["description"] = item["description"].replace(_GLOBAL_RANGE, _GLOBAL_CURRENT)
    item["description"] = item["description"].replace(
        "Event and publication timestamps are not provided by these gauges: freshness and current run liveness cannot be verified.",
        "Lag is elapsed run time sampled when backlog is nonzero, not input-record event age. Inspect Stage Snapshot Clocks for application observation and Pushgateway publication; legacy observation and source-event times remain UNKNOWN.",
    )
    item["fieldConfig"]["defaults"]["custom"]["wrapText"] = True
    widths = {
        "Scope": 320,
        "Signal": 140,
        "Value": 90,
        "Unit": 90,
        "Threshold": 220,
        "Window": 140,
        "Freshness": 130,
        "Evaluated": 160,
    }
    for override in item["fieldConfig"]["overrides"]:
        field = override.get("matcher", {}).get("options")
        if field in widths:
            for prop in override["properties"]:
                if prop["id"] == _WIDTH:
                    prop["value"] = widths[field]
        if field == "Evaluated":
            override["properties"].append({"id": "unit", "value": _OPERATOR_TIME_UNIT})
    item["fieldConfig"]["overrides"].append(
        {
            "matcher": {"id": "byName", "options": "Freshness"},
            "properties": [
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "value",
                            "options": {
                                "Not verified: observed/published timestamps not provided": {
                                    "text": _NOT_VERIFIED
                                }
                            },
                        }
                    ],
                }
            ],
        }
    )


def _configure_incident_detail_rows(rows: list[dict]) -> None:
    for row in rows:
        for child in row.get("panels", []):
            if child["id"] in {22005, 22010}:
                preserve_evidence_rows(child)
            if child["id"] == 9701:
                child["links"] = [
                    {
                        "title": "Inspect Current Workflow Evidence",
                        "url": "/d/bioetl-incident-v1/5-incident-workspace?viewPanel=9701&${workflow:queryparam}&${pipeline:queryparam}&${run_type:queryparam}&${run_id:queryparam}&${__url_time_range}",
                        "targetBlank": False,
                        "includeVars": False,
                    }
                ]
            if child["id"] == 22010:
                # Native shares the selected-end snapshot. The managed CURRENT
                # projection resolves this raw donor before replacing either
                # panel, then runs it at its independently verified current time.
                child["datasource"] = {"type": "datasource", "uid": "-- Dashboard --"}
                child["targets"] = [
                    {
                        "panelId": 2010,
                        "refId": "A",
                        "withTransforms": False,
                        "datasource": {"type": "datasource", "uid": "-- Dashboard --"},
                    }
                ]
                child["description"] = child["description"].replace(
                    _GLOBAL_RANGE, _GLOBAL_CURRENT
                )
                _urgency_label(child)
