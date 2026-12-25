#!/usr/bin/env python3
"""Apply Grafana Phase 2.5 SRS/PRR donor–consumer budget edits (rev7 §2.4–2.5).

Rewrites the five provisioned dashboard JSON files in place:

- Overview donor 9002 becomes a multi-section selected-run-status payload
  (presentation enrichment stays in Infinity JSONata; Grafana transforms cannot
  express that JSONata). Consumers use ``-- Dashboard --`` and filter
  ``_bioetl_frame``. Overview 9460 reuses the donor stages frame (funnel
  removals + percentages) instead of a second Infinity selected-run-status hit.
- Overview, DQ, Incident and Control Plane donors use the backend parser. UQL leaves the HTTP body in
  ``meta.custom.data`` with zero fields, so Dashboard datasource children
  (stages, domains, duration) see an empty frame.
- Identity / stages copies become markdown handoffs per §2.4.
- Control Plane 9418 indexByName / hideFrom / self-link fixes (F-11/F-12).

Does not start Docker, touch ``.env``, or inflate tech-debt budgets.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scripts.ops.observability.grafana._gr_db_corrections import (
    _DQ_ACCOUNTING_INPUTS,
    _override,
)
from scripts.ops.observability.grafana._provider_evidence_columns import (
    PROVIDER_REPORT_LABEL,
)
from scripts.ops.observability.grafana._replay_readiness_design import (
    REPLAY_NEXT_ACTION,
    REPLAY_SELECT_RUN,
)
from scripts.ops.observability.grafana._run_selection_context import (
    RUN_SELECTION_CONTEXT,
    _TIMESTAMP_SECONDS,
)
from scripts.ops.observability.grafana._source_ui_states import (
    SOURCE_ERROR,
    SOURCE_QUEUE,
    SOURCE_TIMEOUT,
    jsonata_status_display_expr,
    stamp_source_ui_value_map,
)
from scripts.ops.observability.grafana.render_nav_bus import (
    _RUN_EXPLORER_URL,
    write_dashboard_source,
)

ROOT = Path(__file__).resolve().parents[4]
DASH = ROOT / "grafana" / "dashboards"

OPS = {"type": "yesoreyeram-infinity-datasource", "uid": "bioetl-ops-http"}
DASH_DS = {"type": "datasource", "uid": "-- Dashboard --"}
MIXED_DS = {"type": "datasource", "uid": "-- Mixed --"}
SRS_URL = (
    "/ops/observability/selected-run-status"
    "?pipeline=${selected_pipeline}&run_id=${selected_run_id}"
    "&run_type=${run_type:csv}&workflow=${workflow:csv}"
)
RAW_SRS_URL = SRS_URL.replace("${selected_pipeline}", "${pipeline}").replace(
    "${selected_run_id}", "${run_id}"
)
_REQUIRE_EXACT_RUN = "&require_exact_run=1"
EXACT_SRS_URL = RAW_SRS_URL + _REQUIRE_EXACT_RUN
FRAME = "_bioetl_frame"
VIEW_PANEL_TRUST_SELF = "viewPanel=9418"
# Trust reasons live on panel 9418 (Review Selected-Run Trust). Do not rewrite
# to 9414 (Review Manifest Validation) — Codex P2 / F-03 operator path.
_SELECT_RUN = "SELECT RUN"
_NO_RUNS = "NO RUNS"
_NO_RECORDS = "NO RECORDS"
_COL_REASON_DETAILS = "Reason details"
_CUSTOM_HIDDEN = "custom.hidden"
_CUSTOM_WIDTH = "custom.width"
_CELL_OPTIONS = "custom.cellOptions"

OV_IDENTITY = (
    "/d/bioetl-overview-v2/3-run-overview"
    "?${workflow:queryparam}&${pipeline:queryparam}"
    "&${run_type:queryparam}&${run_id:queryparam}"
    "&viewPanel=9300&${__url_time_range}"
)
DQ_STAGES = (
    "/d/bioetl-dq-v2/4-data-quality"
    "?${workflow:queryparam}&${pipeline:queryparam}"
    "&${run_type:queryparam}&${run_id:queryparam}"
    "&viewPanel=9460&${__url_time_range}"
)


def _walk(panels: list[dict[str, Any]] | None):
    for panel in panels or []:
        yield panel
        yield from _walk(panel.get("panels"))


def _by_id(data: dict[str, Any], panel_id: int) -> dict[str, Any]:
    for panel in _walk(data.get("panels")):
        if panel.get("id") == panel_id:
            return panel
    raise KeyError(panel_id)


def _dash_target(donor_id: int) -> dict[str, Any]:
    return {
        "panelId": donor_id,
        "refId": "A",
        "withTransforms": False,
        "datasource": dict(DASH_DS),
    }


def _filter_frame(frame: str) -> dict[str, Any]:
    return {
        "id": "filterByValue",
        "options": {
            "type": "include",
            "match": "all",
            "filters": [
                {
                    "fieldName": FRAME,
                    "config": {"id": "equal", "options": {"value": frame}},
                }
            ],
        },
    }


def _prepend_frame_filter(panel: dict[str, Any], frame: str) -> None:
    transforms = list(panel.get("transformations") or [])
    transforms = [t for t in transforms if not _is_frame_filter(t)]
    panel["transformations"] = [_filter_frame(frame), *transforms]


def _is_frame_filter(transform: dict[str, Any]) -> bool:
    if transform.get("id") != "filterByValue":
        return False
    filters = (transform.get("options") or {}).get("filters") or []
    return any(f.get("fieldName") == FRAME for f in filters)


def _project_fields(names: tuple[str, ...]) -> dict[str, Any]:
    """Keep only the named columns after a shared-donor frame filter."""
    return {
        "id": "filterFieldsByName",
        "options": {"include": {"names": list(names)}},
    }


def _ensure_field_projection(panel: dict[str, Any], names: tuple[str, ...]) -> None:
    """Insert/replace ``filterFieldsByName`` right after the frame row filter.

    Shared donors ship every section's columns on each row; ``filterByValue`` on
    ``_bioetl_frame`` keeps the right rows but leaves sibling-section fields on
    the table. Consumers that previously owned a dedicated Infinity target need
    an explicit column projection.
    """
    transforms = list(panel.get("transformations") or [])
    without = [t for t in transforms if t.get("id") != "filterFieldsByName"]
    insert_at = 0
    while insert_at < len(without) and _is_frame_filter(without[insert_at]):
        insert_at += 1
    without.insert(insert_at, _project_fields(names))
    panel["transformations"] = without


# Canonical column sets for identity / FK-scope / replay-check tables.
_IDENTITY_FIELDS = ("parameter", "value")
_RECONCILIATION_FIELDS = (
    "step_id",
    "mode",
    "scope",
    "pins",
    "limit",
    "result",
    "meaning",
)
_REPLAY_CHECK_FIELDS = ("code", "result", "reason", "evidence_ref")


def _infinity_uql(
    jsonata: str, *, parser: str = "uql", url: str = SRS_URL
) -> dict[str, Any]:
    """Infinity target: JSONata in ``root_selector`` and the same UQL wrapper.

    ``parser="backend"`` evaluates ``root_selector`` on the server. ``uql``
    does not: ``/api/ds/query`` keeps the body in ``meta.custom.data`` and
    returns zero fields, so a ``-- Dashboard --`` child cannot see stages.
    An empty JSONata array stays an empty frame, not a query error.
    """
    return {
        "refId": "A",
        "type": "json",
        "source": "url",
        "parser": parser,
        "format": "table",
        "root_selector": jsonata,
        "url": url,
        "url_options": {"method": "GET", "data": ""},
        "uql": f'parse-json | jsonata "{jsonata}"',
        "datasource": dict(OPS),
    }


def _tag_rows(expr: str, frame: str) -> str:
    """Wrap a JSONata array expression with ``_bioetl_frame`` on each row."""
    return f"$map({expr}, function($row){{$merge([$row, {{'{FRAME}': '{frame}'}}])}})"


# --- Overview multi-section JSONata (single SRS HTTP) ---------------------


def _ov_domains_projection() -> str:
    """Overview domain rows with F-03 status_display projection."""
    from scripts.ops.observability.grafana._source_ui_states import (
        jsonata_status_display_expr,
    )

    status_expr = jsonata_status_display_expr()
    return (
        "($s := presentation_summary[0]; "
        "$t := presentation_trust[0].trust_status; "
        "$r := presentation_trust[0].reasons_display; "
        "$parentDomain := presentation_domains[domain = 'Workflow'][0]; "
        "$parent := $parentDomain.status_display ? $parentDomain.status_display : "
        "($parentDomain.verdict ? $parentDomain.verdict : 'UNKNOWN'); "
        "$parentLink := parent_workflow_report_path; "
        "$issues := presentation_domains[verdict != 'OK' and verdict != 'N/A' "
        "and verdict != 'SELECT RUN' and verdict != 'NO RUNS']; "
        "$map(presentation_domains, function($d) { $merge([$d, {"
        f"'status_display': {status_expr}, "
        "'reason_display': $d.reason_display, "
        "'run_execution': $s.execution_state, "
        "'execution_state': $s.execution_state, "
        "'run_verdict': ($exists($s.status_display) and $s.status_display != null "
        "and $s.status_display != '' ? $s.status_display : $s.verdict), "
        "'saved_trust': $t, "
        "'run_parent_workflow': $parentLink ? "
        "'[' & $parent & '](' & $parentLink & ')' : $parent, "
        "'run_parent_reason': $parentDomain.reason = 'workflow_failed' ? "
        "'Parent workflow failed' : "
        "($parentDomain.verdict = 'ERROR' ? $parentDomain.reason_display : null), "
        "'run_reason': $count($issues) > 0 ? $join($map($issues, function($d) { "
        "$d.domain & ': ' & ($d.reason = 'run_observation_missing' ? "
        "'Result not recorded' : $d.reason_display) }), '; ') : "
        "(($s.verdict = 'OK' or $s.verdict = 'SELECT RUN' or "
        "$s.verdict = 'NO RUNS') ? ($r ? $r : $s.reason) : $s.reason)"
        f", '{FRAME}': 'domains'}}]) }}))"
    )


_OV_DOMAINS = _ov_domains_projection()


# Operator-facing Reason cells keep aliases; F-06 shows the complete text
# (no $substring truncation). Raw codes stay in Reason details for Inspect.
_RUN_REASON_PREVIEW = (
    "function($reason){("
    "$reason in ['Workflow: workflow_failed', 'Workflow: Parent workflow failed'] ? "
    "'Workflow failed' : $reason = 'Workflow: workflow_parent_not_finalized' or "
    "$reason = 'workflow_parent_not_finalized' ? "
    "'Parent workflow completion has not been recorded' : "
    "$reason = 'Provider: run_preflight_provider_observation' ? "
    "'Provider: saved preflight observation' : $reason)}"
)
_DOMAIN_REASON_PREVIEW = (
    "function($reason){("
    "$reason = 'run_preflight_provider_observation' ? "
    "'Provider preflight check' : $reason)}"
)
# Visible Overview card. Source columns stay on the donor row; 9603 hides them
# and shows this escaped HTML table so Reason can use the full panel width.
_OV_STATUS_CARD_HELPERS = (
    "$esc := function($v){("
    "$s := $string($exists($v) and $v != null and $v != '' ? $v : 'UNKNOWN'); "
    "$replace($replace($replace($replace($s, '&', '&amp;'), '<', '&lt;'), '>', '&gt;'), '\"', '&quot;')"
    ")}; "
    "$reasonLabel := function($reason){("
    "$reason = 'Archive missing' or $reason = 'archive_evidence_not_recorded' ? 'No verified archive' : "
    "$reason = 'execution_success' ? 'Processing completed' : "
    "$reason = 'standalone_pipeline' ? 'Standalone pipeline' : "
    "$reason = 'run_dq_threshold_evaluation' ? 'Data quality checks' : "
    "$reason = 'run_preflight_provider_observation' ? 'Provider preflight check' : "
    "$reason = 'run_gold_schema_validation' ? 'Gold schema validation' : "
    "$reason = 'run_observation_missing' ? 'Result not recorded' : "
    "$reason = 'no_gold_candidates' ? 'No Gold candidates' : "
    "$reason = 'Saved run evidence; CURRENT and chart coverage are separate' ? 'Saved run evidence' : "
    "$reason = 'workflow_parent_not_finalized' or $reason = 'Workflow: workflow_parent_not_finalized' ? "
    "'Parent workflow completion has not been recorded' : "
    "$reason = 'Provider: run_preflight_provider_observation' ? 'Provider: saved preflight observation' : "
    "$reason)}; "
    "$parentCell := function($parent){("
    "$text := $string($exists($parent) and $parent != null and $parent != '' ? $parent : 'UNKNOWN'); "
    "$href := $contains($text, '](') and $substring($text, 0, 1) = '[' ? "
    "$substringBefore($substringAfter($text, ']('), ')') : ''; "
    "$label := $href != '' ? $substringBefore($substringAfter($text, '['), '](') : $text; "
    "$href != '' and $substring($href, 0, 1) = '/' ? "
    "'<a href=' & '\"' & $esc($href) & '\"' & '>' & $esc($label) & '</a>' : $esc($text)"
    ")}; "
    "$statusCard := function($row, $brief){"
    "'<table width=100%><tbody><tr><td><strong>Processing</strong><br>' & "
    "$esc($row.execution_state) & "
    "'</td><td><strong>Parent workflow</strong><br>' & $parentCell($row.run_parent_workflow) & "
    "'</td></tr><tr><td><strong>Trust</strong><br>' & $esc($row.saved_trust) & "
    "'</td><td><strong>Overall verdict</strong><br>' & $esc($row.run_verdict) & "
    "'</td></tr><tr><td colspan=2><strong>Reason</strong><br>' & "
    "$esc($reasonLabel($brief)) & "
    "'</td></tr></tbody></table>'}; "
)
_OV_DOMAINS = (
    "($preview := "
    + _RUN_REASON_PREVIEW
    + "; $domainPreview := "
    + _DOMAIN_REASON_PREVIEW
    + "; "
    + _OV_STATUS_CARD_HELPERS
    + "$map("
    + _OV_DOMAINS
    + ", function($row){( "
    "$brief := $row.run_verdict = 'SELECT RUN' ? 'Choose a Run ID' : "
    "($row.run_parent_reason ? $row.run_parent_reason : "
    "$preview($row.run_reason)); "
    "$merge([$row, {"
    "'domain_reason_brief': $domainPreview($row.reason_display), "
    "'run_reason_brief': $brief, "
    "'run_status_card': $statusCard($row, $brief)}]) )}))"
)
_REASON_PREVIEW_NOTE_LEGACY = (
    " Reason is a shortened preview; Inspect Data retains complete Reason details."
)
_REASON_FULL_TEXT_NOTE = (
    " Reason shows the complete operator-facing explanation; Inspect Data "
    "retains the raw Reason details."
)


def _stamp_reason_full_text_note(panel: dict[str, Any]) -> None:
    """Replace the legacy shortened-preview note with the F-06 full-text note."""
    description = str(panel.get("description") or "")
    if _REASON_PREVIEW_NOTE_LEGACY in description:
        description = description.replace(_REASON_PREVIEW_NOTE_LEGACY, "")
    if _REASON_FULL_TEXT_NOTE not in description:
        description += _REASON_FULL_TEXT_NOTE
    panel["description"] = description


_OV_IDENTITY = (
    "($v := function($x){$exists($x) and $x != '' ? $string($x) : "
    "'Not recorded'}; "
    "$s := summary[0]; "
    + _TIMESTAMP_SECONDS
    + "$identityPipeline := $type(pipeline) = 'string' and $trim(pipeline) != '' and "
    "$not($lowercase($trim(pipeline)) in ['all','$__all','.*','unknown','-']) "
    "and $not(evidence_availability = 'UNAVAILABLE') ? pipeline : "
    "($s.status_display ? $s.status_display : 'Not recorded'); "
    "$start := $s.started_at ? $secs($s.started_at) : null; "
    "$end := $s.completed_at ? $secs($s.completed_at) : null; "
    f"$map(["
    "{'parameter':'Run ID','value':$v(run_id)},"
    "{'parameter':'Pipeline','value':$identityPipeline},"
    "{'parameter':'Run Type','value':$v(run_type)},"
    "{'parameter':'Started at','value':started_at ? "
    "$substring(started_at,0,10) & ' ' & $substring(started_at,11,5) & ' ' & "
    "($substring(started_at,-1) = 'Z' or $substring(started_at,-6) = '+00:00' "
    "? 'UTC' : 'UTC' & $substring(started_at,-6)) : "
    "'Not recorded'},"
    "{'parameter':'Run duration','value':$start != null and $end != null "
    "? ($end >= $start ? ($n := $floor($end - $start + 0.5); "
    "$parts := [$floor($n / 86400), $floor(($n % 86400) / 3600), "
    "$floor(($n % 3600) / 60), $n % 60]; "
    "$units := [' d', ' h', ' min', ' s']; "
    "$n = 0 ? '0 s' : $join($map($parts, function($v, $i)"
    "{$v > 0 ? $string($v) & $units[$i]}), ' ')) : "
    "'Not recorded') : 'Not recorded'}"
    f"], function($row){{$merge([$row, {{'{FRAME}':'identity'}}])}}))"
)

_OV_PROVIDER = (
    "($d := presentation_domains[domain = 'Provider'][0]; "
    "$cached := $d.reason = 'cached_bronze_no_remote_probe'; "
    "$saved := evidence_availability in ['AVAILABLE', 'legacy_no_snapshot']; "
    + PROVIDER_REPORT_LABEL
    + "$completed := summary[0].completed_at; "
    + _TIMESTAMP_SECONDS
    + "$age := $completed ? $floor($millis()/1000 - $secs($completed)) : null; "
    "$seconds := $age != null ? ($age >= 0 ? $age : 0) : 0; "
    "$parts := [$floor($seconds/86400), $floor(($seconds%86400)/3600), "
    "$floor(($seconds%3600)/60)]; "
    "$units := [' d',' h',' min']; "
    "$elapsed := $join($map($parts,function($v,$i)"
    "{$v>0 ? $string($v)&$units[$i]}),' '); "
    "$observed := $age != null ? ($age >= 0 ? "
    "($age < 60 ? 'Just now' : $elapsed & ' ago') : 'Not recorded') : 'Not recorded'; "
    "$map(provider_checks, function($p) {( "
    "$source := $cached ? 'Cached Bronze' : ($p.data_source ? $p.data_source : "
    "($d.reason = 'run_preflight_provider_observation' and $p.evidence = 'PRESENT' "
    "? 'Provider check' : 'UNKNOWN')); "
    "$performed := $cached ? 'No' : ($p.evidence = 'PRESENT' ? 'Yes' : 'UNKNOWN'); "
    "$result := $cached ? '—' : "
    "($exists($p.check_result_display) and $p.check_result_display != null "
    "and $p.check_result_display != '' ? $p.check_result_display : "
    "($p.check_result = 'QUERY ERROR' ? 'SOURCE ERROR' : "
    "($p.check_result = 'SOURCE TIMEOUT' or $p.check_result = 'SOURCE QUEUE' "
    "or $p.check_result = 'SOURCE ERROR' ? $p.check_result : "
    "($p.evidence = 'PRESENT' and $p.check_result ? $p.check_result : 'UNKNOWN')))); "
    "$reason := $d.reason_display; "
    "$merge([$p, {'data_source': $source, 'check_performed': $performed, "
    "'check_result_display': $result, 'reason': $reason, "
    "'observed_display': $observed, 'report_label': $reportLabel, "
    "'provider_check_scope': $p.provider and $p.provider != '—' ? "
    "'First provider: ' & $string($p.provider) : 'Provider not recorded', "
    "'provider_check_note': $cached ? 'Cached Bronze; API not called. Probe time: N/A (not performed).' : "
    "($reason ? $reason & '. ' : '') & 'Probe time: ' & "
    "($p.evidence = 'PRESENT' and $p.observed_at ? $string($p.observed_at) : 'Not recorded')"
    f", '{FRAME}': 'provider'}}]) )}}))"
)

# Fold funnel removal counters into the shared SRS donor so Overview 9460 can
# reuse panel 9002 via Dashboard datasource (R1-20 / #14115). A separate
# Infinity target previously joined the same endpoint only for these fields.
_MERGED_PRR = (
    "($r := function($s,$o){$exists($s.removals[outcome=$o]) ? "
    "$sum($s.removals[outcome=$o].count) : ($s.tracking = 'full' ? 0 : null)}; "
    "$ratio := function($s,$n){$s.tracking='full' and $type($s.records_in)='number' "
    "and $type($n)='number' ? ($s.records_in>0 and $n>=0 and $n<=$s.records_in ? "
    "100*$n/$s.records_in : null) : null}; "
    # Preserve project_stage_diagnostics() states (UNFINISHED/INCOMPLETE); join
    # funnel only for removal counters and percentages.
    "$funnel := $exists(quality_evidence.funnel) ? quality_evidence.funnel : []; "
    "$diags := $exists(stage_diagnostics) ? stage_diagnostics : []; "
    "$map($diags, function($d){($s := $funnel[stage_id=$d.stage_id][0]; "
    "$excluded := $exists($s) and $s.tracking='full' and $type($s.removals)='array' "
    "? $sum($append([0], $s.removals[outcome='excluded_by_contract'].count)) : null; "
    "$merge([$d, {"
    "'_bioetl_frame':'stages', "
    "'quarantined': $exists($s) ? $r($s,'quarantined') : null, "
    "'excluded': $exists($s) ? $r($s,'excluded_by_contract') : null, "
    "'deduplicated': $exists($s) ? $r($s,'deduplicated') : null, "
    "'filtered_out': $exists($s) ? $r($s,'filtered_out') : null, "
    "'excluded_pct': $exists($s) ? $ratio($s,$excluded) : null, "
    "'saved_pct': $exists($s) ? $ratio($s,$s.records_out) : null"
    "}]))}))"
)
_OV_STAGES = _MERGED_PRR
_OV_SOURCE_STATE = (
    "$reasonCode := reason ? reason : (summary[0].reason ? summary[0].reason : ''); "
    "$sourceFailed := verdict = 'QUERY ERROR' or execution_state = 'QUERY ERROR'; "
    "$sourceLabel := $reasonCode = 'deadline_exceeded' ? 'SOURCE TIMEOUT' : "
    "($reasonCode = 'capacity_exhausted' or $reasonCode = 'shutting_down' ? 'SOURCE QUEUE' : 'SOURCE ERROR'); "
    "$sourceDetail := $sourceLabel & ($reasonCode != '' ? ' — ' & $reasonCode : ''); "
)
# A missing or empty reconciliation array must not throw (that blanks the whole
# donor) and must not render as a silent empty table.
_OV_RECON = (
    "($recon := $type(reconciliation_display) = 'array' ? reconciliation_display : []; "
    + _OV_SOURCE_STATE
    + "$gap := verdict = 'SELECT RUN' ? 'N/A' : (verdict = 'NO RUNS' ? 'NO RECORDS' : "
    "($sourceFailed ? $sourceLabel : ($reasonCode = 'ledger_missing' ? 'UNKNOWN' : null))); "
    "$gap != null ? [{'step_id':'—', 'mode':'NO DATA', 'scope':'—', 'pins':'—', 'limit':'—', "
    "'result':$gap, 'meaning': $gap = 'N/A' ? 'N/A — no Run ID selected' : "
    "($gap = 'NO RECORDS' ? 'NO RECORDS — no runs in scope' : "
    "($sourceFailed ? $sourceDetail : 'UNKNOWN — run ledger missing')), "
    "'_bioetl_frame':'reconciliation'}] : $count($recon) > 0 ? "
    "$map($recon, function($row){$merge([$row, "
    "($row.result = 'UNKNOWN' and $row.meaning = 'no_runs_in_scope') ? "
    "{'result': 'NO RECORDS', 'meaning': 'NO RECORDS — no runs in scope'} : {}, "
    "{'_bioetl_frame': 'reconciliation'}])}) : "
    "[{'step_id': '—', 'mode': 'NO DATA', 'scope': '—', 'pins': '—', 'limit': '—', "
    "'result': verdict = 'SELECT RUN' ? 'N/A' : "
    "(verdict = 'NO RUNS' ? 'NO RECORDS' : 'NO DATA'), "
    "'meaning': verdict = 'SELECT RUN' ? 'N/A — no Run ID selected' : "
    "(verdict = 'NO RUNS' ? 'NO RECORDS — no runs in scope' : "
    "'NO DATA — FK comparison rows were not returned'), "
    "'_bioetl_frame': 'reconciliation'}])"
)
_OV_EXCL = (
    "($hasLimits := $type(contract_exclusions_soft_limit) = 'number' "
    "and $type(contract_exclusions_hard_limit) = 'number'; "
    + _OV_SOURCE_STATE
    + "$bronzeOut := quality_evidence.funnel[stage_id='bronze'][0].records_out; "
    f"[{{'status': (verdict='{_SELECT_RUN}' or verdict='{_NO_RUNS}') ? verdict : "
    f"($sourceFailed ? $sourceLabel : ($reasonCode = 'ledger_missing' ? 'UNKNOWN' : "
    f"($exists(contract_exclusions_status) and contract_exclusions_status != '' "
    f"? contract_exclusions_status : 'NO DATA'))), "
    f"'detail': verdict='{_SELECT_RUN}' ? 'N/A — Choose a run' : "
    f"(verdict='{_NO_RUNS}' ? 'NO RECORDS — No runs in scope' : "
    f"($sourceFailed ? $sourceDetail : "
    f"($reasonCode = 'ledger_missing' ? 'Run ledger missing' : ($type(contract_exclusions_rate) = 'number' ? "
    f"($bronzeOut = 0 and contract_exclusions_rate = 0 ? '0% · empty Bronze output' : "
    f"$string($round(contract_exclusions_rate*100,6)) & '% of Bronze output') : "
    f"($hasLimits ? 'Accounting incomplete; inspect stages' : 'Limits unavailable; check config'))))), "
    f"'limits': $hasLimits ? "
    f"'Config: WARN ≥ ' & $string($round(contract_exclusions_soft_limit*100,6)) "
    f"& '% · CRIT ≥ ' & $string($round(contract_exclusions_hard_limit*100,6)) "
    f"& '%' : '', "
    f"'{FRAME}': 'exclusions'}}])"
)
# Zero checkpoint rows are a successful empty frame. Grafana then draws a blank
# table, which cannot be told apart from a broken query. Keep comparison rows
# when present and only prepend an explicit state row for MISSING anchors or
# missing Run ID (including selected_run_id=null).
_CHECKPOINT_EMPTY_ROWS = (
    "($listed := $type(rows) = 'array' ? rows : []; "
    "$hasRun := $exists(selected_run_id) and selected_run_id != null and "
    "selected_run_id != '' and selected_run_id != '-' and selected_run_id != 'All'; "
    "$timeout := $exists(status) and (status = 'scope_resolve_timeout' or "
    "status = 'evidence_build_timeout'); "
    "$msg := $exists(message) and message != ''; "
    "$state := function($status, $current){("
    "{'anchor': '—', 'status': $status, 'current_value_short': $current, "
    "'current_value_full': $current, 'checkpoint_value_short': '—', "
    "'checkpoint_value_full': '—'"
    "})}; "
    "$timeout or $msg ? "
    "($count($listed) > 0 ? $listed : [$state('NO DATA', "
    "$msg ? message : 'NO DATA — checkpoint comparison request timed out')]) : "
    "($not($hasRun) ? [$state('N/A', 'N/A — no Run ID selected')] : "
    "(($exists(checkpoint_compare) and checkpoint_compare.status = 'MISSING') ? "
    "$append($listed, [$state('NO RECORDS', "
    "'NO RECORDS — checkpoint anchors were not recorded for this run')]) : "
    "($count($listed) > 0 ? $listed : [$state('NO DATA', "
    "'NO DATA — checkpoint comparison returned no rows')])))"
    ")"
)
_READ_LATENCY_DESCRIPTION = (
    "Quantile selector for Track Global Read Latency, not a duration. "
    "p95 stores histogram quantile 0.95. Values are stored in seconds; "
    "Grafana may display sub-second samples as ms. 0.95 is the quantile, "
    "not the latency."
)


def _append_many(*parts: str) -> str:
    """Nest binary JSONata ``$append`` calls across many arrays."""
    if not parts:
        return "[]"
    expr = parts[0]
    for part in parts[1:]:
        expr = f"$append({expr}, {part})"
    return expr


_DONOR_SCHEMA = (
    "{"
    + ", ".join(
        f"'{field}': null"
        for field in (
            "_bioetl_frame",
            "domain",
            "verdict",
            "status",
            "detail",
            "reason",
            "reason_display",
            "domain_reason_brief",
            "run_reason_brief",
            "status_display",
            "run_execution",
            "run_verdict",
            "saved_trust",
            "run_reason",
            "parameter",
            "value",
            "provider",
            "data_source",
            "check_performed",
            "check_result",
            "check_result_display",
            "provider_check_note",
            "evidence",
            "observed_at",
            "observed_display",
            "report_label",
            "stage_id",
            "stage_name",
            "tracking",
            "records_in",
            "records_out",
            "removals",
            "execution_state",
            "workflow",
            "pipeline",
            "run_type",
            "run_id",
            "started_at",
            "completed_at",
            "reasons_count",
            "reasons_display",
            "trust_status",
            "trust_reasons_action",
            "trust_action_note",
            "result",
            "step_id",
            "mode",
            "scope",
            "pins",
            "limit",
            "meaning",
            "check_id",
            "replay_ready",
            "readiness",
            "Run duration",
            "trust",
        )
    )
    + "}"
)


def _normalized_donor(
    *parts: str, selection_context: bool = False, extra_fields: tuple[str, ...] = ()
) -> str:
    """Give every donor row the same columns before Grafana builds a frame."""
    extra_schema = "".join(f", '{field}': null" for field in extra_fields)
    schema = _DONOR_SCHEMA[:-1] + extra_schema + "}"
    if selection_context:
        schema = schema[:-1] + ", 'context': null, 'context_checked_at': null}"
        parts = (*parts, RUN_SELECTION_CONTEXT)
    appended = _append_many(*parts)
    return (
        f"($schema := {schema}; "
        f"$map({appended}, function($row){{$merge([$schema, $row])}}))"
    )


_OV_DONOR = _normalized_donor(
    _OV_DOMAINS,
    _OV_IDENTITY,
    _OV_PROVIDER,
    _OV_STAGES,
    _OV_RECON,
    _OV_EXCL,
    selection_context=True,
    extra_fields=(
        "run_parent_workflow",
        "run_parent_reason",
        "run_status_card",
        "provider_check_scope",
        "limits",
    ),
)

# --- DQ donor -------------------------------------------------------------


def _status_frame_display_expr(summary_expr: str = "presentation_summary[0]") -> str:
    """Prefer summary status_display; else map QUERY ERROR by reason (F-03).

    TIMEOUT/QUEUE only for known reasons; otherwise keep ``verdict`` so Overall
    verdict is not collapsed to SOURCE ERROR ahead of value maps.
    """
    return (
        f"($s := {summary_expr}; "
        f"$exists($s.status_display) and $s.status_display != null "
        f"and $s.status_display != '' ? $s.status_display : "
        f"($s.verdict = 'QUERY ERROR' ? "
        f"($s.reason = 'deadline_exceeded' ? '{SOURCE_TIMEOUT}' : "
        f"($s.reason = 'capacity_exhausted' or $s.reason = 'shutting_down' "
        f"? '{SOURCE_QUEUE}' : $s.verdict)) : $s.verdict))"
    )


# Only an explicit Data Quality row can attest to the domain. Selection and
# source failures describe the whole request and can arrive without that row.
_DQ_STATUS = (
    "($d := presentation_domains[domain = 'Data Quality'][0]; "
    f"$run := {_status_frame_display_expr()}; "
    "$selection := $run in ['SELECT RUN', 'NO RUNS']; "
    "$failure := $run in ['QUERY ERROR', 'SOURCE TIMEOUT', 'SOURCE QUEUE', "
    "'SOURCE ERROR', 'Source unavailable']; "
    "$mismatch := presentation_summary[0].reason = 'selector_context_mismatch'; "
    "$assessed := $type($d.verdict) = 'string' and $trim($d.verdict) != ''; "
    "[$merge([presentation_summary[0], {"
    "'dq_status_display': $selection or $failure or $mismatch ? $run : "
    f"($assessed ? {jsonata_status_display_expr()} : 'INCOMPLETE'), "
    "'dq_reason_display': $mismatch ? 'Not assessed: selection mismatch' : "
    "$selection ? ($run = 'SELECT RUN' ? 'Choose a run' : "
    "'No runs in the selected scope') : ($failure ? presentation_summary[0].reason : "
    "($assessed ? ($d.reason_display ? $d.reason_display : $d.reason) : "
    "'Data Quality assessment not recorded')), "
    "'status_display': $run, "
    "'saved_trust': presentation_trust[0].trust_status, "
    "'reason_display': $mismatch ? 'Run does not match filters' : "
    "($issues := presentation_domains[verdict != 'OK' and "
    "verdict != 'N/A' and verdict != 'SELECT RUN' and verdict != 'NO RUNS']; "
    "$count($issues) > 0 ? $join($map($issues, function($d) { "
    "$d.domain & ': ' & ($d.reason = 'run_observation_missing' ? "
    "'Result not recorded' : $d.reason_display) }), '; ') : "
    "((presentation_summary[0].verdict = 'OK' or "
    "presentation_summary[0].verdict = 'SELECT RUN' or "
    "presentation_summary[0].verdict = 'NO RUNS') ? "
    "(presentation_trust[0].reasons_display ? "
    "presentation_trust[0].reasons_display : presentation_summary[0].reason) : "
    f"presentation_summary[0].reason)), '{FRAME}': 'status'}}])])"
)

_DQ_DOMAINS = _tag_rows("presentation_domains", "domains")
_DQ_STAGES = (
    "($r := function($s,$o){$exists($s.removals[outcome=$o]) ? "
    "$sum($s.removals[outcome=$o].count) : ($s.tracking = 'full' ? 0 : null)}; "
    # Missing or empty diagnostics are an empty stage frame, not a query error.
    "$funnel := $exists(quality_evidence.funnel) ? quality_evidence.funnel : []; "
    "$diags := $exists(stage_diagnostics) ? stage_diagnostics : []; "
    "$map($diags, function($d){($s := $funnel[stage_id=$d.stage_id][0]; "
    "$merge([$d, {"
    "'quarantined': $exists($s) ? $r($s,'quarantined') : null, "
    "'excluded': $exists($s) ? $r($s,'excluded_by_contract') : null, "
    "'deduplicated': $exists($s) ? $r($s,'deduplicated') : null, "
    "'filtered_out': $exists($s) ? $r($s,'filtered_out') : null, "
    + f"'{FRAME}': 'stages'"
    + "}]))}))"
)

_DQ_STAGEINPUT = _tag_rows(_DQ_ACCOUNTING_INPUTS, "stageinput")

_DQ_IDENTITY_ACTION = (
    "($id := presentation_summary[0].run_id; "
    "$selected := $exists($id) and $contains($string($id), "
    "/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/); "
    "[{'_bioetl_frame': 'identity_action', "
    "'action': $selected ? 'Open run identity' : 'Open Run Explorer', "
    "'action_path': $selected ? '/d/bioetl-overview-v2/3-run-overview' "
    ": '/d/bioetl-run-explorer-v1/1-run-explorer', "
    "'action_query': $selected ? 'viewPanel=9300' : 'var-lookup_run_id='}])"
)
_DQ_DONOR = _normalized_donor(
    _DQ_STATUS,
    _DQ_DOMAINS,
    _DQ_STAGES,
    _DQ_STAGEINPUT,
    _DQ_IDENTITY_ACTION,
    selection_context=True,
    extra_fields=(
        "action",
        "action_path",
        "action_query",
        "dq_status_display",
        "dq_reason_display",
    ),
)

# --- Incident donor -------------------------------------------------------

_INC_STATUS = (
    "($issues := presentation_domains[verdict != 'OK' and verdict != 'N/A' "
    "and verdict != 'SELECT RUN' and verdict != 'NO RUNS']; "
    "[$merge([presentation_summary[0], {"
    f"'status_display': {_status_frame_display_expr()}, "
    "'saved_trust': presentation_trust[0].trust_status, "
    "'reason_display': $count($issues) > 0 ? $join($map($issues, function($d) { "
    "$d.domain & ': ' & ($d.reason = 'run_observation_missing' ? "
    "'Result not recorded' : $d.reason_display) }), '; ') : "
    "((presentation_summary[0].verdict = 'OK' or "
    "presentation_summary[0].verdict = 'SELECT RUN' or "
    "presentation_summary[0].verdict = 'NO RUNS') ? "
    "(presentation_trust[0].reasons_display ? "
    "presentation_trust[0].reasons_display : presentation_summary[0].reason) : "
    # Close merge object/array, status array, and the outer `($issues := …)` block.
    f"presentation_summary[0].reason), '{FRAME}': 'status'}}])])"
)

_INC_DOMAINS = _tag_rows("presentation_domains", "domains")
_INC_DURATION = (
    # Backend $toMillis of a full offset timestamp keeps only the UTC date, while
    # a Z timestamp includes the clock. Anchor on the calendar date, then add the
    # clock. The fraction stops at Z/z/+/- and is scaled by its own length:
    # $substring($t,20,6) pulls the zone into $number for ".123Z" and fails the
    # whole donor. A missing timestamp stays null, not 0 and not a query error.
    "($s := summary[0]; "
    "$a := $s.started_at; $b := $s.completed_at; "
    + _TIMESTAMP_SECONDS
    + "$start := $a ? $secs($a) : null; "
    "$end := $b ? $secs($b) : null; "
    # Compare only after both ends exist: this backend evaluates `>=` on null
    # and fails the whole donor (QUERY ERROR) instead of leaving the stat empty.
    "$duration := $start != null and $end != null ? ($end >= $start ? $end - $start : null) : null; "
    "$reason := reason ? reason : $s.reason; "
    "$state := verdict = 'SELECT RUN' or execution_state = 'SELECT RUN' ? 'SELECT RUN' : "
    "(verdict = 'NO RUNS' or execution_state = 'NO RUNS' ? 'NO RUNS' : "
    "(verdict = 'QUERY ERROR' or execution_state = 'QUERY ERROR' ? "
    "($reason = 'deadline_exceeded' ? 'SOURCE TIMEOUT' : "
    "($reason = 'capacity_exhausted' or $reason = 'shutting_down' ? 'SOURCE QUEUE' : 'SOURCE ERROR')) : "
    "($duration = null ? 'UNKNOWN · missing or invalid timestamps' : null))); "
    "[{'Run duration': $state = null ? $duration : null, 'Duration status': $state, "
    f"'Duration display': $state = null ? $duration : $state, '{FRAME}': 'duration'}}])"
)
_INC_DONOR = _normalized_donor(
    _INC_STATUS,
    _INC_DOMAINS,
    _INC_DURATION,
    extra_fields=("Duration status", "Duration display"),
)

# --- Control Plane donor --------------------------------------------------

_CP_TRUST = (
    "[presentation_trust.($base := $sift($, function($v,$k)"
    "{$k != 'trust_reasons_action'}); $merge([$base, "
    "($type(reasons_count)='number' ? reasons_count > 0 : false) ? {'trust_reasons_action':'View trust reasons'} : "
    "{'trust_action_note': trust_status = 'SELECT RUN' "
    f"? '{REPLAY_NEXT_ACTION[REPLAY_SELECT_RUN]}' "
    ": (reasons_count = 0 ? 'No trust issues' : 'Not assessed')}"
    f", {{'{FRAME}': 'trust'}}]))]"
)
_CP_REPLAY_READY = (
    "[$map(replay_readiness, function($row) {"
    "($first := $split($row.blockers ? $row.blockers : '', ', ')[0]; "
    f"$actions := {json.dumps(REPLAY_NEXT_ACTION)}; "
    "$action := $lookup($actions, $row.verdict); "
    "$explanation := $row.verdict = 'BLOCKED' and $first and $first != '—' "
    "? 'First blocker: ' & $replace($first, '_', ' ') & ' · ' & $action "
    ": ($action ? $action : $row.explanation); "
    "$merge([$row, {'explanation': $explanation, "
    "'detail': $explanation ? $explanation : 'Open replay checks for details', "
    f"'{FRAME}': 'replay_readiness'"
    "}]))})]"
)
_CP_REPLAY_CHECKS = (
    "$map($map(replay_checks, function($check,$index){"
    "{'check':$check,'ordinal':$index}})"
    "^(check.result='fail' ? 0 : check.result='unknown' ? 1 : "
    "check.result='pass' ? 2 : 3, ordinal).check, function($row){"
    f"$merge([$row, {{'{FRAME}': 'replay_checks'}}])}})"
)
_CP_DONOR = _normalized_donor(_CP_TRUST, _CP_REPLAY_READY, _CP_REPLAY_CHECKS)

_CP_SCOPE_HTML = (
    '<div style="padding:4px 10px;border-left:4px solid #6b7280;line-height:1.2;'
    'font-size:16px;white-space:normal;overflow-wrap:anywhere;max-width:96ch">'
    "${pipeline:text}<br>"
    '<code style="font:inherit;background:none;border:0;padding:0;'
    'user-select:all">${run_id}</code><br>'
    '<a href="/d/bioetl-control-plane-v1/2-replay-readiness?'
    "${workflow:queryparam}&amp;${pipeline:queryparam}&amp;${run_type:queryparam}"
    '&amp;${run_id:queryparam}&amp;viewPanel=9423&amp;${__url_time_range}">'
    "<em>Review Exact Replay Checks</em></a>"
    " · "
    '<a href="/d/bioetl-control-plane-v1/2-replay-readiness?'
    "${workflow:queryparam}&amp;${pipeline:queryparam}&amp;${run_type:queryparam}"
    '&amp;${run_id:queryparam}&amp;viewPanel=9408&amp;${__url_time_range}">'
    "<em>Review Replay Evidence</em></a>"
    "</div>"
)


def _advance_jsonata_string(expression: str, index: int) -> int:
    """Return the index after a single-quoted JSONata literal starting at ``index``."""
    escape = False
    cursor = index + 1
    while cursor < len(expression):
        char = expression[cursor]
        if escape:
            escape = False
        elif char == "\\":
            escape = True
        elif char == "'":
            return cursor + 1
        cursor += 1
    return len(expression)


_JSONATA_PAIRS = {")": "(", "]": "[", "}": "{"}
_JSONATA_OPENS = frozenset(_JSONATA_PAIRS.values())


def _consume_jsonata_bracket(stack: list[str], char: str) -> bool:
    """Update ``stack`` for one bracket char; False when unbalanced."""
    if char in _JSONATA_OPENS:
        stack.append(char)
        return True
    if char not in _JSONATA_PAIRS:
        return True
    if not stack or stack[-1] != _JSONATA_PAIRS[char]:
        return False
    stack.pop()
    return True


def _jsonata_brackets_balanced(expression: str) -> bool:
    """Return True when ``()[]{}`` are balanced outside single-quoted literals."""
    stack: list[str] = []
    index = 0
    while index < len(expression):
        char = expression[index]
        if char == "'":
            index = _advance_jsonata_string(expression, index)
            continue
        if not _consume_jsonata_bracket(stack, char):
            return False
        index += 1
    return not stack


def _assert_donor_jsonata_balanced() -> None:
    donors = {
        "_OV_DONOR": _OV_DONOR,
        "_OV_RECON": _OV_RECON,
        "_OV_EXCL": _OV_EXCL,
        "_CHECKPOINT_EMPTY_ROWS": _CHECKPOINT_EMPTY_ROWS,
        "_DQ_DONOR": _DQ_DONOR,
        "_INC_DONOR": _INC_DONOR,
        "_CP_DONOR": _CP_DONOR,
        "_MERGED_PRR": _MERGED_PRR,
        "_OV_DOMAINS": _OV_DOMAINS,
        "_OV_PROVIDER": _OV_PROVIDER,
        "_DQ_STAGES": _DQ_STAGES,
        "_INC_STATUS": _INC_STATUS,
    }
    broken = [
        name for name, expr in donors.items() if not _jsonata_brackets_balanced(expr)
    ]
    if broken:
        raise ValueError(f"unbalanced JSONata donor expression(s): {', '.join(broken)}")


def _regex_pattern(item: Any) -> str | None:
    if not isinstance(item, dict) or item.get("type") != "regex":
        return None
    return str((item.get("options") or {}).get("pattern") or "")


def _value_mapping_options(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("type") != "value":
        return None
    options = item.get("options")
    return options if isinstance(options, dict) else None


def _ensure_selection_status_value_maps(
    mappings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    """Keep A1 SELECT RUN and A2 empty-catalog NO RUNS as gray value maps."""
    required = {
        _SELECT_RUN: {"text": _SELECT_RUN, "color": "gray"},
        _NO_RUNS: {"text": _NO_RUNS, "color": "gray"},
        "NO DATA": {"text": "NO DATA", "color": "gray"},
        _NO_RECORDS: {"text": _NO_RECORDS, "color": "gray"},
        "N/A": {"text": "N/A", "color": "gray"},
    }
    changed = False
    value_maps = [
        (index, options)
        for index, item in enumerate(mappings)
        if (options := _value_mapping_options(item)) is not None
    ]
    if value_maps:
        index, options = value_maps[0]
        merged = dict(options)
        for key, value in required.items():
            if merged.get(key) != value:
                merged[key] = value
                changed = True
        if changed:
            mappings = list(mappings)
            mappings[index] = {"type": "value", "options": merged}
    else:
        mappings = list(mappings)
        mappings.append({"type": "value", "options": dict(required)})
        changed = True
    return mappings, changed


def _ensure_exclusions_crit_color(panel: dict[str, Any]) -> None:
    """Canvas 9482 colors CRIT and keeps selection empties distinct from UNKNOWN."""
    defaults = panel.setdefault("fieldConfig", {}).setdefault("defaults", {})
    mappings = list(defaults.get("mappings") or [])
    changed = False
    if not any(_regex_pattern(item) == "^CRIT.*" for item in mappings):
        insert_at = next(
            (
                index
                for index, item in enumerate(mappings)
                if (_regex_pattern(item) or "").startswith("^ERROR")
            ),
            len(mappings),
        )
        mappings.insert(
            insert_at,
            {
                "type": "regex",
                "options": {"pattern": "^CRIT.*", "result": {"color": "red"}},
            },
        )
        changed = True
    # No-selection / empty catalog must not reuse the UNKNOWN value map.
    mappings, map_changed = _ensure_selection_status_value_maps(mappings)
    changed = changed or map_changed
    if changed:
        defaults["mappings"] = mappings
    description = str(panel.get("description") or "")
    if "hard limit ERROR" in description:
        panel["description"] = description.replace(
            "hard limit ERROR", "hard limit CRIT"
        )


def _stamp_no_runs_into_mapping_list(mappings: Any) -> None:
    if not isinstance(mappings, list):
        return
    for item in mappings:
        options = _value_mapping_options(item)
        if options is not None and _SELECT_RUN in options:
            options.setdefault(_NO_RUNS, {"text": _NO_RUNS, "color": "gray"})


def _stamp_no_runs_into_override(override: Any) -> None:
    """Stamp A2 empty-catalog maps into one fieldConfig override block."""
    if not isinstance(override, dict):
        return
    for prop in override.get("properties") or []:
        if isinstance(prop, dict) and prop.get("id") == "mappings":
            # Grafana stores mappings as properties id=mappings value=[...]
            _stamp_no_runs_into_mapping_list(prop.get("value"))


def _stamp_no_runs_on_panel(panel: dict[str, Any]) -> None:
    """Stamp defaults + override value maps on one panel (not nested children)."""
    field_config = panel.get("fieldConfig") or {}
    defaults = field_config.get("defaults") or {}
    _stamp_no_runs_into_mapping_list(defaults.get("mappings"))
    for override in field_config.get("overrides") or []:
        _stamp_no_runs_into_override(override)


def _walk_panels_stamp_no_runs(panels: list[Any]) -> None:
    """Depth-first stamp of A2 empty-catalog maps across a panel tree."""
    stack = list(panels or [])
    while stack:
        panel = stack.pop()
        if not isinstance(panel, dict):
            continue
        _stamp_no_runs_on_panel(panel)
        nested = panel.get("panels")
        if isinstance(nested, list):
            stack.extend(nested)


def _stamp_no_runs_value_maps(data: dict[str, Any]) -> None:
    """Add A2 empty-catalog maps wherever SELECT RUN already has a value map."""
    panels = data.get("panels")
    if isinstance(panels, list):
        _walk_panels_stamp_no_runs(panels)


_COL_PROCESSING = "Processing"
_COL_OVERALL_VERDICT = "Overall verdict"
_COL_TRUST = "Trust"
_COL_REASON = "Reason"

_STATUS_DONOR_COLUMNS = frozenset(
    {_COL_PROCESSING, _COL_OVERALL_VERDICT, _COL_TRUST, _COL_REASON}
)
_LEGACY_STATUS_OVERRIDE_REMAP = {
    "Result": _COL_PROCESSING,
    "Status": _COL_OVERALL_VERDICT,
}
_DEAD_STATUS_OVERRIDE_NAMES = frozenset({"Rules", "Evidence", "Result", "Status"})

_COL_QUARANTINED = "Quarantined"
_COL_EXCLUDED = "Excluded"
_COL_DEDUPLICATED = "Deduplicated"
_COL_FILTERED_OUT = "Filtered out"

_REMOVAL_COUNTER_DISPLAY_NAMES = (
    _COL_QUARANTINED,
    _COL_EXCLUDED,
    _COL_DEDUPLICATED,
    _COL_FILTERED_OUT,
)

_REMOVAL_COUNTER_RENAMES = {
    "quarantined": _COL_QUARANTINED,
    "excluded": _COL_EXCLUDED,
    "deduplicated": _COL_DEDUPLICATED,
    "filtered_out": _COL_FILTERED_OUT,
}


def _stamp_removal_counter_unknown(panel: dict[str, Any]) -> None:
    """Keep UNKNOWN for null removal counters; panel noValue diagnoses no result."""
    field_config = panel.setdefault("fieldConfig", {})
    overrides = field_config.setdefault("overrides", [])
    for name in _REMOVAL_COUNTER_DISPLAY_NAMES:
        existing = next(
            (
                item
                for item in overrides
                if item.get("matcher") == {"id": "byName", "options": name}
            ),
            None,
        )
        if existing is None:
            existing = {
                "matcher": {"id": "byName", "options": name},
                "properties": [],
            }
            overrides.append(existing)
        props = existing.setdefault("properties", [])
        props[:] = [prop for prop in props if prop.get("id") != "noValue"]
        props.append({"id": "noValue", "value": "UNKNOWN"})


_DQ_STATUS_COLUMNS = {
    "dq_status_display": "Data Quality",
    "dq_reason_display": "DQ reason",
    "status_display": "Run verdict",
    "execution_state": _COL_PROCESSING,
    "saved_trust": _COL_TRUST,
    "reason_display": "Run reason",
}


def _status_donor_transforms(
    columns: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Select a single status row, retaining the source-aware run verdict."""
    names = columns
    if names is None:
        names = {
            "execution_state": _COL_PROCESSING,
            "status_display": _COL_OVERALL_VERDICT,
            "saved_trust": _COL_TRUST,
            "reason_display": _COL_REASON,
        }
    return [
        _filter_frame("status"),
        {"id": "limit", "options": {"limitField": 1}},
        {
            "id": "filterFieldsByName",
            "options": {"include": {"names": list(names)}},
        },
        {
            "id": "organize",
            "options": {
                "excludeByName": {},
                "indexByName": {name: i for i, name in enumerate(names)},
                "renameByName": dict(names),
            },
        },
    ]


