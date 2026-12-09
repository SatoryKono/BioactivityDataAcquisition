______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-09'

______________________________________________________________________
# Operator scenarios: five-portfolio map and 21 tasks (#10167 / T-06 · F-04)

## Current protocol

The primary role is the operator investigating pipeline execution and evidence.
The task owner approved the original page goals and Astra's diagnostic operator
role on 2026-09-08. On 2026-12-01 (Asia/Baghdad) the owner approved the T-06/F-04
remapping map as-is: retired `bioetl-runtime` / `bioetl-provider-health-v2` tasks
move onto Incident / Overview with new stable `task_id` values, and every
`target_panels` entry resolves to a shipped panel on the same UID or is marked
`not_applicable` with a same-task replacement panel id. Astra performs
`AI_AGENT` scenario checks; human usability is `NOT_MEASURED`. The approved role
does not execute replay.

| Dashboard / UID | Page goal | Q1: state/object | Q2: basis/reason | Q3 / navigation |
| --- | --- | --- | --- | --- |
| Trust / `bioetl-control-plane-v1` | Decide what evidence is needed before replay/resume | Exact replay readiness / selected-run trust | Ready evidence basis (ledger N/A → readiness) | Open evidence checks under Manifest/Resume rows |
| Overview / `bioetl-overview-v2` | Triage fleet, selected-run, provider, and stage evidence | Selected-run status; provider evidence; stages | Run domains; fleet alerts | Nav bus + provider evidence; return context |
| Data Quality / `bioetl-dq-v2` | Separate current quality from range impact | Selected-run DQ status / domains | Domains under saved-run evidence (reasons N/A) | Run context / identity / processed records |
| Incident / `bioetl-incident-v1` | Rank suspects and inspect pipeline fleet evidence | Scope status; pipeline status/coverage | Ranked suspects + alert evidence; runtime blockers | Impact/confidence + pipeline handoffs; return |
| Run Explorer / `bioetl-run-explorer-v1` | Find a run and open exact-run evidence | Recent runs catalog | _(stages remapped to Overview `stages-Q2`)_ | Artifact/identity via catalog + nav return |

Machine-readable bindings stay in
[operator-task-protocol.json](contracts/operator-task-protocol.json)
(`task_count: 21`). Navigation scenarios use explicit `navigation_scenario: true`
(not the historical `:Q3` suffix alone). For collapsed rows `8808` / `8809` /
`2020` / `9430` / `9431` / `9450`, expand the listed `expand_row_ids` before
scoring nested panels. Preserve allowed variables, fixed UTC range and explicit
timezone. Static reachability is not measured diagnostic click depth.

The recorder follows [usability-baseline-protocol.md](usability-baseline-protocol.md).
Machine-readable task IDs, roles and initial-state requirements are in
[operator-task-protocol.json](contracts/operator-task-protocol.json).
Before a session, bind fixture-specific answer keys to independently checked
evidence; unknown data must remain an explicit acceptable answer when warranted.
Do not show answer keys or target panels to an unexposed participant.

## Historical S1–S6 protocol and offline results (2026-07-27)

Everything below is retained as historical evidence. Its five-surface plan,
navigation counts and offline results do not describe current acceptance.

Offline-first playbook for the post-simplification dashboard set. **Family cause**
(which surface / which KPI) is the acceptance bar; row-level forensics stay on CLI.

## Shipped surfaces (interim 5, target 4)

| Surface | UID | Role |
| --- | --- | --- |
| **Trust** | `bioetl-control-plane-v1` | Replay / resume safety |
| **Overview** | `bioetl-overview-v2` | L0 system state + first action + alerts triage (collapsed) |
| **Pipeline Diagnostics** | `bioetl-runtime` | Execution blockers / error rate / workflow band |
| **Provider Health** | `bioetl-provider-health-v2` | Interim provider severity/causes (merge into PD later) |
| **Data Quality** | `bioetl-dq-v2` | DQ status, reasons, threshold |

Retired product UIDs (Phase 4): `bioetl-workflow-overview`, `bioetl-alerts-slo`
(workflow band lives under Pipeline Diagnostics; alerts triage under Overview).

## Navigation contract

