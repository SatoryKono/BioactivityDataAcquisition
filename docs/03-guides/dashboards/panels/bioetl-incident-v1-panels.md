# BioETL Incident Workspace - Panels Documentation

**Dashboard file:** `grafana/dashboards/bioetl-incident-v1.json`
**UID:** `bioetl-incident-v1`
> **INC-06 fix 2026-12-18:** Priority codes 0=OK, 1=UNKNOWN, 2=WARN, 3=CRIT; timezone browser; data source `bioetl_workflow_scope_priority_by_input`; universe `bioetl_workflow_universe` / `bioetl_workflow_scope_universe`.

## Overview

Incident Workspace (DRM residual). Read-only triage: Active Suspects by domain,
current alerts snapshot, and range alert-state history. Reuses existing recording
rules only. Not a persistent working record. Not Grafana Drilldown Investigations.

## Diagnostic sequence

Start Incident Triage links directly to Telemetry Coverage (9491) and Stage
metrics (22011). The first three row headers below it open Observability
Signals, all global suspects, and all global alerts. Alert history, domain
suspects, and selected-run evidence follow. Stage and identity handoffs sit
with the saved-run domain table.

The fleet shelf groups run outcomes, stage progress, manifest and lineage,
replay and checkpoints, provider and quality alerts, storage and process
signals, and audit storage. Runtime blocker detail (242) has its own collapsed
row. Open an individual topic to load its panels while the other topics stay
collapsed.

## Monitoring reliability

The alert snapshot and fleet totals count raw BioETL alert instances, including
run type and entity. Adaptive marks an empty snapshot VALID_EMPTY only when
all seven alert rule groups have fresh evaluation and failure-counter evidence
from one Prometheus target. Partial coverage retains visible alert rows and
displays INCOMPLETE. The same coverage rule provides the history coverage row.

The full suspect list retains every eligible ranked row. The first-window list
contains the first three rows after sorting. Panels 4, 5, 6 and 130 retain
observed positive counts and show the completeness of their input series.
When completeness is incomplete, Observed count on panels 4, 5, 6 and 230
shows INCOMPLETE instead of a blank vector. Panel 21 shows DISABLED when the
only memory-pressure series are `monitor_mode=disabled`. Panel 22012 lists
clocks for observed stages, including stages below the Signal Measurements
threshold, and adds a Threshold crossings row when no stage crosses that
threshold. Panel 9996 stays UNKNOWN when Workflow failed-run samples are
absent; a proven standalone Pipeline run with no Workflow counter samples is
an empty Workflow observation, not a measured zero. Panel 220 selects the
newest terminal completion in scope before displaying its error ratio. Equal
completion times across pairs are displayed separately.

## Key Panels

### 2. Understand Incident Scope
- **Type:** Text
- **Purpose:** The banner labels **SELECTED SCOPE** for Monitor Scope Status
  (9401): selected workflow, pipeline and run type. Run ID does not filter that
  Prometheus card. **GLOBAL Ranked Suspects** (2010) stay fleet-wide; changing
  Pipeline or Run ID does not narrow them. The derived Provider selector does
  not filter Scope Status or Ranked Suspects. Inspect Provider Alerts keeps its
  existing provider filter. Unverified suspects are not verified causes.
  **VALID EMPTY** is an empty suspect list, not proof of a healthy fleet.
  Inspect Selected Run opens saved evidence for one run.
  Start Pipeline Triage (9991) keeps four scoped dashboard actions and the
  shared Observability Checklist, Checkpoint Debugging, Run Manifest Inspection
  and Traceability Signal Ownership guides. Use **Open Pipeline Triage Runbooks**
  from a diagnostic panel to reach this menu with the selected workflow,
  pipeline, run type, Run ID and time range.
- **Clocks:** Adaptive shows CURRENT and keeps the publication clock on the
  Scope Status handoff. Native samples the period end and prints the exact
  timestamp in the panel title.

### 3. Monitor Scope Status
- **Type:** Stat
- **Purpose:** Worst domain in the selected workflow/pipeline/run-type scope.
  Run ID does not filter this card. This verdict is not the GLOBAL suspect list.
- **Data sources:** `bioetl_workflow_scope_priority_by_input`
- **Mappings:** `0=OK`, `1=UNKNOWN`, `2=WARN`, `3=CRIT`; null=`UNKNOWN`
  (labelled; never bare numeric). Missing or stale telemetry stays UNKNOWN.
  Long workflow and input labels wrap. The card keeps the Observability
  Checklist action.