def _strip_echo_display_name(override: dict[str, Any], target: str) -> None:
    """Drop displayName props that only repeat the post-organize column title."""
    props = override.get("properties")
    if not isinstance(props, list):
        return
    override["properties"] = [
        prop
        for prop in props
        if not (
            isinstance(prop, dict)
            and prop.get("id") == "displayName"
            and prop.get("value") == target
        )
    ]


def _retarget_status_byname_override(
    override: dict[str, Any], *, seen_targets: set[str]
) -> dict[str, Any] | None:
    """Keep, retarget, or drop one byName override for a status donor panel.

    Returns the override to retain (possibly mutated), or ``None`` to drop it.
    Non-byName overrides pass through unchanged.
    """
    matcher = override.get("matcher")
    if not isinstance(matcher, dict) or matcher.get("id") != "byName":
        return override
    name = matcher.get("options")
    if not isinstance(name, str):
        return override
    target = _LEGACY_STATUS_OVERRIDE_REMAP.get(name, name)
    if name in _DEAD_STATUS_OVERRIDE_NAMES and target not in _STATUS_DONOR_COLUMNS:
        return None
    if target not in _STATUS_DONOR_COLUMNS and name not in _STATUS_DONOR_COLUMNS:
        return override
    if target in seen_targets:
        return None
    seen_targets.add(target)
    matcher["options"] = target
    _strip_echo_display_name(override, target)
    return override


