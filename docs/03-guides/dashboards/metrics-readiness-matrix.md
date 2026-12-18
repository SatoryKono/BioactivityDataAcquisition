______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-17'

______________________________________________________________________

# Metrics readiness by dashboard and evidence source

Use this matrix to identify the evidence a panel requests. **A contract
does not establish live availability.** For HTTP, check the response,
selected Run ID and saved evidence. For Prometheus, inspect the query
result and sample time in the relevant scope. HELP and TYPE lines alone
do not show that a metric has samples. A query error or missing telemetry
cannot establish a healthy result. An empty event list can be valid after
a successful query with verified coverage.

The tables follow `contracts/panel-content-contract.yaml`. Each row names
a dashboard UID and local panel ID. An arrow separates Native and Adaptive
titles or bindings when they differ. Period End titles omit the rendered date. Binding
names the HTTP path, the local donor panel or a representative PromQL metric.
For first-window geometry use `contracts/layout-budgets.yaml`. Navigation
and guidance without queries are listed in `library-panels-inventory.md`.

## Operator first window

**Run Explorer** lists the last 20 launches independently of the dashboard
time range. Select a complete Run ID to investigate one run. **Replay
Readiness**, **Run Overview** and **Data Quality** use BioETL Ops HTTP.
The selected-run requests carry `require_exact_run=1`. A panel using
Grafana's dashboard datasource reuses the donor's result. On Run Overview
the status, action and context share the domains response. On Data Quality
the separate processed-records request uses `view=balance`.

Native Replay Readiness reuses the saved trust response for both the
verdict and checks. Adaptive loads the verdict through Grafana's Ops HTTP
proxy using `options.replayVerdict.requestHref` when a run is selected.
Its checks still reuse the trust response. The Adaptive catalog and quality
panels also change presentation while retaining the same HTTP requests.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-run-explorer-v1` | 3010 | Inspect Recent Runs (last 20) · independent of time range | forensic_table | global | ops_http | `/ops/observability/pipeline-run-reports` |
| `bioetl-control-plane-v1` | 9422 | Review Exact Replay Readiness | verdict | selected_run | ops_http | `panel 9418 → /ops/observability/selected-run-status` |
| `bioetl-control-plane-v1` | 9423 | Review Exact Replay Checks | forensic_table | selected_run | ops_http | `panel 9418` |
| `bioetl-overview-v2` | 9603 | Review Selected Run Status | evidence_table | selected_run | ops_http | `panel 9002` |
| `bioetl-overview-v2` | 9604 | Inspect Run Details | indicator | selected_run | ops_http | `panel 9002` |
| `bioetl-overview-v2` | 99 | Review Run Context | identity_table | selected_run | ops_http | `panel 9002` |
| `bioetl-overview-v2` | 9002 | Review Run Domains | evidence_table | selected_run | ops_http | `/ops/observability/selected-run-status` |
| `bioetl-dq-v2` | 9400 | Review Selected Run Context | identity_table | selected_run | ops_http | `panel 9406` |
| `bioetl-dq-v2` | 9406 | Review Selected Run Quality | evidence_table | selected_run | ops_http | `/ops/observability/selected-run-status` |
| `bioetl-dq-v2` | 9402 | Inspect Run Identity | guidance | selected_run | ops_http | `panel 9406` |

**Incident Workspace** evaluates the worst domain for the chosen workflow,
pipeline and run type. The ranked suspects span the fleet. Neither query
uses Run ID. Treat a ranked signal as a lead for investigation.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-incident-v1` | 9401 | Monitor Scope Status · Period End → Monitor Scope Status | indicator | time_range | prometheus | `bioetl_workflow_scope_priority_by_input` |
| `bioetl-incident-v1` | 2010 | Inspect Ranked Suspects · Period End → Inspect Ranked Suspects | forensic_table | time_range | prometheus | `bioetl_incident_ranked_evidence` |

## Data Quality below the first window

Inspect Processed Records starts on the fold after the seven-row header.
The request still uses `view=balance` for the selected Run ID.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-dq-v2` | 9403 | Inspect Processed Records | forensic_table | selected_run | ops_http | `/ops/observability/processed-records` |

## Run Overview below the first window

These Prometheus panels are independent of the saved verdict. The alerts
and alert table are global. Processing start age follows the pipeline filter
and measures time since the oldest observed processing start in scope.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-overview-v2` | 9605 | Review Fleet Alerts · Period End → Review Fleet Alerts · Global Now | indicator | time_range | prometheus | `bioetl_fleet_alerts` |
| `bioetl-overview-v2` | 9606 | Track Processing Start Age · Period End → Track Processing Start Age | freshness | time_range | prometheus | `bioetl_data_freshness_seconds` |
| `bioetl-overview-v2` | 2005 | Monitor Global Alert Snapshot · Period End → Monitor Global Alert State | evidence_table | time_range | prometheus | `bioetl_incident_global_alerts` |

For the Incident and Run Overview Prometheus rows above, Native evaluates
at the selected period end. Adaptive uses a CURRENT clock independent of
the historical end. Check `options.currentView.queries` in the selector
shell when its top-level `targets` is empty. The contract scope
`time_range` describes the Native model. A CURRENT result does not
reconstruct the state at the time of a saved run.

## Service first windows

**Grafana metrics** uses manual refresh. **Prometheus 2.0 Stats** refreshes
every minute. Both profiles use the service models' own PromQL and time
windows. Verify each target and its scrape history before interpreting
rates, percentiles or missing series.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `isFoa0z7k` | 40 | Manual refresh · Grafana health · HTTP window 5m | indicator | time_range | prometheus | `up` |
| `isFoa0z7k` | 4 | Target availability by instance | indicator | time_range | prometheus | `up` |
| `isFoa0z7k` | 15 | HTTP and WebSocket | trend | time_range | prometheus | `grafana_http_request_duration_seconds_count` |
| `isFoa0z7k` | 11 | Monitor Requests by Channel | trend | time_range | prometheus | `grafana_api_response_status_total` |
| `UDdpyzz7z` | 40 | Scrape health · 5m | evidence_table | time_range | prometheus | `up` |
| `UDdpyzz7z` | 14 | Scrape p95 and timeout | trend | time_range | prometheus | `scrape_duration_seconds` |
| `UDdpyzz7z` | 29 | Active Appenders | trend | time_range | prometheus | `prometheus_tsdb_head_active_appenders` |
| `UDdpyzz7z` | 42 | Open file descriptors | trend | time_range | prometheus | `process_open_fds` |