### 3.1 Suspect / alert table color policy
- Default cell display is plain text (`auto`).
- Severity styling applies only through the explicit severity field override.
- Time / alertname / pipeline / provider / reason identity fields MUST NOT inherit table-wide severity paint.

### 4. Start Incident Triage
- **Type:** Text
- **Purpose:** Explain CURRENT global ranking, equal-severity ties and unverified
  cause, impact and event age; hops via Navigation bus.
- **Data sources:** Static operator copy.

### 5. Inspect Ranked Suspects
- **Type:** Table (primary first-screen localization)
- **Purpose:** Cross-domain ranked suspects (Runtime / Provider / DQ) with
  shipped severity priority, domain/signal basis, next action, and scoped handoff links.
- **Data sources:** One instant union of `bioetl_incident_ranked_runtime`,
  `bioetl_incident_ranked_provider` and `bioetl_incident_ranked_dq`.
- **Ranking:** shipped `severity` labels (`failing`/`crit`=2, `degraded`/`warn`=1).
  Priority 0 is `telemetry_gap` / UNKNOWN. Boolean `> 0` activation is not the rank.
- **Visible columns:** Rank, Scope / object, Signal, Verification and Action.
  The first three rows are comparable in the summary. Use
  Open all suspects (no row truncation) to open Inspect Global Suspects (Full)
  for the complete list and diagnostic priority. The scope is
  global. Verification reports the evidential state of the cause.
- **Action:** Choose run opens Run Explorer for the signal's Pipeline. It keeps
  the time range and clears the selected Run ID. Browser Back returns to the
  previous Incident selection. Inspect signals opens global measurements when
  the row has no Pipeline.
- **Narrow Adaptive view:** Action appears in the row summary. Use Next and
  Previous to move through the first three records.
- **Details:** Offers a separate **Inspect value** control for the original action
  value. Inspecting it leaves the Incident Workspace open; Action performs the
  diagnostic handoff. Details uses available width without a fixed reservation.
- **Empty:** `VALID_EMPTY — no active suspects across domains`

### 5b. Domain Suspect Details · GLOBAL / CURRENT (collapsed row)
- **Runtime / Provider / DQ tables** remain as forensic detail under a collapsed row (not peer first-screen verdicts).
- Domain detail and ranked suspects share GLOBAL CURRENT scope. An empty domain
  means no active domain rows; it does not contradict another domain's suspect.
- Each domain table keeps a data link to its workspace.
- `Inspect DQ Suspects` hides the instant-query Time field and reserves width for
  the complete `Reason`; visible fields are `Pipeline`, `Reason`, and `Signal`.

| ID | Panel title |
| --- | --- |
| 2099 | Domain Suspect Details · GLOBAL / CURRENT |
| 2002 | Inspect Runtime Suspects |
| 2003 | Inspect Provider Suspects |
| 2004 | Inspect DQ Suspects |

### 7. Inspect Global Alerts, Suspects & Domain Evidence
- **Type:** Row (**collapsed by default**, `id=2020`)
- **Purpose:** Progressive disclosure for full global suspects, full global
  alerts, range alert history and impact/confidence guidance after
  ranked-suspect triage. Current alerts (`id=2005`) stay on the first screen.
- **Data sources:** Nested Prometheus and static evidence panels below.

### 8. Monitor Global Alerts
- **Type:** Table (first-screen, `id=2005`, below ranked suspects)
- **Purpose:** Compare active alerts by severity, state, alert name, pipeline/provider
  and Since. Paging and Browse Global Alerts expose the full list.
- **Since:** Earliest activation in the matching alert-state group, from
  `ALERTS_FOR_STATE`. The dashboard defaults to UTC. Unknown means that no
  corresponding activation time was returned.
- **History:** Select the alert name to open panel 2006 for its raw alert scope
  and the current period. In the narrow Adaptive view, Alert appears first.
  The link keeps the original alert scope when the table displays an inferred
  provider label.

### 9. Track Alert State History
- **Type:** State timeline
- **Data sources:** Prometheus `ALERTS` and rule evaluation and scrape telemetry
  (range, minimum step 30 s). Current alerts and the selected historical period
  retain their respective query clocks.
- **Coverage:** No active alerts is reported only when the self-scrape is fresh
  and all provisioned alert groups have evaluated successfully. Telemetry missing
  covers an unavailable or stale source within the selected interval.
- **Presentation:** The heading uses the rule and object recorded in the
  filtered alert scope. The coverage row is separate from FIRING and PENDING.
  No alert sample in an event row identifies a pause in that state. Read the
  coverage row to distinguish No active alerts from Telemetry missing.
  The panel status icon shows query failures. Show history for all alerts
  clears the row selection and keeps the period.

