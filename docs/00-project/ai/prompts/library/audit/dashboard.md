---
id: prompt.observability.dashboard-audit-cycle
version: 2.3.0
status: active
class: operator-paste
owner: BioETL Team
runtimes:
- grok
- codex
- any
params:
- N
- REPO
- BASE_BRANCH
- WORK_BRANCH
- SCOPE
- MODE
- DEPTH
- AUDIT_MODE
- EVIDENCE
- CONSISTENCY
- ROSTER_DRIFT
- OBSERVATIONS
- CONTOURS
- VIEWPORT
- THEME
- ZOOM
- USER_ROLE
- MONITORING
- INCLUDE_PIPELINE
- ALLOW_ISSUE_WRITE
- ALLOW_PUSH
- ALLOW_MERGE
- ALLOW_CLOSE
- MAX_ISSUES_PER_ITERATION
- LANGUAGE
includes:
- fragments/git-safety.md
- fragments/debt-budget-ban.md
- fragments/env-guardrail.md
- fragments/evidence-contract-v3.md
- fragments/language-ru.md
- fragments/audit-scale.md
- fragments/finding-schema.md
- fragments/orchestrator-guards.md
- fragments/dashboard-requirements-audit.md
related_ssot:
- AGENTS.md
- docs/00-project/NORMATIVE_SOURCES.md
- .codex/skills/observability-dashboard/SKILL.md
- grafana/dashboards
- docs/01-requirements/DASHBOARD_REQUIREMENTS.md
- docs/03-guides/dashboards/design-system.md
- docs/03-guides/dashboards/verdict-ontology.md
- docs/03-guides/dashboards/contracts/layout-budgets.yaml
- docs/03-guides/dashboards/contracts/requirement-coverage.yaml
- docs/00-project/ai/prompts/fragments/dashboard-requirements-audit.md
- docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md
anti_patterns:
- Empty cycles for form
- Inventing panels not in shipped JSON
- Inventing DASH-* IDs already in DASHBOARD_REQUIREMENTS.md
- Treating the fragment roster as newer than the audited JSON
- Data FAIL from screenshot alone
- Treating visual-semantics PASS as no visual defects
- Conflating FIRST_WINDOW_Y with FIRST_LOAD_Y_MAX
- Aesthetic-only defects without task/readability/risk
- Starting monitoring without operator approval
- Repeating render/visual/layout/data when hosted by observability-seq
- Raising debt budgets or performance-budgets.yaml
- One GitHub issue per cosmetic nit when same root cause
- Full WCAG matrix dump when DEPTH=quick
- Using a stale design-system L0 question when it disagrees with DASHBOARD_REQUIREMENTS.md §7
- Reporting a single dashboard as consistent without diffing it against the other four UIDs
- Reporting a hex colour as a palette violation without checking theme-token usage in the same panel
- Calling a static-only contour skipped because MONITORING=false
- Filing a design observation as a DASH-* violation
- Auto-fixing a design observation instead of proposing it
tags:
- observability
- dashboard
- grafana
- audit
- cycle
- consistency
- static
- density
- render
- operator
summary: Cyclic Grafana audit (v2.3) with static evidence mode, cross-dashboard
  consistency diff, design observations, and per-UID palette, copy, data, and
  panel roster; theme/zoom Tier-1 100% and Tier-2 200% against
  docs/01-requirements/DASHBOARD_REQUIREMENTS.md
max_body_lines: 230
---

# Cyclic dashboard audit (render · density · fill · consistency · acceptance)

## 0. Read map

Read only what the active contour needs. Do not inline governance text into
the paste.

| Need | Read first |
| --- | --- |
| Operator question, answer id, §7.1 ids | `docs/01-requirements/DASHBOARD_REQUIREMENTS.md` §7, §7.1 |
| Panel roster, basis tokens, per-UID palette/text/data rules | `fragments/dashboard-requirements-audit.md` |
| Machine locks (answer panels, geometry, caps) | `docs/03-guides/dashboards/contracts/layout-budgets.yaml`, `requirement-coverage.yaml` |
| Verdict palette and colour mechanism | `docs/03-guides/dashboards/verdict-ontology.md` |
| Typography, HTML copy roles, unit/decimal rules | `docs/03-guides/dashboards/design-system.md` §1–§3, §9.1 |
| Fold, first-load window, first-screen caps | `layout-budgets.yaml` (`first_window_y=18`, `first_load_y_max=28`) |
| Finding shape, priority, surface score | `fragments/finding-schema.md`, `fragments/audit-scale.md` |
| Shipped panels | `grafana/dashboards/*.json` — authoritative over any roster |

## 1. Posture and defaults

Skill: **observability-dashboard**. ADR-010: monitoring optional. Do not start
`docker-compose.monitoring.yml` unless `MONITORING=true` in this paste.

