# BioETL Run Overview — Panels Documentation

**Dashboard file:** `grafana/dashboards/bioetl-overview-v2.json`

Run Overview separates two scopes. Saved evidence assesses one persisted Run ID;
an unresolved selection resolves the latest run in scope; absent evidence is UNKNOWN or INCOMPLETE, and
failed requests remain QUERY ERROR. Global alerts assess the fleet independently
of that selection: native panels use the selected period end, while the adaptive
profile evaluates its explicitly marked CURRENT panels independently. They never prove this run succeeded or change
its saved verdict. Incident Workspace owns incident triage and fleet diagnostics.

## Fleet alerts — LA-06 (#12940)

The native card shows **Review Fleet Alerts · Period End**, evaluated at period
end. The Adaptive card shows **Review Fleet Alerts · Global Now** with an independent
UTC clock. Both count fleet alerts independently of the selected Run ID.

The first window contains the selected-run summary, actions, context, identity
and domains. Fleet alerts and processing-start age sit together below the
selected-run evidence. The geometry is the same in Native and Adaptive.

Panel `2005` is the always-expanded alert table below those cards, copied by
`render_nav_bus` from Incident Workspace's global alert donor. It reads the
existing `bioetl_incident_global_alerts` recording rule, which evaluates the
same expression as the donor. Its query does not
use Run ID, Pipeline, Provider, Workflow or Run Type selections. The table
retains the donor's descending priority order and every matching alert, with
pagination enabled at the top level and in the legacy footer. There is no
topk or row-limit transformation. The
`Open Incident Workspace (all global alerts)` action resets the destination to
all workflows/pipelines/run types and Run ID `-`, retaining the time range.

Use pagination in panel `2005` to inspect the complete list, or follow its
Incident Workspace action for incident details. Overview has no separate
collapsed full-list row; no expansion is required and there is no second query
for the same alert list. In the adaptive compact view, Next/Previous and Details
retain access to all returned rows and their complete evidence.

Local validation covers JSON, query independence, donor parity, complete-list
access, non-overlapping geometry and regeneration. Live v2 rendering with
BioETLPipelineInfrastructureValidationFailed and BioETLDataFreshnessLagCritical
was recorded as NOT_VERIFIABLE under owner decision 175 for the original LA-06
delivery. Isolated 100000 was then an operating legacy generation without an
Overview JSON/generator in this checkout; neither generation had been
live-validated by that delivery. The owner subsequently confirmed retirement of
Isolated. Current v2 verification must inspect the complete page without a
selected Run ID, exercise pagination beyond the first visible rows, and verify
the Incident handoff, in addition to individual panel renders. This protocol
does not change the historical acceptance result.

## Track Processing Start Age

Panel `9606` shows the age in hours of the oldest observed successful processing
start for the selected Pipeline. Changing Run ID keeps the same scope. WARN
starts above 24 hours and CRIT above 72 hours. The corresponding alerts also
require 15 minutes pending. A missing or future anchor yields UNKNOWN when no
valid start is observed. Both Telemetry Coverage links open Incident panel 9491
with the selected scope and period. Its five required metric-family checks do
not establish completeness of the expected entity list, which is unavailable.

The Native panel evaluates at the selected period end and displays the
dashboard's UTC offset. Adaptive evaluates at CURRENT for the selected pipeline and displays UTC.
In Review Run Context, Read at is the query clock and Saved at is the persisted
assessment clock. Both display their effective UTC offset.

## Review Run Identity

Table `9300` consumes the identity frame from Overview donor `9002` through the
`-- Dashboard --` datasource. Donor `9002` loads BioETL Ops HTTP
`/ops/observability/selected-run-status`; this is not a Prometheus panel. Five
fixed parameters retain the full Run ID, Pipeline, Run Type, Started at with
saved UTC offset, and Total Run Duration. Cell inspection preserves full values.
There is no pagination or omitted source row: the JSONata projection contains
exactly those five parameters.

## Inspect Run Details

Panel `9604` opens the selected run's domains (`9002`) and full identity
(`9300`) with the current scope and time range. If the panel has no result,
the fallback points at Review Run Domains (`9002`). The saved assessment does
not authorize replay. Panel `9603` displays the saved verdict.

## Review Selected Run Status

