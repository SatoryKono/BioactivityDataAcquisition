# BioETL Run Explorer - Panels Documentation

**Dashboard file:** `grafana/dashboards/bioetl-run-explorer-v1.json`
**UID:** `bioetl-run-explorer-v1`

## Scope and layout

Panel `1000` provides navigation above `3010` (**Inspect Recent Runs**). The
scope banner below the catalog (panel `1`, **Understand Run Scope**) separates
**Reset filters**, the latest 20 launches independent of the time range, and
the Run ID / Details handoff to saved evidence and quality. **Reset filters**
is an in-panel HTML link — not a Grafana variables chrome control
(R1-19 / #14109). It clears Workflow, Pipeline, Run Type, Run ID and lookup
Run ID, and keeps the time range. Panel help keeps Running as a recorded
start without a terminal event, and REPORT MISSING as the absence of a final
report. A selected row is saved evidence, not a verified verdict. Selectors
read Workflow, Pipeline, Run Type and Run ID options from the Ops HTTP
catalog. The defaults are All for Workflow, Pipeline and Run Type, and `-`
for Run ID. Header placement of this guide is owned by the shared header
geometry task; this page documents the shipped panel content.

The catalog shows the newest twenty launches independently of the dashboard
period. Filters and exact Run ID lookup apply before the twenty-row limit.
Parentless runs (manifests without a declared parent workflow) remain in scope
when the operator selects their pipeline-fallback workflow option offered by
the Workflow selector (`<pipeline>` or `workflow_<pipeline>`), while keeping
`Workflow` displayed as `—` without fabricating a parent workflow.
On a desktop viewport the Adaptive comparison fits the catalog when the docked
menu leaves at least 800 CSS pixels for the panel. Each row offers **Open Overview**
and **Details**. Scroll the page to reach the last launch. The narrow card puts
**Open Overview** first and offers **Previous** and **Next** for all twenty runs.

The Pipeline column and the compact card keep the canonical provider prefix.
For example, `chembl_publication` and `pubmed_publication` identify distinct
pipelines. Wrapping is visual. Overview and passport actions keep the original
pipeline identifier and Overview receives the full UUID of the selected row.

## Columns and links

| Column | Value | Destination |
| --- | --- | --- |
| Workflow | Workflow name; — when absent | Workflow passport |
| Pipeline | Full pipeline name including the provider prefix | Pipeline passport |
| Provider | Recorded provider; N/A when absent | Overview Provider Evidence (`9480`) / Incident |
| Run ID | Short UUID; Select this run writes `$run_id`; full UUID in report link title | Same dashboard Selected Run, then persisted Report |
| Started | YYYY-MM-DD HH:mm with browser UTC offset. Adaptive Details includes the source time in ISO UTC. | Descending sort |
| Duration | Compact elapsed duration, e.g. 2m 32s; N/A when unavailable | None |
| Overview | Execution status from a verified report, or an independent ledger event. A foreign identity or unsupported schema is shown explicitly and is not `success`. | Run Overview |
| Saved Evidence | Verified saved-evidence status | Selected-run Pipeline Diagnostics |
| Data Quality | Saved exact-run quality verdict | Data Quality |
| Replay Readiness | Exact replay assessment | Replay Readiness |

Dashboard UIDs and existing URL slugs remain stable. Display names are
Replay Readiness, Run Overview and Data Quality. Row links use the full Run ID,
pipeline, workflow and run type from that row. Provider Evidence on Run Overview
(`viewPanel=9480`) receives the recorded provider when the row link carries it;
there is no active Provider Health board. Passport links target generated documentation.
The Pipeline passport template fixes the canonical repository URL prefix. The
hidden `pipeline_passport_path` is extracted from the bounded Ops API passport
URL, whose pipeline filename is encoded by the server. Recombining the prefix
and path preserves the existing destination without a raw arbitrary URL link.
Missing reports have no report URL; they must not open another run's report.

## Evidence semantics

The recent-list API verifies assessments only for the bounded result page.
Processing success never implies quality, evidence or replay OK. Nonterminal
ledger entries remain unfinished; their age is not evidence of current liveness.
Overview accepts `success` from a report only after `schema_version`,
`pipeline_name` and `run_id` match the catalog path. A mismatched or unsupported
report shows `REPORT IDENTITY MISMATCH` or `UNSUPPORTED REPORT SCHEMA`. A status
confirmed by the run ledger keeps that ledger source in `status_source`.
Native Inspect and Adaptive Details keep the hidden `identity_check` and
`status_source` fields so the catalog row can be checked without treating an
unverified report as `success`.
Directory/metadata read errors (such as `PermissionError` on `mtime`) are
distinguished from vanished files (`FileNotFoundError`) and genuinely empty
directories (`VALID EMPTY`): total read failures surface `read_error` /
`INDEX_READ_ERROR`, partial failures surface `partial_read_error` with readable
rows preserved, and no filesystem paths are leaked in operator messages.
When `source_identity_status` is `unhealthy` (even if `layout_status` is
`healthy`), Panel `3010` surfaces the unverified-source warning on both found
and empty search results (`UNVERIFIED SOURCE · ...` / `IDENTITY_UNHEALTHY`)
while keeping artifact viewing available, and clears the warning as soon as
`source_identity_status` recovers to `healthy`.

- OK: the relevant checks passed.
- WARN: recorded noncritical findings.
- ERROR: a failed assessment or corrupt/mismatched evidence.
- INCOMPLETE: required evidence, checks or verification is missing.
- N/A: explicitly unsupported assessment or legacy report without that evaluation.
- IN PROGRESS: reserved for a confirmed assessment queue/running signal. The
  current API does not infer this state from a missing report or running pipeline.
- QUERY ERROR: source/read failure, distinct from a run's assessment failure.

Saved Evidence checks artifact presence and integrity. Legacy reports without a
snapshot show N/A; missing modern evidence shows INCOMPLETE. Replay maps READY to
OK, BLOCKED to ERROR, INSUFFICIENT to INCOMPLETE and UNSUPPORTED to N/A.
Missing quality evidence on a modern report is INCOMPLETE; it never becomes OK.

Status text colors are named Grafana theme tokens (`DASH-COLOR-002`):
OK `semi-dark-green`; success `green`; WARN `text` (orange foreground
is below normal-size contrast in Light); partial/shutdown `yellow`;
ERROR/failed/query error `red`; unfinished `orange`; INCOMPLETE `text`;
in progress/running `blue`; N/A `gray`; UNKNOWN `text`; dry_run `purple`.
Tokens are resolved against the active theme, so the same status keeps its hue
in Dark and Light.
Cells keep the normal row background. Only OK, N/A and ERROR remain uppercase
in the table; API assessment values retain their original spelling.
Replay Readiness has a 125px column. The installed native table has no per-column
font-size option, so Started and Replay Readiness retain the native font size.
Ordinary links use the named Grafana theme token `blue` and ordinary values use `text`, keeping contrast consistent across Dark and Light themes.

## Generation and verification

The navigation generator applies this presentation contract after older layout
migrations. Check both dashboard profiles with
`python -m pytest tests/integration/test_run_explorer_columns.py`.

Run the recent-run API tests, presentation tests, dashboard operator-readability,
first-window no-scroll and selection-action tests. Verify twenty populated rows,
status links and passport/report targets in the browser. A source-bound API with
matching row fields is required; an old runtime image is not acceptance.

<!-- BEGIN SHIPPED PANEL INVENTORY -->
## Current shipped panel inventory

Generated from the dashboard JSON. Earlier sections explain panel semantics; this table identifies the panels shipped in the current dashboard.

| ID | Title | Type |
| --- | --- | --- |
| 1 | Understand Run Scope | text |
| 3010 | Inspect Recent Runs (last 20) · independent of time range | table |
<!-- END SHIPPED PANEL INVENTORY -->