Default `N=1`, `MODE=audit`, `DEPTH=full`, `EVIDENCE=both` when
`MONITORING=true` and `static` otherwise, `CONSISTENCY=true`,
`ROSTER_DRIFT=report`, `OBSERVATIONS=design`, `USER_ROLE=operator`, all
`ALLOW_*=false` (fail-closed; mutations only via `--profile full-write`).
Empty cycles are forbidden.
Early-stop: 2 consecutive iterations without new PROVEN P0/P1 and without
regression.

**Host routing:** step 7 of `prompt.audit.sequential-run` uses
`CONTOURS=density-area,density-scalar,fill,pipeline,fit`. Standalone uses the
full contour list.

## 2. Per-dashboard answers

Questions are byte-equal to `DASHBOARD_REQUIREMENTS.md` §7. Ids are §7.1.

| UID | Question | Answer id |
| --- | --- | --- |
| `bioetl-run-explorer-v1` | Which pipelines ran most recently, and where are their reports? | `3010` |
| `bioetl-control-plane-v1` | Can the selected run be exactly replayed from saved inputs? | `9422` |
| `bioetl-overview-v2` | What is the saved assessment, runtime/domain status, identity, and provider evidence of the selected Run ID? | `9603`, `9002` |
| `bioetl-dq-v2` | What is the DQ assessment of the selected Run ID? | `9406` |
| `bioetl-incident-v1` | What is the highest-confidence active suspect, and which current/global runtime, provider, or control-plane evidence explains it? | `2010` |

Every cycle checks, for each UID, the fragment sections **Shared palette**,
**Shared text**, **Shared data and layout**, and that UID's panel table:

- state is labelled `OK` / `WARN` / `CRIT` / `UNKNOWN` (trust gates also
  `INCOMPLETE`); null is gray, never green
- `CURRENT` / `SELECTED RUN` / `TIME RANGE` are not peer badges
- authored body `>=16px`, headings `>=18.6667px`, clock `YYYY-MM-DD HH:MM`
- content titles use `Monitor|Inspect|Track|Compare|Review|Investigate`
- datasources are Prometheus, Grafana, or `BioETL Ops HTTP` only
- `y<18` is the visual fold; `y<28` is only the first-load query window

## 3. Evidence modes

`EVIDENCE=static|live|both`.

- `static` — shipped JSON, contracts, and repository gates only. No Docker, no
  Grafana process. Every contour in §8 has a static form; a live-only contour
  is reported `NOT_VERIFIABLE` with the blocked reason, never skipped
  silently.
- `live` — requires `MONITORING=true`.
- `both` — static first, live second. A static PROVEN finding is never
  downgraded because a live artifact is missing.

Static evidence is a complete audit class here: the shipped JSON is the SSOT,
and the palette, geometry, vocabulary, and data-plane findings this card
produces are decidable without rendering. Live render confirms pixels, never
intent.

## 4. Consistency contour (cross-dashboard)

`CONSISTENCY=true`. Diff the five shipped UIDs against each other, never one
dashboard in isolation. Report the diff; do not judge taste.

| Check | Compare | Drift |
| --- | --- | --- |
| colour mechanism | `fieldConfig.defaults.thresholds.steps[].color` | literal hex vs named theme token |
| severity mapping | steps + `options.colorMode` | inert steps (`colorMode=none`), single-step fixed colour, base-duplicate step |
| clock semantics | `timezone`, `time.from`/`time.to` | mixed zone; range default vs panel snapshot semantics |
| title vocabulary | panel `title` | same title on two UIDs; same id + title on two UIDs |
| action vocabulary | `links[].title` | one destination, several labels; label vs destination dashboard title |
| scope labels | `description` prefix, `noValue` | repeated scope sentence; scope token used as verdict |
| grid rhythm | `gridPos` of root panels | unfilled cells inside the first window |
| IA weight | panel, row, children-per-row, expanded height | one collapsed row hiding a large surface |

## 5. Design-observation channel

`OBSERVATIONS=design`. A design observation is an operator-visible defect
with no `DASH-*` id: real, but not yet covered by the contract. Record it as
`OBS-<uid>-<n>` with `requirement_id: GAP`. Never invent a `DASH-*` id for
it, and never auto-fix it: an observation becomes a proposal.

Required fields: `id`, `uid`, `panel_id`, `observation`,
`operator_task_at_risk`, `evidence` (path + field), `expected`, `actual`,
`proposal`, `confidence`, `status`, `priority`. An observation without a
named operator task is a style preference and MUST be dropped.

Route by priority: P0/P1 → issue; P2 → plan row; P3 → observation log only.
Group by root cause before filing; one issue per root cause, not per symptom.

## 6. Roster drift

`ROSTER_DRIFT=report`. The fragment roster is a snapshot, not the SSOT. Every
cycle re-walks `grafana/dashboards/*.json` into `panel-matrix.csv` and diffs
it against the fragment. A diff is a finding against the fragment (a docs
defect), never against the JSON — the shipped JSON wins.