def _align_status_donor_overrides(panel: dict[str, Any]) -> None:
    """Retarget byName overrides to post-organize column titles on status donors.

    Phase 2.5 organize renames ``execution_state``→Processing and
    ``status_display``→Overall verdict. Legacy Result/Status/Rules/Evidence
    matchers miss the frame; Evidence is intentionally out of the donor field
    filter (no ``evidence_completeness`` column), so drop that override rather
    than widening the first-screen contract.
    """
    field_config = panel.setdefault("fieldConfig", {})
    overrides = field_config.setdefault("overrides", [])
    if not isinstance(overrides, list):
        return
    kept: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    for override in overrides:
        if not isinstance(override, dict):
            continue
        retained = _retarget_status_byname_override(override, seen_targets=seen_targets)
        if retained is not None:
            kept.append(retained)
    field_config["overrides"] = kept


def _replace_with_handoff(
    panel: dict[str, Any],
    *,
    title: str,
    description: str,
    content: str,
) -> None:
    panel_id = panel["id"]
    grid = dict(panel["gridPos"])
    panel.clear()
    panel.update(
        {
            "id": panel_id,
            "type": "text",
            "title": title,
            "description": description,
            "gridPos": grid,
            "transparent": True,
            "options": {
                "mode": "html",
                "content": '<div style="font-size:16px;line-height:1.5">'
                + re.sub(
                    r"\[([^\]]+)\]\(([^)]+)\)",
                    r'<a href="\2">\1</a>',
                    re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", content),
                ).replace("\n\n", "<br>")
                + "</div>",
            },
        }
    )