### 10. Assess Impact & Confidence
- **Type:** Text
- **Purpose:** Structured impact/confidence template; no scored ranking claims;
  no owner/ack write-path.
- **Data sources:** Static operator copy.

## Additional shipped panels
### 11. Inspect Selected Run Summary

Shipped in `bioetl-incident-v1.json`.
### 12. Review Selected Run Verdict

Shipped in `bioetl-incident-v1.json`.

### 100. Inspect Global Suspects (Full) handoff

Complete evidence is available in the collapsed detail group. The table reuses the source panel response before transformations, keeps all rows, and shows the total through native pagination. It issues no duplicate backend query. The first-screen handoff is Open all suspects (no row truncation).

### 101. Inspect Global Suspects (Full)

Complete evidence is available in the collapsed detail group. The table reuses the source panel response before transformations, keeps all rows, and shows the total through native pagination. It issues no duplicate backend query.

### 102. Browse Global Alerts

Complete evidence is available in the collapsed detail group. The table reuses the source panel response before transformations, keeps all rows, and shows the total through native pagination. It issues no duplicate backend query.

### 103. Monitor Global Alerts (Full)

Complete evidence is available in the collapsed detail group. The table reuses the source panel response before transformations, keeps all rows, and shows the total through native pagination. It issues no duplicate backend query.

## Saved evidence and discovery panels

| ID | Title | Purpose |
| --- | --- | --- |
| 9450 | Inspect Saved Run Evidence · Data Quality | Saved exact-run evidence; expand for identity, version, reasons and actions. |
| 9460 | Inspect Selected Run Stages · Data Quality | Text handoff to Data Quality `Inspect Selected Run Stages` (9460); Incident no longer hosts a local stages table copy. |
| 9451 | Inspect Selected Run Domains · Data Quality | Saved exact-run evidence; expand for identity, version, reasons and actions. |
| 9452 | Inspect Selected Run Identity · Run Overview | Text handoff to Overview `Review Run Identity` (9300); Incident no longer hosts a local identity table copy. |

The first-window ranked-suspect and current-alert tables show up to three rows;
the panel links open the unrestricted full lists. Alert history paginates
at eight series per page while preserving complete alert and scope labels.

### 99. Inspect Global Signal Measurements

GLOBAL / TIME RANGE. Runtime lag and non-validation backlog operands with thresholds, window and evaluation time. Missing observed/published timestamps leave freshness unverified.

Panel 236 counts each Pipeline × Run Type pair once when it has runs and no
increase in processed records in the 30 minutes ending at the selected period
end. A measured zero requires complete telemetry. Incomplete telemetry stays
UNKNOWN. Panel 256 counts errors over the selected period, grouped by Stage
and error code across all run types for the selected Pipeline.

Global runtime and data-quality suspect rows offer **Choose a run for this
pipeline**. The catalog starts with the pipeline from that row and no selected
Run ID. Provider-only rows open provider diagnostics with no selected pipeline
or Run ID. Use **Return to selected run** on Review Selected Run Verdict to
carry the saved-run selectors and period back to Run Overview. The domains and
duration panels still read the raw response from panel 2101, including while
its row is collapsed.

<!-- BEGIN SHIPPED PANEL INVENTORY -->
## Current shipped panel inventory

Generated from the dashboard JSON. Earlier sections explain panel semantics; this table identifies the panels shipped in the current dashboard.

