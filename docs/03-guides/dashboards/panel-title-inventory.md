# Panel Title Inventory

Generated from `grafana/dashboards/*.json`.

## KPI ownership contract anchors

Machine-readable SSOT: `docs/03-guides/dashboards/contracts/navigation-links.yaml` (`kpi_ownership`).

| KPI key | Canonical UID | Mirror panel(s) |
|---|---|---|
| `failed_runs_in_range` | `bioetl-overview-v2` | — (dashboard retired) |
| `worst_lag_stage` | `bioetl-overview-v2` | — (dashboard retired) |
| `worst_backlog_stage` | `bioetl-overview-v2` | — (dashboard retired) |

| Dashboard | Panel ID | Title |
| --- | ---: | --- |
| bioetl-control-plane-v1.json | 9422 | Review Exact Replay Readiness |
| bioetl-control-plane-v1.json | 9400 | Inspect Scope & Evidence |
| bioetl-control-plane-v1.json | 1000 | Navigate Dashboards |
| bioetl-control-plane-v1.json | 9423 | Review Exact Replay Checks |
| bioetl-control-plane-v1.json | 9408 | Review Replay Evidence |
| bioetl-control-plane-v1.json | 9418 | Review Selected-Run Trust |
| bioetl-control-plane-v1.json | 9430 | Inspect Manifest / Lineage / Retention |
| bioetl-control-plane-v1.json | 9414 | Review Manifest Validation |
| bioetl-control-plane-v1.json | 9415 | Review Lineage Validation |
| bioetl-control-plane-v1.json | 9416 | Review Retention Compliance |
| bioetl-control-plane-v1.json | 9431 | Inspect Resume / Checkpoint |
| bioetl-control-plane-v1.json | 9413 | Review Checkpoint Validation |
| bioetl-control-plane-v1.json | 9406 | Compare Checkpoint Anchors |
| bioetl-dq-v2.json | 1000 | Navigate Dashboards |
| bioetl-dq-v2.json | 9400 | Review Selected Run Context |
| bioetl-dq-v2.json | 9406 | Review Selected Run Quality |
| bioetl-dq-v2.json | 9402 | Inspect Run Identity |
| bioetl-dq-v2.json | 9403 | Inspect Processed Records |
| bioetl-dq-v2.json | 9450 | Inspect Saved Run Evidence |
| bioetl-dq-v2.json | 9460 | Inspect Selected Run Stages |
| bioetl-dq-v2.json | 9451 | Inspect Selected Run Domains |
| bioetl-dq-v2.json | 9452 | Inspect Selected Run Identity |
| bioetl-dq-v2.json | 9473 | Inspect Recorded Losses |
| bioetl-incident-v1.json | 9400 | Understand Incident Scope |
| bioetl-incident-v1.json | 9401 | Monitor Scope Status · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 1000 | Navigate Dashboards |
| bioetl-incident-v1.json | 2010 | Inspect Ranked Suspects · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2005 | Monitor Global Alerts · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2001 | Start Incident Triage |
| bioetl-incident-v1.json | 8809 | Observability Signals |
| bioetl-incident-v1.json | 8810 | Review Observability States |
| bioetl-incident-v1.json | 894 | Review Coverage Limits |
| bioetl-incident-v1.json | 9102 | Monitor Coverage · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 907 | Monitor Telemetry · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 9491 | Inspect Telemetry Coverage · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 32010 | Browse Global Suspects |
| bioetl-incident-v1.json | 22010 | Inspect Global Suspects (Full) · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 32005 | Browse Global Alerts |
| bioetl-incident-v1.json | 22005 | Monitor Global Alerts (Full) · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2020 | Review Alert Evidence |
| bioetl-incident-v1.json | 2006 | Track ${alert_history_caption} |
| bioetl-incident-v1.json | 2007 | Assess Impact & Confidence |
| bioetl-incident-v1.json | 2099 | Domain Suspect Details · GLOBAL / CURRENT |
| bioetl-incident-v1.json | 2002 | Inspect Runtime Suspects |
| bioetl-incident-v1.json | 2003 | Inspect Provider Suspects |
| bioetl-incident-v1.json | 2004 | Inspect DQ Suspects |
| bioetl-incident-v1.json | 22011 | Inspect Global Signal Measurements · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 22012 | Inspect Stage Snapshot Clocks · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2100 | Inspect Selected Run Summary |
| bioetl-incident-v1.json | 2101 | Review Selected Run Verdict |
| bioetl-incident-v1.json | 9452 | Inspect Selected Run Identity · Run Overview |
| bioetl-incident-v1.json | 9450 | Inspect Saved Run Evidence · Data Quality |
| bioetl-incident-v1.json | 9451 | Inspect Selected Run Domains · Data Quality |
| bioetl-incident-v1.json | 9460 | Inspect Selected Run Stages · Data Quality |
| bioetl-incident-v1.json | 9700 | Inspect Current Workflow Evidence · ${workflow_evidence_freshness} · threshold 24h |
| bioetl-incident-v1.json | 9701 | Review Snapshot Workflow Evidence · ${workflow_evidence_freshness} · threshold 24h · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 8817 | Runtime blocker diagnostics |
| bioetl-incident-v1.json | 242 | Inspect Active Runtime Blocker Detail |
| bioetl-incident-v1.json | 8808 | Fleet run outcomes and accounting |
| bioetl-incident-v1.json | 18940 | Monitor Pipeline Status · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 9101 | Review Runtime Blockers · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 9463 | Review Total Run Duration |
| bioetl-incident-v1.json | 207 | Track Phase Duration |
| bioetl-incident-v1.json | 239 | Track Pipeline Duration |
| bioetl-incident-v1.json | 205 | Monitor Failed Runs |
| bioetl-incident-v1.json | 230 | Monitor Pipeline Alerts |
| bioetl-incident-v1.json | 9996 | Track Failed Workflow Runs |
| bioetl-incident-v1.json | 236 | Monitor Groups Without Records |
| bioetl-incident-v1.json | 9997 | Track Failed Workflow Steps |
| bioetl-incident-v1.json | 241 | Compare Records by Stage & Run Type |
| bioetl-incident-v1.json | 2542 | Review Cross-Domain Handoffs |
| bioetl-incident-v1.json | 240 | Track Records by Stage / Interval |
| bioetl-incident-v1.json | 9991 | Start Pipeline Triage |
| bioetl-incident-v1.json | 8813 | Fleet stages and runtime errors |
| bioetl-incident-v1.json | 2460 | Review Stage Progress · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 238 | Track Stage Backlog Trend |
| bioetl-incident-v1.json | 2541 | Review Runtime Escalation |
| bioetl-incident-v1.json | 237 | Monitor Worst Stage Lag |
| bioetl-incident-v1.json | 16 | Monitor Active Blocker Count · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 21 | Monitor Memory Pressure |
| bioetl-incident-v1.json | 256 | Review Errors by Stage & Code |
| bioetl-incident-v1.json | 9105 | Track Stage Lag |
| bioetl-incident-v1.json | 243 | Inspect Stage Expectedness |
| bioetl-incident-v1.json | 220 | Monitor Runtime Error Rate |
| bioetl-incident-v1.json | 8811 | Fleet manifests and lineage |
| bioetl-incident-v1.json | 122 | Track Missing Lineage |
| bioetl-incident-v1.json | 137 | Track Lineage Failures |
| bioetl-incident-v1.json | 1 | Track Manifest Failures |
| bioetl-incident-v1.json | 3 | Track Incompatibilities |
| bioetl-incident-v1.json | 104 | Track Unreconstructable |
| bioetl-incident-v1.json | 138 | Review Missing Lineage by Layer |
| bioetl-incident-v1.json | 120 | Track Replay Drift |
| bioetl-incident-v1.json | 132 | Monitor Manifest (30m) |
| bioetl-incident-v1.json | 131 | Track Observed Manifest Write Increments |
| bioetl-incident-v1.json | 112 | Compare Lineage Persistence Outcomes |
| bioetl-incident-v1.json | 8814 | Fleet replay, checkpoints and ledger |
| bioetl-incident-v1.json | 891 | Monitor Replay · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 892 | Track Checkpoint · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 893 | Monitor Ledger · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2 | Track Ledger Failures |
| bioetl-incident-v1.json | 130 | Track Replay Blockers |
| bioetl-incident-v1.json | 133 | Monitor Ledger (30m) |
| bioetl-incident-v1.json | 121 | Track Peak Replay Lag |
| bioetl-incident-v1.json | 134 | Track Replay Drift by Type |
| bioetl-incident-v1.json | 8805 | Compare Checkpoint Outcomes |
| bioetl-incident-v1.json | 135 | Track Replay Lag |
| bioetl-incident-v1.json | 8807 | Compare Ledger Appends by Type & Status |
| bioetl-incident-v1.json | 105 | Track Checkpoint Save Latency |
| bioetl-incident-v1.json | 106 | Track Global Checkpoint Admin Latency |
| bioetl-incident-v1.json | 8812 | Fleet provider and quality alerts |
| bioetl-incident-v1.json | 4 | Inspect DQ Alert Conditions |
| bioetl-incident-v1.json | 5 | Inspect Control Plane Alerts |
| bioetl-incident-v1.json | 6 | Inspect Provider Alerts |
| bioetl-incident-v1.json | 259 | Inspect Global Provider Alert Conditions |
| bioetl-incident-v1.json | 908 | Review Observed Terminal Counters |
| bioetl-incident-v1.json | 8815 | Fleet storage and process signals |
| bioetl-incident-v1.json | 7 | Inspect Entities Stale Over 24h |
| bioetl-incident-v1.json | 8804 | Track Global Read Failures |
| bioetl-incident-v1.json | 136 | Monitor Global Read Failures (30m) |
| bioetl-incident-v1.json | 2461 | Inspect Snapshot Missing Stage Signals · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-incident-v1.json | 2543 | Review Global Process Signals |
| bioetl-incident-v1.json | 8806 | Compare Global Reads by Store |
| bioetl-incident-v1.json | 209 | Track Global Shutdown Starts |
| bioetl-incident-v1.json | 101 | Track Load Failures |
| bioetl-incident-v1.json | 210 | Track Global Shutdown Completions |
| bioetl-incident-v1.json | 102 | Track Save Failures |
| bioetl-incident-v1.json | 103 | Track Global Admin Failures |
| bioetl-incident-v1.json | 111 | Track Global Read Latency |
| bioetl-incident-v1.json | 8816 | Fleet audit storage |
| bioetl-incident-v1.json | 107 | Compare Global Audit Write Outcomes |
| bioetl-incident-v1.json | 108 | Compare Global Audit Query Outcomes |
| bioetl-incident-v1.json | 109 | Track Global Audit Write Latency |
| bioetl-incident-v1.json | 110 | Track Global Audit Query Latency |
| bioetl-overview-v2.json | 9603 | Review Selected Run Status |
| bioetl-overview-v2.json | 9604 | Inspect Run Details |
| bioetl-overview-v2.json | 1000 | Navigate Dashboards |
| bioetl-overview-v2.json | 99 | Review Run Context |
| bioetl-overview-v2.json | 9002 | Review Run Domains |
| bioetl-overview-v2.json | 9300 | Review Run Identity |
| bioetl-overview-v2.json | 9605 | Review Fleet Alerts · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-overview-v2.json | 9606 | Track Processing Start Age · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-overview-v2.json | 2005 | Monitor Global Alert Snapshot · Period End · ${__to:date:YYYY-MM-DD HH}:${__to:date:mm} UTC${__to:date:Z} |
| bioetl-overview-v2.json | 9480 | Review Provider Evidence |
| bioetl-overview-v2.json | 9481 | Review Provider Check |
| bioetl-overview-v2.json | 9460 | Review Selected Run Stages |
| bioetl-overview-v2.json | 9482 | Review Contract Exclusions |
| bioetl-overview-v2.json | 9483 | Review FK Comparison Scope |
| bioetl-run-explorer-v1.json | 1000 | Navigate Dashboards |
| bioetl-run-explorer-v1.json | 3010 | Inspect Recent Runs (last 20) · independent of time range |
| bioetl-run-explorer-v1.json | 1 | Understand Run Scope |