def _configure_overview_donor(data: dict[str, Any]) -> None:
    """Project domain rows with brief Reason for first-window height (GD-27)."""
    donor = _by_id(data, 9002)
    donor["datasource"] = dict(OPS)
    donor["targets"] = [_infinity_uql(_OV_DONOR, parser="backend", url=EXACT_SRS_URL)]
    donor["targets"][0].pop("uql", None)
    # Keep presentation columns available pre-transform for 9603/9604; donor
    # visual filters to Domain/Status/brief Reason after the frame filter.
    # Full joined reasons overflow narrow Overview domains (GD-27).
    donor["transformations"] = [
        _filter_frame("domains"),
        {"id": "limit", "options": {"limitField": 6}},
        {
            "id": "filterFieldsByName",
            "options": {
                "include": {
                    "names": [
                        "domain",
                        "status_display",
                        "domain_reason_brief",
                    ]
                }
            },
        },
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    "domain": 0,
                    "status_display": 1,
                    "domain_reason_brief": 2,
                },
                "renameByName": {
                    "domain": "Domain",
                    "status_display": "Status",
                    "domain_reason_brief": _COL_REASON,
                },
            },
        },
    ]

    overrides = donor["fieldConfig"]["overrides"]
    overrides[:] = [
        o for o in overrides if o["matcher"].get("options") != _COL_REASON_DETAILS
    ]
    _stamp_reason_full_text_note(donor)