Table `9603` shares the source response of `9002` through the Dashboard datasource.
The visible status card shows Processing, Parent workflow, Trust and Overall
verdict in a two-column grid, with the full Reason on the following row. A
dominant Overall verdict with three supporting fields was measured and rejected:
at 200% width it left Parent workflow narrower than the 2×2 card, and the
five-column row left Reason too narrow to read. The five source fields stay on
the shared donor row for Inspect. Choose a Run ID appears before a selection.
A failed parent workflow appears in Reason even when processing succeeded. The
parent outcome links to its saved execution report when the workflow Run ID is
recorded. Review Run Domains provides the full set of checks and reasons.

## Review Run Domains

Table `9002` displays six fixed saved domains. Reasons wrap and full values remain
inspectable. Open Control Plane, Open Data Quality, and Open Provider Evidence
retain workflow, pipeline, run type, Run ID, and time range.

## Review Provider Evidence

Table `9480` uses saved provider evidence for the selected run. Cached Bronze
without a remote probe is No API check; it is not a claim of live provider health.

## Review Provider Check

Stat `9481` reduces `check_result_display` from the shared selected-run donor
(same field as Review Provider Evidence). Cached Bronze without a remote probe
shows —. Missing performed checks are UNKNOWN. No API check is distinct from a
successful remote probe.

## Review Selected Run Stages

Table `9460` reuses Review Run Domains (`9002`) through the Dashboard datasource
and filters the shared `stages` frame. The donor JSONata joins HTTP stage
diagnostics with saved pipeline-run accounting (funnel removals and percentages)
so Overview does not issue a second Infinity `selected-run-status` request.
Quarantined, excluded, deduplicated, and filtered outcomes remain distinct;
percentages require a valid stage denominator.
An unexplained stage balance remains FAILING even when execution succeeded.
The displayed Trust exposes this conflict without rewriting the saved verdict.
ChEMBL synthetic protein-class root nodes are counted as Silver filtering with
reason `FILTERED_OUT_SILVER:protein_class_id` in new reports.

## Review Contract Exclusions

Native canvas `9482` shows selected-run exclusion status and rate. Limits come
from the pipeline configuration used at generation, not historical overrides.
Incomplete counters are UNKNOWN. Quarantine/filter/dedup are separate outcomes.
An OK exclusion rate does not certify stage accounting integrity.

## Review FK Comparison Scope

Table `9483` reads FK comparison evidence from the exact linked parent workflow.
Explicit standalone identity is N/A; a persisted plan containing only pipeline
steps or upstream summaries is also N/A. Missing identity, missing plans,
expected-but-unrecorded comparisons, and unknown transform kinds remain UNKNOWN.
Snapshot pins, limits, row scopes and results describe the FK comparison, not the
pipeline extraction limit. Historical reports remain unchanged.

<!-- BEGIN SHIPPED PANEL INVENTORY -->
## Current shipped panel inventory

Generated from the dashboard JSON. Earlier sections explain panel semantics; this table identifies the panels shipped in the current dashboard.

| ID | Title | Type |
| --- | --- | --- |
| 9603 | Review Selected Run Status | table |
| 9604 | Inspect Run Details | stat |
| 99 | Review Run Context | table |
| 9002 | Review Run Domains | table |
| 9300 | Review Run Identity | table |
| 9510 | Monitor Fleet & Global Alerts | row |
| 9605 | Review Fleet Alerts Â· Period End Â· ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 9606 | Track Processing Start Age Â· Period End Â· ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 2005 | Monitor Global Alert Snapshot Â· Period End Â· ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 9520 | Review Provider Evidence & Checks | row |
| 9480 | Review Provider Evidence | table |
| 9481 | Review Provider Check | table |
| 9530 | Review Stages, Contract Exclusions & FK Scope | row |
| 9460 | Review Selected Run Stages | table |
| 9482 | Review Contract Exclusions | table |
| 9483 | Review FK Comparison Scope | table |
<!-- END SHIPPED PANEL INVENTORY -->

## Review Run Context — LA-12 (#12946)

Panel `99` shows SELECT RUN until an exact Run ID is chosen. EXPLICIT shows the
requested Run ID, execution state, saved verdict and Context checked at
(Grafana query evaluation time). The request stays bound to that ID when its
evidence is unavailable.
The context reuses the same donor frame as saved evidence, so it adds no HTTP
request and cannot describe a different snapshot. The clock is not run start,
a browser click, server cache load or catalog freshness. The block stays in
the first window; the identity table remains bounded to its existing five rows.
