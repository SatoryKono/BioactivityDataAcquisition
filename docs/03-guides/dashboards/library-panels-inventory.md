______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-21'

______________________________________________________________________

# Logical panel patterns in Grafana

Identify a panel by **dashboard UID and panel ID**. Both full profiles ship
five operator dashboards with 142 objects including rows and nested panels.
Their providers also load Grafana metrics (`isFoa0z7k`, 14 objects) and
Prometheus 2.0 Stats (`UDdpyzz7z`, 16 objects). None of these 172 objects
per profile has a Grafana `libraryPanel` reference. Editors maintain the
shared patterns in dashboard models. Editing one panel in Grafana does
not propagate the change to other dashboards.

Check provider paths under `grafana/provisioning/` against `grafana/dashboards/`
(Native) and `grafana/dashboards-adaptive/` (Adaptive). The operator counts
come from `contracts/dashboard-inventory.yaml`. Roles, scopes and evidence
sources come from `contracts/panel-content-contract.yaml`. The tables use
display titles, omit the rendered date after Period End and show an arrow
only when titles differ. A panel binding refers to a donor on the same
dashboard. The **Source** column describes the underlying evidence.

## Navigation and scope

The navigation generator `scripts/ops/observability/grafana/render_nav_bus.py`
keeps five destinations in order on every operator dashboard. The current
destination stays visible. Run Explorer scope text explains the catalog and filter reset.
Replay Readiness and Incident Workspace use local ID 9400 for different
scope text (on Incident Workspace, `9400` also holds the inline triage links
to telemetry coverage and stage metrics). Data Quality uses 9400 for a saved context stat.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-run-explorer-v1` | 1000 | Navigate Dashboards | navigation | global | grafana_builtin | — |
| `bioetl-run-explorer-v1` | 1 | Understand Run Scope | guidance | global | grafana_builtin | — |
| `bioetl-control-plane-v1` | 1000 | Navigate Dashboards | navigation | global | grafana_builtin | — |
| `bioetl-control-plane-v1` | 9400 | Inspect Scope & Evidence | guidance | selected_run | grafana_builtin | — |
| `bioetl-overview-v2` | 1000 | Navigate Dashboards | navigation | global | grafana_builtin | — |
| `bioetl-dq-v2` | 1000 | Navigate Dashboards | navigation | global | grafana_builtin | — |
| `bioetl-dq-v2` | 9400 | Review Selected Run Context | identity_table | selected_run | ops_http | `panel 9406` |
| `bioetl-incident-v1` | 1000 | Navigate Dashboards | navigation | global | grafana_builtin | — |
| `bioetl-incident-v1` | 9400 | Understand Incident Scope | guidance | global | grafana_builtin | — |

## Reused evidence and diagnostic groups

Run Overview projects identity and provider evidence from the same saved
domain response. Data Quality owns the processed-record balance. Incident
Workspace groups fleet accounting and provider alerts in a row and lists
runtime blockers in a separate table. Expand the diagnostics to inspect those blockers.

| Dashboard UID | ID | Panel (Native → Adaptive) | Role | Scope | Source | Binding |
| --- | ---: | --- | --- | --- | --- | --- |
| `bioetl-control-plane-v1` | 9418 | Review Selected-Run Trust | evidence_table | selected_run | ops_http | `/ops/observability/selected-run-status` |
| `bioetl-overview-v2` | 9300 | Review Run Identity | identity_table | selected_run | ops_http | `panel 9002` |
| `bioetl-overview-v2` | 9480 | Review Provider Evidence | evidence_table | selected_run | ops_http | `panel 9002` |
| `bioetl-dq-v2` | 9403 | Inspect Processed Records | forensic_table | selected_run | ops_http | `/ops/observability/processed-records` |
| `bioetl-incident-v1` | 8808 | Inspect Fleet Outcomes & Provider Alerts | row_group | global | grafana_builtin | — |
| `bioetl-incident-v1` | 9101 | Review Runtime Blockers · Period End → Review Runtime Blockers | severity_table | time_range | prometheus | `bioetl_runtime_current_blocker_reason_scoped` |

For the catalog, replay verdict, incident suspects and first-window query
bindings see `metrics-readiness-matrix.md`.

## Historical references

The pre-cutover seven-board navigation, retired dashboard UIDs and earlier
panel assignments in `archive/`, the changelog and the marked historical
scenarios in `dashboard-v2-usage.md` describe previous releases. They are
excluded from the active panel tables. Drafts under `v3.0/` and JSON in
`grafana/service-dashboards/` are outside the two provisioned profiles.