_OVERVIEW_SUMMARY_FIELDS = (
    "execution_state",
    "run_verdict",
    "run_parent_workflow",
    "saved_trust",
    "run_reason_brief",
    "run_status_card",
)


def _alias_overview_summary_organize(options: dict[str, Any]) -> None:
    for key in ("indexByName", "renameByName"):
        values = options[key]
        if "run_execution" in values:
            values["execution_state"] = values.pop("run_execution")
        values.pop("run_reason", None)


def _finalize_overview_summary_organize(options: dict[str, Any]) -> None:
    options["indexByName"] = {
        "execution_state": 0,
        "run_parent_workflow": 1,
        "saved_trust": 2,
        "run_verdict": 3,
        "run_reason_brief": 4,
        "run_status_card": 5,
    }
    rename = options["renameByName"]
    keep = set(_OVERVIEW_SUMMARY_FIELDS)
    for stale in [key for key in rename if key not in keep]:
        rename.pop(stale, None)
    rename.update(
        execution_state=_COL_PROCESSING,
        run_verdict=_COL_OVERALL_VERDICT,
        run_parent_workflow="Parent workflow",
        saved_trust=_COL_TRUST,
        run_reason_brief=_COL_REASON,
    )


def _configure_overview_summary(summary: dict[str, Any]) -> None:
    """Project canonical execution with brief Reason for first-window height."""
    # Use the canonical execution column shared with the context block.
    # GD-27: drop hidden Reason details — brief Reason + Inspect keeps height.
    _ensure_field_projection(summary, _OVERVIEW_SUMMARY_FIELDS)
    for transform in summary["transformations"]:
        if transform["id"] != "organize":
            continue
        options = transform["options"]
        _alias_overview_summary_organize(options)
        _finalize_overview_summary_organize(options)
    overrides = summary["fieldConfig"]["overrides"]
    overrides[:] = [
        o for o in overrides if o["matcher"].get("options") != _COL_REASON_DETAILS
    ]
    parent_field = "Parent workflow"
    overrides[:] = [o for o in overrides if o["matcher"].get("options") != parent_field]
    for override in overrides:
        if override["matcher"].get("options") == _COL_TRUST:
            for prop in override["properties"]:
                if prop["id"] == _CUSTOM_WIDTH:
                    prop["value"] = 65
    overrides.append(
        {
            "matcher": {"id": "byName", "options": parent_field},
            "properties": [
                {"id": "links", "value": []},
                {"id": _CUSTOM_WIDTH, "value": 104},
                {
                    "id": _CELL_OPTIONS,
                    "value": {"type": "markdown", "wrapText": False},
                },
            ],
        }
    )
    summary["description"] = (
        "SELECTED RUN · Processing is the selected pipeline outcome. "
        "Parent workflow is the saved outcome of the containing workflow, with a link "
        "when its execution ID was recorded. Trust is the saved evidence verdict. "
        "The parent workflow can fail after this pipeline completes successfully. "
        "Verdict is the overall assessment. Reason explains the parent failure or "
        "other saved findings. INCOMPLETE means saved checks are missing. "
        "UNKNOWN indicates missing evidence; SELECT RUN needs an exact Run ID. "
        "SOURCE TIMEOUT, SOURCE QUEUE and SOURCE ERROR describe unavailable sources. "
        "Inspect Review Run Domains (panel 9002) for all reasons and query status. "
        "This saved verdict does not authorize replay. "
        "The status card keeps Processing, Parent workflow, Trust and Overall verdict "
        "in a two-column grid and shows the full Reason underneath."
    )
    _stamp_reason_full_text_note(summary)
    from scripts.ops.observability.grafana._selected_run_panels import (
        stamp_overview_status_card,
    )

    stamp_overview_status_card(summary)