Bus targets **3–4** peers (panel `id=1000`). Typical diagnosis ≤2 hops from Overview.

Refresh: **60s**. Run context (ID / Processed Records) is **collapsed** — expand only
when exact-run accounting is required.

## Scenarios

| ID | Question | Path | Pass criteria |
| --- | --- | --- | --- |
| **S1** | What needs attention? | Overview | Status + First Action on first paint; no need to open L1 |
| **S2** | Pipeline / stage blocked? | Overview → Pipeline Diagnostics | Runtime Blockers / Error Rate ≤2 hops |
| **S3** | Which provider / why? | Overview → Provider Health (or PD → Provider) | First paint: `9101` Monitor Fleet Severity + `9107` Inspect Status Reason; `9103` Inspect Top Provider Causes is 1-hop expand of row `9106` |
| **S4** | DQ / rejects / contracts? | Overview → Data Quality | Status + threshold on first paint; expand **Selected Range · Impact & Freshness** for reasons; rows via `bioetl quarantine inspect` |
| **S5** | Safe to replay / resume? | Overview → Trust | Replay Safety, Manifest/Ledger Integrity, Telemetry Missing on first paint; identity in collapsed row |
| **S6** | What is firing? | Overview → expand **Alert/SLO Triage** | ≤1 hop from Overview (no separate Alerts UID) |

## Offline dry-run record (2026-07-27)

| Scenario | Actions (panel/nav hops) | Notes |
| --- | --- | --- |
| S1 | 0 | Status + First Action present on `bioetl-overview-v2` first screen |
| S2 | 1 | Nav → Pipeline Diagnostics; Status + Runtime Blockers + Error Rate first paint |
| S3 | 1 | Nav not required if coming from PD; first paint is `9101`+`9107`; `9103` via expand `9106` |
| S4 | 1 | DQ Status + Threshold first paint; reasons under collapsed Selected Range row |
| S5 | 1 | Trust safety cards first paint; Identity evidence collapsed |
| S6 | 1 | Expand Overview Alert/SLO Triage row |

**Fail criteria checked offline:** no dual Status twins; first-paint Ops HTTP = 0;
no first-screen `$__range` / `${__range_s}`; max first-screen expr ≤200 (budget check green).

Live TTV ≤3s is **Should** and requires the monitoring stack; not required for this
closeout.

## CLI forensic replacements

| Need | Command / surface |
| --- | --- |
| Quarantine / reject rows | `bioetl quarantine inspect` |
| Checkpoint / manifest | Control-plane runbooks under `docs/05-operations/runbooks/` |
| Exact-run accounting | Expand **Run context** row or Ops HTTP `/ops/...` |

## Related

- Epic: #6570
- Budgets: `docs/03-guides/dashboards/contracts/performance-budgets.yaml`
- Check: `python -m scripts.engineering.qa check-dashboard-performance-budgets`


## Phase 2 PromQL diet (#6574)

First-screen PromQL is budgeted by `performance-budgets.yaml` in **error** mode:

- max first-screen expression length **≤200**
- worst first-load PromQL panels **≤6**
- first-screen `$__range` refs **0**
- timeseries panels use `maxDataPoints` (~400) and min step `1m` where applicable

Recording KPIs already live under `grafana/prometheus-rules/bioetl_observability.yml`
(e.g. `bioetl_runtime_error_rate_30m`, alert-condition recordings). Prefer
`max(rule)` / thin selectors on first paint; keep long multi-`label_replace`
evidence under collapsed progressive-disclosure rows.

### Operator “Explore” hops (Prometheus Explore bookmarks)

| ID | Intent | Start from | Notes |
| --- | --- | --- | --- |
| E1 | Histogram detail (p50/p99) | Pipeline Diagnostics collapsed rows | First paint keeps p95-class cards only |
| E2 | Errors by stage | Runtime / PD | Use `bioetl_errors_total` / stage series |
| E3 | Retries | Runtime | Prefer existing retry counters |
| E4 | Active alerts | Overview → Alert triage | `ALERTS` / alert condition recordings |
| E5 | CP latency | Trust | Manifest/ledger/checkpoint series |
| E6 | Reject topk | Data Quality collapsed range rows | Quarantine/reject series; row forensics on CLI |
