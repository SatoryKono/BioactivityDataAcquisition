______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-10-15'

______________________________________________________________________

# Operator UX v2 (Dashboard System 2.0)

Check both `grafana/dashboards/` and `grafana/dashboards-adaptive/` for layout.
Normative design track for epic #6800 (DUX). See also
[verdict-ontology.md](verdict-ontology.md), [migration-map-v2.md](migration-map-v2.md),
[library-panels-inventory.md](library-panels-inventory.md),
[metrics-readiness-matrix.md](metrics-readiness-matrix.md).

## Goals

1. **Evidence first** — saved run assessments or time-scoped incident signals before multi-paragraph prose.
2. **Explicable verdicts** — every non-OK state exposes basis + confidence + next action.
3. **Context-preserving handoffs** — inter-dashboard links keep `${__url_time_range}` and key vars.
4. **≤7 first-class workspaces** — Fleet / Incident / Pipeline / Provider / Data Trust / Control Plane / Run.
5. **Platform-agnostic** — no lock-in to Grafana Drilldown Investigations.

## First-screen zones (required)

| Zone | Purpose | Budget |
| --- | --- | --- |
| **Nav bus** | Numbered five-dashboard switcher `1–5` (Run Explorer…Incident Workspace), including Data Quality and Run Explorer | Shared link-only `h=2` on all five dashboards (DASH-FIT-004 / `layout-budgets.yaml`; shipped nav id=1000); slugs are Grafana title slugs; wrap at 1024px; owned by `render_nav_bus.py` |
| **Evidence scope** | Saved run, period end or CURRENT | Use the dashboard-specific panels in the readiness matrix |
| **Evidence** | Population / matrix / blockers / reasons | Above fold (typically `y` ≤ 17) |
| **Actions** | ≤4 CTA links or compact route table | Not a multi-screen narrative |
| **Confidence** | Missing telemetry / INCOMPLETE basis | Explicit copy or card, never silent green |

### First-screen checklist (agents + humans)

Before shipping a dashboard edit:

1. Can an operator answer the ONE BIG QUESTION in ≤30s without expanding rows?
2. Is evidence (table/matrix/stat strip) visible before long provenance prose?
3. Are First Action CTAs ≤4 and actionable (dashboard/runbook links with time)?
4. Do empty states distinguish: no events / no projection / no scrape / invalid scope?
5. Is `run_id` never used as a Prometheus high-cardinality label?
6. Do collapsed rows hold forensics only (Tier 3–4)?

## Prose budget

- Nav text panels: navigation chrome only, not runbooks.
- Provenance: scope + identity anchors; full manifest forensics stay collapsed.
- First Action: ordered steps or route table; max ~120 words equivalent.

## Variable-secondary rule

Selectors (`pipeline`, `run_type`, `provider`, …) are **filters**, not the primary
UX. Run Overview shows saved provider evidence. Incident Workspace exposes fleet
signals independently of the selected Run ID.

## Empty-state taxonomy

| UI signal | Meaning | Next action |
| --- | --- | --- |
| `0` / VALID EMPTY | Query ok, zero matching events | Stay / monitor |
| `UNKNOWN` / TELEMETRY ABSENT | Required series missing | Scrape/rules repair |
| `INCOMPLETE` | Trust gate: evidence gap | Fix missing evidence before resume |
| Backend error | HTTP/Prom failure | Check Ops HTTP / Prometheus |

## Historical DSA layout (2026-07-28, superseded)

The following layout and panel assignments are historical. Use the active panel inventory and readiness matrix above for both shipped profiles.

- First-screen cell = `state × confidence × basis × next_action` ([verdict-ontology.md](verdict-ontology.md)).
- **Operations Home** (`bioetl-overview-v2`): Status + Inputs + First Action; domain tables stay collapsed matrix detail.
- **Run Explorer hub**: only `bioetl-run-explorer-v1` ships full first-screen ID/Processed Records; other boards keep collapsed thin shell.
- **Telemetry confidence** (Runtime `#9102`) is not pipeline health.
- **Incident** remains read-only; alerts now + history form one evidence timeline.
- Portfolio is **5 UIDs** (control-plane, overview, dq, incident, run-explorer); `bioetl-runtime`/`bioetl-provider-health-v2` retired; logical 6-workspace IA via nav/docs/Scenes (ADR-053).

## Trace an incident

Start with the scope in 9401 and the ranked suspects in 2010.
Check 2005 for global alerts. Open 2020 for the full list in 22005.
Keep the time range and pipeline when investigating a fleet symptom.

- To open domain diagnostics, use the action on the affected row in 9101
  under Fleet Outcomes (8808). The destination resets the selected run.