def apply_overview(data: dict[str, Any]) -> None:
    _configure_overview_donor(data)

    for pid, frame in (
        (9603, "domains"),
        (9604, "domains"),
        (9300, "identity"),
        (9480, "provider"),
        (9481, "provider"),
        (9482, "exclusions"),
        (9483, "reconciliation"),
    ):
        panel = _by_id(data, pid)
        panel["datasource"] = dict(DASH_DS)
        panel["targets"] = [_dash_target(9002)]
        _prepend_frame_filter(panel, frame)

    _configure_overview_summary(_by_id(data, 9603))

    # Row filter alone is not enough: project back to the prior column set.
    _ensure_field_projection(_by_id(data, 9300), _IDENTITY_FIELDS)
    _ensure_field_projection(_by_id(data, 9483), _RECONCILIATION_FIELDS)
    # Stat 9481 must reduce the display field (Cached Bronze → —), not raw
    # check_result — same contract as Review Provider Evidence (9480).
    check = _by_id(data, 9481)
    _ensure_field_projection(check, ("check_result_display",))
    reduce = check.setdefault("options", {}).setdefault("reduceOptions", {})
    reduce["fields"] = "/^check_result_display$/"
    defaults = check.setdefault("fieldConfig", {}).setdefault("defaults", {})
    mappings = defaults.setdefault("mappings", [])
    if mappings and isinstance(mappings[0].get("options"), dict):
        # Preserve the red failure color for the projected value and legacy frames.
        options = mappings[0]["options"]
        options.setdefault("—", {"text": "—", "color": "gray"})
        from scripts.ops.observability.grafana._source_ui_states import (
            stamp_source_ui_value_map,
        )

        stamp_source_ui_value_map(options)
    recon = _by_id(data, 9483)
    if not any(t.get("id") == "organize" for t in recon.get("transformations") or []):
        recon.setdefault("transformations", []).append(
            {
                "id": "organize",
                "options": {
                    "indexByName": {
                        name: index for index, name in enumerate(_RECONCILIATION_FIELDS)
                    },
                    "renameByName": {
                        "step_id": "Workflow step",
                        "mode": "Mode",
                        "scope": "Row scope",
                        "pins": "Compared snapshots",
                        "limit": "Limit",
                        "result": "Result",
                        "meaning": "Interpretation",
                    },
                },
            }
        )

    _ensure_exclusions_crit_color(_by_id(data, 9482))
    _stamp_overview_empty_reasons(data)

    stages = _by_id(data, 9460)
    # Reuse donor 9002 stages frame (includes funnel removals + pct). A second
    # Infinity hit on selected-run-status is redundant once the donor emits them.
    stages["datasource"] = dict(DASH_DS)
    stages["targets"] = [_dash_target(9002)]
    stages.setdefault("fieldConfig", {}).setdefault("defaults", {})["noValue"] = (
        "UNKNOWN"
    )
    # Align with DQ 9460: keep canon fields (+ Overview pct extras).
    stages["transformations"] = [
        _filter_frame("stages"),
        {"id": "limit", "options": {"limitField": 12}},
        {
            "id": "filterFieldsByName",
            "options": {
                "include": {
                    "names": [
                        "stage_id",
                        "state",
                        "reason",
                        "records_in",
                        "records_out",
                        "quarantined",
                        "excluded",
                        "deduplicated",
                        "filtered_out",
                        "duration_seconds",
                        "source",
                        "excluded_pct",
                        "saved_pct",
                    ]
                }
            },
        },
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    "stage_id": 0,
                    "state": 1,
                    "reason": 2,
                    "records_in": 3,
                    "records_out": 4,
                    "quarantined": 5,
                    "excluded": 6,
                    "deduplicated": 7,
                    "filtered_out": 8,
                    "duration_seconds": 9,
                    "source": 10,
                    "excluded_pct": 11,
                    "saved_pct": 12,
                },
                "renameByName": dict(_REMOVAL_COUNTER_RENAMES),
                "excludeByName": {
                    "reason": True,
                    "source": True,
                    "Source": True,
                    "Evidence": True,
                },
            },
        },
    ]


def _add_dq_ledger_outcomes(data: dict[str, Any]) -> None:
    """Expose the original ledger removal counts from the shared accounting frame."""
    row = _by_id(data, 9450)
    children = row["panels"]
    children[:] = [child for child in children if child["id"] != 9473]
    bottom = max(child["gridPos"]["y"] + child["gridPos"]["h"] for child in children)
    labels = {
        "parameter": "Stage",
        "excluded": "Excluded by contract",
        "quarantined": "Quarantined",
        "filtered": "Filtered out",
        "deduplicated": "Deduplicated",
        "deduplication_source": "Silver dedup evidence",
        "skipped": "Skipped",
    }
    children.append(
        {
            "id": 9473,
            "title": "Inspect Recorded Losses",
            "type": "table",
            "description": (
                "SELECTED RUN · Ledger outcome counts in records. UNKNOWN means missing "
                "evidence. N/A means the outcome does not apply. SELECTOR CONFLICT — "
                "correct selection in Run Explorer. Check the Run ID for RUN NOT FOUND "
                "and saved evidence for MANIFEST MISSING. SOURCE TIMEOUT, SOURCE QUEUE "
                "and SOURCE ERROR indicate a failed read. Silver dedup evidence distinguishes "
                "a measured count from a calculated difference. The saved stage report "
                "has its own removal counts in Inspect Selected Run Stages."
            ),
            "gridPos": {"x": 0, "y": bottom, "w": 24, "h": 6},
            "datasource": dict(DASH_DS),
            "targets": [_dash_target(9403)],
            "transformations": [
                {"id": "filterByRefId", "options": {"include": "A"}},
                _project_fields(tuple(labels)),
                {
                    "id": "organize",
                    "options": {
                        "indexByName": {key: idx for idx, key in enumerate(labels)},
                        "renameByName": labels,
                    },
                },
            ],
            "fieldConfig": {
                "defaults": {"custom": {"inspect": True, "minWidth": 50}},
                "overrides": [],
            },
            "options": {
                "showHeader": True,
                "cellHeight": "sm",
                "footer": {"show": False},
            },
        }
    )