| ID | Title | Type |
| --- | --- | --- |
| 9401 | Monitor Scope Status · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 9400 | Understand Incident Scope | text |
| 2010 | Inspect Ranked Suspects · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 2005 | Monitor Global Alerts · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 8809 | Observability Signals | row |
| 8810 | Review Observability States | text |
| 894 | Review Coverage Limits | text |
| 9102 | Monitor Coverage · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 907 | Monitor Telemetry · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 9491 | Inspect Telemetry Coverage · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 2020 | Inspect Global Alerts, Suspects & Domain Evidence | row |
| 22010 | Inspect Global Suspects (Full) · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 22005 | Monitor Global Alerts (Full) · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 2006 | Track ${alert_history_caption} | state-timeline |
| 2007 | Assess Impact & Confidence | text |
| 2002 | Inspect Runtime Suspects | table |
| 2003 | Inspect Provider Suspects | table |
| 2004 | Inspect DQ Suspects | table |
| 22011 | Inspect Global Signal Measurements · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 22012 | Inspect Stage Snapshot Clocks · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 2100 | Inspect Selected Run & Workflow Evidence | row |
| 2101 | Review Selected Run Verdict | table |
| 9451 | Inspect Selected Run Domains · Data Quality | table |
| 9701 | Review Snapshot Workflow Evidence · ${workflow_evidence_freshness} · threshold 24h · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 9452 | Inspect Selected Run Identity · Run Overview | text |
| 9460 | Inspect Selected Run Stages · Data Quality | text |
| 8808 | Inspect Fleet Outcomes & Provider Alerts | row |
| 18940 | Monitor Pipeline Status · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 9101 | Review Runtime Blockers · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 4 | Inspect DQ Alert Conditions | stat |
| 5 | Inspect Control Plane Alerts | stat |
| 9463 | Review Total Run Duration | stat |
| 6 | Inspect Provider Alerts | stat |
| 259 | Inspect Global Provider Alert Conditions | stat |
| 908 | Review Observed Terminal Counters | table |
| 207 | Track Phase Duration | timeseries |
| 205 | Monitor Failed Runs | stat |
| 239 | Track Pipeline Duration | timeseries |
| 230 | Monitor Pipeline Alerts | stat |
| 9996 | Track Failed Workflow Runs | stat |
| 236 | Monitor Groups Without Records | stat |
| 9997 | Track Failed Workflow Steps | stat |
| 241 | Compare Records by Stage & Run Type | table |
| 2542 | Review Cross-Domain Handoffs | text |
| 240 | Track Records by Stage / Interval | timeseries |
| 9991 | Start Pipeline Triage | text |
| 8813 | Inspect Fleet Stages, Errors & Blockers | row |
| 242 | Inspect Active Runtime Blocker Detail | table |
| 2460 | Review Stage Progress · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 238 | Track Stage Backlog Trend | timeseries |
| 2541 | Review Runtime Escalation | text |
| 237 | Monitor Worst Stage Lag | stat |
| 16 | Monitor Active Blocker Count · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 21 | Monitor Memory Pressure | stat |
| 256 | Review Errors by Stage & Code | table |
| 9105 | Track Stage Lag | timeseries |
| 243 | Inspect Stage Expectedness | table |
| 220 | Monitor Runtime Error Rate | stat |
| 8811 | Inspect Fleet Replay, Manifests & Lineage | row |
| 122 | Track Missing Lineage | stat |
| 137 | Track Lineage Failures | stat |
| 891 | Monitor Replay · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 892 | Track Checkpoint · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 1 | Track Manifest Failures | stat |
| 3 | Track Incompatibilities | stat |
| 893 | Monitor Ledger · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | stat |
| 104 | Track Unreconstructable | stat |
| 2 | Track Ledger Failures | stat |
| 138 | Review Missing Lineage by Layer | table |
| 130 | Track Replay Blockers | stat |
| 133 | Monitor Ledger (30m) | stat |
| 121 | Track Peak Replay Lag | stat |
| 120 | Track Replay Drift | stat |
| 134 | Track Replay Drift by Type | timeseries |
| 132 | Monitor Manifest (30m) | stat |
| 131 | Track Observed Manifest Write Increments | timeseries |
| 8805 | Compare Checkpoint Outcomes | timeseries |
| 112 | Compare Lineage Persistence Outcomes | timeseries |
| 135 | Track Replay Lag | timeseries |
| 8807 | Compare Ledger Appends by Type & Status | timeseries |
| 105 | Track Checkpoint Save Latency | timeseries |
| 106 | Track Global Checkpoint Admin Latency | timeseries |
| 8815 | Inspect Fleet Storage, Process & Audit | row |
| 7 | Inspect Entities Stale Over 24h | stat |
| 8804 | Track Global Read Failures | stat |
| 107 | Compare Global Audit Write Outcomes | timeseries |
| 136 | Monitor Global Read Failures (30m) | stat |
| 2461 | Inspect Snapshot Missing Stage Signals · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} | table |
| 108 | Compare Global Audit Query Outcomes | timeseries |
| 109 | Track Global Audit Write Latency | timeseries |
| 2543 | Review Global Process Signals | text |
| 110 | Track Global Audit Query Latency | timeseries |
| 8806 | Compare Global Reads by Store | timeseries |
| 209 | Track Global Shutdown Starts | timeseries |
| 101 | Track Load Failures | stat |
| 210 | Track Global Shutdown Completions | timeseries |
| 102 | Track Save Failures | stat |
| 103 | Track Global Admin Failures | stat |
| 111 | Track Global Read Latency | timeseries |
<!-- END SHIPPED PANEL INVENTORY -->