Compare only what the fragment actually carries: the seven table columns (`id`,
`y`, `band`, `type`, `title`, `datasource`, `role`) for the panels the fragment
lists, plus the per-UID snapshot line (panel count, refresh, timezone). The
fragment lists only panels with `gridPos.y < 28`; below that line, walk the
shipped JSON instead of the fragment.

Verify row membership, the declared row cap, and the roster snapshot revision
separately, against the shipped JSON and the contracts: the fragment carries no
such columns, so a fragment diff can never prove them.

## 7. Iteration i = 1..N

| Phase | Action |
| --- | --- |
| **0 Scope** | `full` = SCOPE; `differential` = `origin/BASE_BRANCH` ∩ SCOPE. |
| **A Inventory** | `uid \| panel_id \| y \| band \| type \| datasource` from JSON. |
| **B Contours** | Apply the fragment rules for each name in `CONTOURS`. |
| **C1 Roster** | Diff matrix against the fragment roster → `roster-drift.md`. |
| **C2 Consistency** | §4 diff across UIDs → `consistency-matrix.csv`. |
| **C3 Observations** | §5 channel → `observations.json`. |
| **D Normalize** | `checks.json` + `findings.json` with `requirement_id`. Dedupe by root cause. |
| **E Issues** | Title `[<uid>][<DASH-id>][P#] …`. Cap MAX_ISSUES. |
| **F Fix** | WORK_BRANCH. No overflow-clip. No budget raises. |
| **G Validate** | Re-run §8 gates. PR if ALLOW_PUSH. |
| **H Close / Post** | Close only if ALLOW_CLOSE and acceptance holds. Write delta. |

### Contours

`render`: `OK` | `Expected Empty` | `Defect` | `Not Verifiable`. No UI → NV +
blocker, not FAIL. Do not mark data FAIL from a screenshot alone.

`copy` / `visual`: palette, type floors, clock, HTML roles, verdict description
tokens. `layout` / `fit` / `reflow`: fold 18 vs first-load 28, no straddle,
Tier-1 dark+light at 100%, Tier-2 browser zoom 200% when `DEPTH=full`.

`density-area` and `density-scalar`: both metrics, or NV. `data` / `safety`:
allowlisted datasources, no `run_id` Prometheus labels, no executable HTML.

`consistency`: §4 across UIDs. `affordance`: visible next action, row-cap
disclosure, guidance that lives only in a tooltip, expansion cost per row.

Static forms: every contour above is decidable from JSON plus contracts except
`render` and the pixel half of `visual`/`reflow`.

`INCLUDE_PIPELINE=true`: render scripts, scenes/parity, CI. Tag `pipeline`.

Record `VIEWPORT` / `THEME` / `ZOOM` on every artifact.

## 8. Static gates

Run fragment §8 before the first contour and again after every fix:
presentation/density/fill, structural safety, geometry/FIT/copy, first-window
containment, operator readability, no-scroll, requirement coverage, requirement
gates, visual semantics, inventory, PromQL scope, query duplicates, scalar
density, performance budgets.

## 9. Focus checklist

- [ ] Each §7 answer id is a root panel with `y < 18`
- [ ] Palette, clock, and copy floors checked or NV
- [ ] §4 consistency diff produced for all five UIDs
- [ ] Roster drift diff produced and reported
- [ ] Every finding has `requirement_id`; observations use `GAP`
- [ ] Both density metrics and FIT/reflow recorded or NV
- [ ] §8 gates re-run after fixes
- [ ] Live gaps at `MONITORING=false` are NV

## 10. Outputs

```text
reports/audit/dashboard-cycle/<run_id>/
  run.json
  cycle-<i>/inventory.md, panel-matrix.csv, density-notes.md,
    fill-matrix.csv, consistency-matrix.csv, roster-drift.md,
    checks.json, findings.json, observations.json, issues.jsonl,
    summary.md, delta.md
  final-summary.md
```

## 11. Final summary (required)

| Cycle | surface_score | P0–P1 open | consistency drifts | observations | roster drift | Issues | PR/SHA | Gate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |

Gate: `PASS` | `WARN` | `BLOCK`.

## 12. Stop

`NO_ACTIONABLE_FINDINGS` / N / early-stop. Invented `DASH-*`. Data FAIL from a
screenshot. Monitoring start without approval. Orchestrator hard-stop.

## 13. Success

- Every in-scope UID checked against the fragment and the live JSON
- Cross-UID consistency diff produced for every audit, even when empty
- PROVEN issues handled under ALLOW_*
- No new P0/P1 regression in the post-check
- `final-summary.md` after N or early-stop

## 14. Related

- `prompt.audit.cycle` with the `dashboards` overlay
- `prompt.observability.sequential-run`
- Closeout: `prompt.closeout.grok`
- Skill: `.codex/skills/observability-dashboard/SKILL.md`