def _configure_dq_identity_action(panel: dict[str, Any]) -> None:
    grid = panel["gridPos"]
    panel.clear()
    panel.update(
        id=9402,
        type="stat",
        title="Inspect Run Identity",
        description=(
            "SELECTED RUN · Choose an exact run in Run Explorer, or open Review "
            "Run Identity on Overview (9300) for the selected Run ID. The action "
            "keeps workflow, pipeline, run type, Run ID and the time range. "
            "Unavailable evidence stays unavailable and is not a successful identity."
        ),
        gridPos=grid,
        datasource=dict(DASH_DS),
        targets=[_dash_target(9406)],
        transformations=[
            _filter_frame("identity_action"),
            _project_fields(("action", "action_path", "action_query")),
        ],
        options={
            "graphMode": "none",
            "colorMode": "none",
            "textMode": "value",
            "text": {"valueSize": 14},
            "reduceOptions": {
                "calcs": ["lastNotNull"],
                "fields": "/^action$/",
                "values": False,
            },
        },
        fieldConfig={
            "defaults": {
                "noValue": "Run identity action unavailable",
                "color": {"mode": "thresholds"},
                "custom": {"inspect": True},
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "action"},
                    "properties": [
                        {
                            "id": "links",
                            "value": [
                                {
                                    "title": "${__value.raw}",
                                    "url": (
                                        "${__data.fields.action_path:raw}"
                                        "?${workflow:queryparam}&${pipeline:queryparam}"
                                        "&${run_type:queryparam}&${run_id:queryparam}"
                                        "&${__data.fields.action_query:raw}&${__url_time_range}"
                                    ),
                                    "targetBlank": False,
                                }
                            ],
                        },
                    ],
                },
            ],
        },
    )


def _dq_status_overrides(panel: dict[str, Any]) -> None:
    """Use separate verdict mappings and flexible, inspectable explanations."""
    from scripts.ops.observability.grafana._evidence_readability import (
        _DQ_REASON_MAPPINGS,
        _REASON_MAPPINGS,
    )

    config = panel.setdefault("fieldConfig", {})
    config["overrides"] = [
        item
        for item in config.get("overrides", [])
        if item.get("matcher", {}).get("options") in {_COL_PROCESSING, _COL_TRUST}
    ]
    states = {
        "OK": {"text": "OK", "color": "green"},
        "WARN": {"text": "WARN", "color": "orange"},
        "ERROR": {"text": "ERROR", "color": "red"},
        "INCOMPLETE": {"text": "INCOMPLETE", "color": "gray"},
        "UNKNOWN": {"text": "UNKNOWN", "color": "gray"},
        "N/A": {"text": "N/A", "color": "gray"},
        _SELECT_RUN: {"text": _SELECT_RUN, "color": "gray"},
    }
    stamp_source_ui_value_map(states)
    for field in ("Data Quality", "Run verdict"):
        _override(panel, field, _CUSTOM_WIDTH, 138)
        _override(panel, field, _CELL_OPTIONS, {"type": "color-text"})
        _override(panel, field, "mappings", [{"type": "value", "options": states}])
        _override(panel, field, "links", [])
    for field, mappings in (
        ("DQ reason", _DQ_REASON_MAPPINGS),
        (
            "Run reason",
            {
                **_REASON_MAPPINGS,
                "Provider: run_preflight_provider_observation": _REASON_MAPPINGS[
                    "run_preflight_provider_observation"
                ],
            },
        ),
    ):
        # A long reason must not push the entire verdict row out of a narrow table.
        _override(panel, field, _CELL_OPTIONS, {"type": "auto", "wrapText": False})
        _override(panel, field, "custom.wrapText", False)
        _override(panel, field, "custom.inspect", True)
        _override(panel, field, "mappings", [{"type": "value", "options": mappings}])
        _override(panel, field, "links", [])


def apply_dq(data: dict[str, Any]) -> None:
    donor = _by_id(data, 9406)
    donor["datasource"] = dict(OPS)
    donor["targets"] = [_infinity_uql(_DQ_DONOR, parser="backend", url=EXACT_SRS_URL)]
    donor["targets"][0].pop("uql", None)
    donor["transformations"] = _status_donor_transforms(_DQ_STATUS_COLUMNS)
    _align_status_donor_overrides(donor)
    _dq_status_overrides(donor)

    stages = _by_id(data, 9460)
    stages["datasource"] = dict(DASH_DS)
    stages["targets"] = [_dash_target(9406)]
    # Panel-level noValue diagnoses a missing donor result; removal counters that
    # legitimately return null (incomplete tracking) keep UNKNOWN via overrides.
    stages.setdefault("fieldConfig", {}).setdefault("defaults", {})["noValue"] = (
        "No result · inspect source panel 9406"
    )
    stages["transformations"] = [
        _filter_frame("stages"),
        {"id": "limit", "options": {"limitField": 12}},
        {
            "id": "filterFieldsByName",
            "options": {
                "include": {
                    "names": [
                        "stage_id",
                        "state",
                        "reason",
                        "records_in",
                        "records_out",
                        "quarantined",
                        "excluded",
                        "deduplicated",
                        "filtered_out",
                        "duration_seconds",
                        "source",
                    ]
                }
            },
        },
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    "stage_id": 0,
                    "state": 1,
                    "reason": 2,
                    "records_in": 3,
                    "records_out": 4,
                    "quarantined": 5,
                    "excluded": 6,
                    "deduplicated": 7,
                    "filtered_out": 8,
                    "duration_seconds": 9,
                    "source": 10,
                },
                "renameByName": dict(_REMOVAL_COUNTER_RENAMES),
            },
        },
    ]
    _stamp_removal_counter_unknown(stages)

    domains = _by_id(data, 9451)
    domains["datasource"] = dict(DASH_DS)
    domains["targets"] = [_dash_target(9406)]
    domains.setdefault("fieldConfig", {}).setdefault("defaults", {})["noValue"] = (
        "No result · inspect source panel 9406"
    )
    _prepend_frame_filter(domains, "domains")

    processed = _by_id(data, 9403)
    processed["links"] = [
        {
            "title": "Open Run Explorer",
            "url": _RUN_EXPLORER_URL,
            "targetBlank": False,
            "includeVars": False,
        },
        {
            "title": "Open stage details",
            "url": DQ_STAGES,
            "targetBlank": False,
            "includeVars": False,
        },
        {
            "title": "Open recorded losses",
            "url": DQ_STAGES.replace("viewPanel=9460", "viewPanel=9473"),
            "targetBlank": False,
            "includeVars": False,
        },
    ]
    _add_dq_ledger_outcomes(data)

    _configure_dq_identity_action(_by_id(data, 9402))
    # Canonical identity handoff now lives on 9402. Drop any leftover 9452 copy
    # so regeneration cannot resurrect the saved-evidence identity panel.
    row = _by_id(data, 9450)
    children = row.get("panels")
    if isinstance(children, list):
        row["panels"] = [
            child
            for child in children
            if not isinstance(child, dict) or child.get("id") != 9452
        ]
    data["panels"] = [
        panel
        for panel in data.get("panels", [])
        if not isinstance(panel, dict) or panel.get("id") != 9452
    ]


def apply_incident(data: dict[str, Any]) -> None:
    donor = _by_id(data, 2101)
    donor["datasource"] = dict(OPS)
    target = _infinity_uql(
        _INC_DONOR, parser="backend", url=RAW_SRS_URL + _REQUIRE_EXACT_RUN
    )
    target.pop("uql", None)
    donor["targets"] = [target]
    donor["transformations"] = _status_donor_transforms()
    _align_status_donor_overrides(donor)

    for pid, frame in ((9463, "duration"), (9451, "domains")):
        panel = _by_id(data, pid)
        panel["datasource"] = dict(DASH_DS)
        panel["targets"] = [_dash_target(2101)]
        _prepend_frame_filter(panel, frame)

    duration = _by_id(data, 9463)
    duration["transformations"] = [
        _filter_frame("duration"),
        _project_fields(("Duration display",)),
    ]
    duration["options"]["reduceOptions"]["fields"] = "/^Duration display$/"

    _replace_with_handoff(
        _by_id(data, 9460),
        title="Inspect Selected Run Stages · Data Quality",
        description=(
            "SELECTED RUN · Canonical stage table is DQ panel 9460 (rev7 §2.4)."
        ),
        content=(
            "**Canonical stages:** [Open Inspect Selected Run Stages on Data Quality]"
            f"({DQ_STAGES})"
        ),
    )
    _replace_with_handoff(
        _by_id(data, 9452),
        title="Inspect Selected Run Identity · Run Overview",
        description=("SELECTED RUN · Canonical identity is Overview 9300 (rev7 §2.4)."),
        content=(f"**Canonical identity:** [Open Review Run Identity]({OV_IDENTITY})"),
    )

    # Keep the collapsed row focused on saved data. The two canonical handoffs
    # stay visible immediately after the collapsed rows, including on first use.
    row = _by_id(data, 9450)
    stages = _by_id(data, 9460)
    identity = _by_id(data, 9452)
    domains = _by_id(data, 9451)
    row["panels"] = [domains]
    row["description"] = (
        "Expand for saved domain trust reasons for the selected Run ID."
    )
    domains["gridPos"].update(y=row["gridPos"]["y"] + 1)
    root = data["panels"]
    handoffs = (stages, identity)
    root[:] = [panel for panel in root if panel["id"] not in {9460, 9452}]
    y = max(panel["gridPos"]["y"] + panel["gridPos"]["h"] for panel in root)
    for x, panel in zip((0, 12), handoffs, strict=True):
        panel["gridPos"].update(x=x, y=y, w=12, h=3)
    root.extend(handoffs)
    _stamp_read_latency_context(data)


def _cp_trust_donor_transforms() -> list[dict[str, Any]]:
    return [
        _filter_frame("trust"),
        {
            "id": "convertFieldType",
            "options": {
                "conversions": [
                    {
                        "targetField": "evidence_observed_at",
                        "destinationType": "time",
                    }
                ]
            },
        },
        {
            "id": "filterFieldsByName",
            "options": {
                "include": {
                    "names": [
                        "processing_status",
                        "trust_status",
                        "reasons_display",
                        "reasons_text",
                        "evidence_observed_at",
                        "reasons_count",
                        "evidence_freshness",
                        "trust_reasons_action",
                        "trust_action_note",
                    ]
                }
            },
        },
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    "processing_status": 0,
                    "trust_status": 1,
                    "reasons_display": 2,
                    "reasons_count": 3,
                    "trust_reasons_action": 4,
                    "trust_action_note": 5,
                    "evidence_observed_at": 6,
                    "evidence_freshness": 7,
                },
                "renameByName": {
                    "processing_status": "Processing result",
                    "trust_status": "Saved trust verdict",
                    "evidence_observed_at": "Assessed at",
                    "reasons_count": "Reason count",
                },
                "excludeByName": {"reasons_display": True},
            },
        },
        {"id": "limit", "options": {"limitField": 1}},
    ]