- For the stage and cause, open Fleet Stages (8813) and inspect 242.
  Read Pipeline, Severity and Reason first. Signal identifies the derived
  condition. Check Run type, Stage and Area before choosing a runbook.
  Inspect raw query frames to see routing labels. A dash in a sparse field
  means that the row has no value for that field.
- A table with no rows is inconclusive until the scope is healthy and
  telemetry coverage is complete. Keep the period end visible.

## Context-preserving link standard

Every inter-dashboard link MUST:

- include `${__url_time_range}` (or `from=${__from}&to=${__to}` for Explore)
- pass allowed vars only (see `contracts/navigation-links.yaml`)
- set `includeVars: false` when URL enumerates vars explicitly
- never inject `run_id` into Prometheus selectors

## KPI targets (measurement, not claims)

See [usability-baseline-protocol.md](usability-baseline-protocol.md):

| Proxy | Baseline (pre-2.0 audit) | Target |
| --- | ---: | ---: |
| Clicks to first cause | 6–12 | 3–5 |
| Screens per investigation | 4–5 | 2–3 |
| Time-to-first-suspect | often >60s | ≤30s on first screen |

The table above is the historical pre-2.0 investigation proxy. RF-004 (#10167)
uses the current 21-task protocol: first correct insight target 5–10 seconds,
with loading and understanding reported separately. Publish success, participant
type/count, first/repeat sample sizes, median/max time and clicks/interactions,
diagnostic depth and context loss. Historical counts and static navigation edges
are not a baseline measurement for a new candidate. Deviations require a reason,
panel/question-specific disposition and retest after any improvement. Astra is an
AI operator; agent performance remains separate from human usability evidence.

For the owner-approved 2026-09-08 closeout of #10167, the operator gate uses
`AI_SCENARIOS`: 21 verified AI tasks, descriptive elapsed time and explicit
`human_usability_status=NOT_MEASURED` with human N=0. The 5–10 second human target
is not measured in that scope. See the protocol for the required decision receipt
and destination/return evidence; the remaining #10185/#10171 gates still apply.

## WCAG notes

- Status colors use green/orange/red/gray with **text mappings** (OK/WARN/CRIT/UNKNOWN).
- Nav bus keeps contrast on dark/light themes (theme-safe borders).
- Do not rely on color alone for severity.

## DUX3 residual enforcement (2026-07-29)

Post-DSA screenshot audit residual. Normative detail:
[dux3-residual-contracts.md](archive/audit-protocols/dux3-residual-contracts.md).

### First-screen scope markers

**Grammar** (documented + panel descriptions; titles stay contract-stable):

`[SCOPE·FAMILY]` where:

- **SCOPE** ∈ `NOW | RANGE | RUN | WORKFLOW | GLOBAL`
- **FAMILY** ∈ `HEALTH | EXEC | EVIDENCE | IMPACT | APPLICABILITY`

Scope markers are enforced in **panel descriptions** and
[dux3-residual-contracts.md](archive/audit-protocols/dux3-residual-contracts.md) so integration title
contracts remain stable. Provenance strips carry the operator-facing legend.

### Residual rules

1. Telemetry SCRAPING / scrape-gap chips are **EVIDENCE**, not pipeline HEALTH.
2. Empty provider selection is **N/A**, not green zero success.
3. Dual RANGE 100% scores are not peer “all healthy” when NOW Status is UNKNOWN.
4. Replay Safety is evidence-qualified; overall INCOMPLETE owns the headline when incomplete.
5. Incident suspects default to **WORKFLOW/GLOBAL** blast radius unless pipeline-filtered.
6. ID / Processed Records: **Run Explorer hub**; other boards keep **collapsed thin shell** only.
7. Prefer typed empty states (`VALID_EMPTY`, `MISSING`, `N/A`, `STALE`, …) over bare UNKNOWN.

### Evidence artifacts

- `docs/03-guides/dashboards/archive/audit-protocols/dux3-first-screen-inventory.json` (#7054)
- `docs/03-guides/dashboards/archive/audit-protocols/dux3-audit-selection-notes.md` (#7054)
- DUX3–DUX7 closeouts are evidence-only. Their one-shot applicators were retired
  on 2026-08-19 after the shipped dashboard JSON and archived evidence became
  the durable record.

### DUX4 visual enforcement (2026-07-29, epic #7088)

- Harness: [dux4-title-scope-harness.md](archive/audit-protocols/dux4-title-scope-harness.md)
- Override inventory: [dux4-field-override-inventory.json](archive/audit-protocols/dux4-field-override-inventory.json)
- Panel matrix: [dux4-panel-redesign-matrix.json](archive/audit-protocols/dux4-panel-redesign-matrix.json)
- Variable rules and closeout evidence: GitHub epic `#7088`
- The one-shot DUX4 applicator was retired on 2026-08-19; use the tracked
  dashboard JSON and the linked audit artifacts as the source of truth.
