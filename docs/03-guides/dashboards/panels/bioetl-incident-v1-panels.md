#<!-- BEGIN SHIPPED PANEL INVENTORY -->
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