def _unhide_reasons_count(override: dict[str, Any]) -> None:
    props = [
        p for p in override.get("properties") or [] if p.get("id") != "custom.hideFrom"
    ]
    for prop in props:
        if prop.get("id") == _CUSTOM_HIDDEN:
            prop["value"] = False
            break
    else:
        props.append({"id": _CUSTOM_HIDDEN, "value": False})
    override["properties"] = props


def _fix_reasons_count_visibility(overrides: list[Any]) -> None:
    """Keep Reason count visible; drop conflicting hideFrom."""
    for override in overrides:
        name = (override.get("matcher") or {}).get("options")
        if name == "reasons_count":
            _unhide_reasons_count(override)


def _trust_reasons_link_needs_9418(link: dict[str, Any]) -> bool:
    """True when a Trust-reasons action still points at Manifest Validation."""
    if "trust" not in str(link.get("title", "")).lower():
        return False
    return "viewPanel=9414" in str(link.get("url") or "")


def _retarget_trust_reasons_link(link: object) -> None:
    if not isinstance(link, dict) or not _trust_reasons_link_needs_9418(link):
        return
    link["url"] = str(link.get("url") or "").replace(
        "viewPanel=9414", VIEW_PANEL_TRUST_SELF
    )


def _retarget_trust_links_in_prop(prop: dict[str, Any]) -> None:
    if prop.get("id") != "links":
        return
    for link in prop.get("value") or []:
        _retarget_trust_reasons_link(link)


def _preserve_trust_reasons_links(overrides: list[Any]) -> None:
    """Keep View trust reasons on panel 9418 (not Manifest Validation 9414)."""
    for override in overrides:
        for prop in override.get("properties") or []:
            if isinstance(prop, dict):
                _retarget_trust_links_in_prop(prop)


def _stamp_checkpoint_empty_rows(data: dict[str, Any]) -> None:
    """Give Compare Checkpoint Anchors a row when the frame would be blank."""
    panel = _by_id(data, 9406)
    if panel.get("title") != "Compare Checkpoint Anchors":
        return
    for target in panel.get("targets") or []:
        if isinstance(target, dict) and "root_selector" in target:
            target["root_selector"] = _CHECKPOINT_EMPTY_ROWS
    # Six checkpoint anchors fit the h=9 grid; pagination hid rows 5–6.
    options = panel.setdefault("options", {})
    options["enablePagination"] = False
    options.setdefault("footer", {})["enablePagination"] = False
    description = str(panel.get("description") or "")
    note = (
        " A blank grid is not used: N/A means no Run ID is selected, "
        "NO RECORDS means this run recorded no checkpoint anchors, "
        "NO DATA means the comparison payload is missing or the request timed out."
    )
    if _NO_RECORDS not in description:
        panel["description"] = description + note


def _stamp_read_latency_quantile(data: dict[str, Any]) -> None:
    """Describe the selected histogram quantile independently of its duration."""
    templating = data.get("templating") or {}
    for variable in templating.get("list") or []:
        if not isinstance(variable, dict):
            continue
        if variable.get("name") != "read_latency_quantile":
            continue
        variable["label"] = "Read latency quantile"
        variable["description"] = _READ_LATENCY_DESCRIPTION
        variable["query"] = (
            "p50 quantile : 0.50, p95 quantile : 0.95, p99 quantile : 0.99"
        )
        variable["options"] = [
            {"selected": False, "text": "p50 quantile", "value": "0.50"},
            {"selected": True, "text": "p95 quantile", "value": "0.95"},
            {"selected": False, "text": "p99 quantile", "value": "0.99"},
        ]
        variable["current"] = {
            "selected": True,
            "text": "p95 quantile",
            "value": "0.95",
        }


def _stamp_read_latency_context(data: dict[str, Any]) -> None:
    """Keep duration labels consistent with Grafana auto-scaled seconds."""
    _stamp_read_latency_quantile(data)
    panel = _by_id(data, 111)
    defaults = panel.setdefault("fieldConfig", {}).setdefault("defaults", {})
    defaults["unit"] = "s"
    custom = defaults.setdefault("custom", {})
    if isinstance(custom, dict):
        # Grafana auto-scales unit "s" (e.g. 0.005 → "5 ms"); do not hard-label
        # the axis/legend as seconds or operators misread sub-second samples.
        custom.pop("axisLabel", None)
    prefix = (
        "Values are seconds (Grafana may show sub-second samples as ms). "
        "Read latency quantile p95 = 0.95 selects the histogram quantile; "
        "it is not the latency reading. "
    )
    description = str(panel.get("description") or "")
    for old in (
        "Unit: seconds. Read latency quantile p95 = 0.95 selects the histogram "
        "quantile; it is not the latency reading. ",
        "Values are seconds (Grafana may show sub-second samples as ms). "
        "Read latency quantile p95 = 0.95 selects the histogram quantile; "
        "it is not the latency reading. ",
    ):
        if description.startswith(old):
            description = description[len(old) :]
            break
    panel["description"] = prefix + description
    for target in panel.get("targets") or []:
        legend = target.get("legendFormat")
        if isinstance(legend, str) and legend.endswith(" · seconds"):
            target["legendFormat"] = legend[: -len(" · seconds")]


def _stamp_overview_empty_reasons(data: dict[str, Any]) -> None:
    """Name the explicit empty states on the two Overview panels."""
    exclusions = _by_id(data, 9482)
    exclusion_note = (
        " Empty evidence shows NO DATA (excluded UNKNOWN), "
        "N/A when no Run ID is selected, "
        "or NO RECORDS when the catalog has no runs."
    )
    exclusion_description = str(exclusions.get("description") or "")
    if "NO DATA (excluded UNKNOWN)" not in exclusion_description:
        exclusions["description"] = exclusion_description + exclusion_note
    reconciliation = _by_id(data, 9483)
    reconciliation_note = (
        " An empty comparison is not a blank table: N/A means no Run ID "
        "is selected, NO RECORDS means no runs are in scope, NO DATA means "
        "FK comparison rows were not returned."
    )
    reconciliation_description = str(reconciliation.get("description") or "")
    if "FK comparison rows were not returned" not in reconciliation_description:
        reconciliation["description"] = reconciliation_description + reconciliation_note


def apply_control_plane(data: dict[str, Any]) -> None:
    donor = _by_id(data, 9418)
    donor["datasource"] = dict(OPS)
    target = _infinity_uql(
        _CP_DONOR, parser="backend", url=RAW_SRS_URL + _REQUIRE_EXACT_RUN
    )
    target.pop("uql", None)
    donor["targets"] = [target]
    donor["transformations"] = _cp_trust_donor_transforms()

    overrides = donor.setdefault("fieldConfig", {}).setdefault("overrides", [])
    _fix_reasons_count_visibility(overrides)
    _preserve_trust_reasons_links(overrides)

    for pid, frame in ((9422, "replay_readiness"), (9423, "replay_checks")):
        panel = _by_id(data, pid)
        panel["datasource"] = dict(DASH_DS)
        panel["targets"] = [_dash_target(9418)]
        _prepend_frame_filter(panel, frame)

    action = _by_id(data, 9400)
    # Authored scope rail: the readability contract pins the display title,
    # the html content and the replay handoffs (DASH-COPY-008). The card is
    # static HTML, so it carries no donor query of its own (schema 42: text
    # panels must not add static queries).
    action.update(
        type="text",
        title="",
        transparent=True,
        options={
            "mode": "html",
            "bioetlDisplayTitle": "Inspect Scope & Evidence",
            "content": _CP_SCOPE_HTML,
        },
    )
    action["description"] = (
        "SELECTED RUN · Pipeline and the full Run ID for the selected run. "
        "The verdict above is the saved exact-replay assessment, not current "
        "health, and it does not authorize replay. Review Exact Replay Checks "
        "lists blockers. Review Replay Evidence lists identity anchors; presence "
        "is not verification. SELECT RUN means no Run ID is selected. "
        "SOURCE TIMEOUT, SOURCE QUEUE and SOURCE ERROR are source failures."
    )
    for key in ("datasource", "targets", "transformations", "fieldConfig"):
        action.pop(key, None)
    _canonicalize_replay_checks_links(data)
    _ensure_field_projection(_by_id(data, 9423), _REPLAY_CHECK_FIELDS)
    _stamp_checkpoint_empty_rows(data)


def _canonicalize_replay_checks_links(data: dict[str, Any]) -> None:
    """Keep the same link destination labeled once across the board."""
    checks_url = _by_id(data, 9422)["links"][0]["url"]
    for panel in _walk(data["panels"]):
        links = []
        checks_seen = False
        for link in panel.get("links", []):
            if link.get("url") == checks_url:
                if checks_seen:
                    continue
                link["title"] = "Review Exact Replay Checks"
                checks_seen = True
            links.append(link)
        if "links" in panel:
            panel["links"] = links


def inventory(data: dict[str, Any]) -> tuple[int, int]:
    srs = prr = 0
    for panel in _walk(data.get("panels")):
        for target in panel.get("targets") or []:
            raw = json.dumps(target)
            if "selected-run-status" in raw:
                srs += 1
            if "pipeline-run-report" in raw:
                prr += 1
    return srs, prr


def main() -> None:
    try:
        _assert_donor_jsonata_balanced()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    files = {
        "bioetl-overview-v2.json": apply_overview,
        "bioetl-dq-v2.json": apply_dq,
        "bioetl-incident-v1.json": apply_incident,
        "bioetl-control-plane-v1.json": apply_control_plane,
    }
    from scripts.ops.observability.grafana._selected_run_panels import (
        stamp_selector_columns,
    )

    print("Phase 2.5 SRS/PRR budget apply")
    for name, apply in files.items():
        path = DASH / name
        data = json.loads(path.read_text(encoding="utf-8"))
        before = inventory(data)
        apply(data)
        stamp_selector_columns(data)
        _stamp_no_runs_value_maps(data)
        after = inventory(data)
        write_dashboard_source(
            path,
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            root=ROOT,
        )
        print(f"  {name}: SRS {before[0]}→{after[0]}  PRR {before[1]}→{after[1]}")

    # Run Explorer: empty-catalog selector label + maps only (no SRS/PRR rewrite).
    re_path = DASH / "bioetl-run-explorer-v1.json"
    re_data = json.loads(re_path.read_text(encoding="utf-8"))
    stamp_selector_columns(re_data)
    _stamp_no_runs_value_maps(re_data)
    write_dashboard_source(
        re_path,
        json.dumps(re_data, indent=2, ensure_ascii=False) + "\n",
        root=ROOT,
    )
    print(f"  bioetl-run-explorer-v1.json: SRS/PRR {inventory(re_data)}")


if __name__ == "__main__":
    main()
