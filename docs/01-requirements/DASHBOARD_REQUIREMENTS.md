______________________________________________________________________

Version: 1.0.0
Status: active
Class: normative
Owner: BioETL Team
Last verified: 2026-12-23

______________________________________________________________________

# BioETL Dashboard Requirements

## 1. Authority and scope

This document is the scoped normative contract for the five shipped Grafana
dashboards in `grafana/dashboards/*.json` and their Adaptive profile under
`grafana/dashboards-adaptive/*.json`. It expands `RULES.md` §3.2.3 into
testable presentation requirements without replacing `RULES.md`, accepted ADRs,
or the dashboard JSON source of truth.

Precedence inside this scope:

1. `docs/00-project/RULES.md` and accepted ADRs, especially ADR-010 and ADR-053;
2. this document for dashboard presentation requirements;
3. machine-readable selector/navigation contracts under
   `docs/03-guides/dashboards/contracts/`;
4. active dashboard design and operator guides;
5. archived DUX documents, which are historical evidence only.

Native and Adaptive also deliver service dashboards for Grafana and Prometheus
self-observation. Their semantic coverage follows the provisioned service JSON,
using the shared panel-content contract for purpose, evidence source, units,
query timing, and data-state expectations. The five operator answers, selector
contracts and first-window budgets retain their operator scope. The static
Prometheus-only profile follows DASH-STATE-005. The archived Prometheus Stats
model is outside the shipped service coverage.

The current shipping surface is Dashboard System 2.0. Draft `v3.0` documents
MUST NOT be treated as shipping requirements.

## 2. Terms and measurement boundaries

- **First window** (answer fold): top-level, non-row panels whose
  `gridPos.y < FIRST_WINDOW_Y` (`16`, from
  [`layout-budgets.yaml`](../03-guides/dashboards/contracts/layout-budgets.yaml)).
  It is the answer-first viewport band where area fills may encode the primary
  verdict.
- **First-load budget window**: top-level, non-row panels whose
  `gridPos.y < FIRST_LOAD_Y_MAX` (`28`, equal to
  [`performance-budgets.yaml`](../03-guides/dashboards/contracts/performance-budgets.yaml)
  `first_screen_y_max`). It selects panels for PromQL/HTTP first-load budgets
  only. It is not the visual fold and MUST stay distinct from `FIRST_WINDOW_Y`.
- **Additional panel group**: a Grafana `row` and its child panels, whether the
  row is shipped collapsed or materialized for audit.
- **Data-bearing panel** has at least one valid source in the active panel
  mode. Both canonical and Adaptive use
  `scripts/engineering/qa/dashboard_data_bearing.py` to select that source.
  1. Standard panels and SelectorShell modes that consume Grafana results
     use enabled `targets[]`. Prometheus requires a nonblank `expr`, and
     BioETL Ops HTTP requires an Infinity `url` under `/ops/`. A
     `-- Dashboard --` target must resolve its integer `panelId` within
     this dashboard to a valid source without cycles.
  2. SelectorShell in `current` mode uses enabled Prometheus queries from
     `options.currentView.queries` for a supported view and clock scope.
     Host targets cannot substitute for these queries. CURRENT retains its
     existing time semantics and cannot establish an exact Run ID.
  3. SelectorShell in `replay-verdict` mode uses
     `options.replayVerdict.requestHref` on the same-origin
     `/api/datasources/proxy/uid/bioetl-ops-http/ops/observability/selected-run-status`
     route with one selected `run_id` variable and one `require_exact_run=1`.
     The backend owns the read-only verdict.
  A target inherits the panel datasource or the provisioned Prometheus
  default when omitted. Unknown or inconsistent datasource identities,
  hidden queries, empty payloads and unrelated plugin options do not count.
  A panel type alone supplies no data. Rows and text are excluded.
- **Area fill**: background severity (`colorMode=background` or
  `backgroundSolid`), stat sparkline `graphMode=area`, table-cell
  `color-background`, chart/state `fillOpacity > 0`, a non-`none` default or
  override gradient, or an authored CSS `background`/`background-color`.
- **Text-only color encoding**: `colorMode=value`, table-cell `color-text`,
  threshold/series line color, or neutral `auto` table cells without an area
  fill.

Authored BioETL copy uses the browser reference ratio `1pt = 4/3px`:
`12pt = 16px`; `14pt = 18.6667px`. Render validation uses the unrounded pixel
thresholds. Grafana-managed panel chrome is governed separately by the pinned
Grafana theme tokens because dashboard JSON has no supported native-title font
size option.

## 3. P0 — truth, safety, and evidence

| ID | Requirement |
| --- | --- |
| `DASH-ARCH-001` | Grafana MUST remain an optional, read-only presentation adapter. It MUST NOT become a write authority, control plane, or required local runtime dependency. |
| `DASH-PORTFOLIO-001` | The five provisioned JSON UIDs defined by the approved 2026-10-02 JSON cutover in ADR-053 MUST remain authoritative rollback fallbacks until another approved cutover. Retired runtime/provider UIDs MUST NOT reappear in active links or provisioning. |
| `DASH-DATA-001` | Dashboard queries MUST use shipped metrics, recording rules, Grafana, or BioETL Ops HTTP contracts. Invented series are forbidden. |
| `DASH-DATA-002` | `run_id`, `manifest_id`, record identifiers, hashes, and filesystem paths MUST NOT be used as Prometheus labels or label filters. Exact-run identity belongs to Ops HTTP/control-plane evidence. |
| `DASH-STATE-001` | Missing required evidence MUST remain `UNKNOWN`, `INCOMPLETE`, or an explicit error; it MUST NOT become a healthy zero. |
| `DASH-STATE-004` | Present zero, absent telemetry, endpoint unavailable, and exact-run `processing_status` MUST remain distinct from `trust_status`. Terminal processing success MUST NOT be presented as lineage closure, retention compliance, or replay readiness. |
| `DASH-STATE-005` | When soft Grafana bootstrap cannot provision validated BioETL Ops HTTP, it MUST select a static Prometheus-only dashboard profile under the same five stable UIDs. That profile MUST contain no datasource/query targets, MUST state that Ops HTTP is not provisioned, and MUST state that no retention, replay, identity, or run verdict can be inferred. The full dashboard provider MAY be selected only after managed runtime identity and the Infinity dependency are ready; bootstrap status MUST expose the selected `dashboard_profile`. |
| `DASH-ZERO-001` | Synthetic zero is allowed only for documented zero-valid event counters. Status, cause, freshness, latency, and trust panels MUST preserve absence. |
| `DASH-DATA-003` | Removed datasources MUST stay removed (ADR-010): no panel or target MUST reference a `loki`/`tempo` datasource or the `:8081` quarantine-explorer endpoint. |
| `DASH-DATA-004` | Every panel/target datasource MUST be an allowlisted identity — the Prometheus object/string, `BioETL Ops HTTP`, or the built-in Grafana datasource. Unknown UIDs and `${DS_*}` export artifacts are forbidden. |
| `DASH-SEC-001` | HTML/text panels (`options.mode=html`) MUST NOT contain executable or embedding vectors (`<script>`, `<iframe>`, `<object>`, `<embed>`, `javascript:`, inline `on*=` handlers). |
| `DASH-STATE-003` | First-screen current-status severity cards (`stat` with `colorMode=background`) MUST set `noValue` to a fail-closed `UNKNOWN…` string; contextual empty-state text (`VALID EMPTY`, `SELECT RUN`, …) belongs to non-verdict panels only. |

## 4. P1 — operator decision path

| ID | Requirement |
| --- | --- |
| `DASH-FIRST-001` | Every dashboard MUST answer one operator question through `state × confidence × basis × next_action`. |
| `DASH-FIRST-002` | Current status and first action MUST precede selected-range and forensic evidence. Forensic rows MUST ship collapsed. |
| `DASH-STATE-002` | Operator states MUST use the canonical `OK/WARN/CRIT/UNKNOWN` palette; documented trust gates MAY add `INCOMPLETE`. Color MUST NOT be the only carrier of meaning. |
| `DASH-NAV-001` | Every dashboard MUST expose its declared navigation surface in `navigation-links.yaml`: the ordered header bus on all five active dashboards, with additional exact-run table actions on Run Explorer. Header links omit self-links; all routes preserve time, explicitly serialize target-allowlisted variables, and disable implicit variable copying. Each inbound header link titled `Runs` MUST apply `global_explorer_reset` to clear the selectors and exact-ID search. Row actions MUST carry the clicked row identity. |
| `DASH-SCOPE-001` | A data-bearing panel with `scope=selected_run` MUST use `evidence_source=ops_http`. Prometheus MUST NOT claim exact UUID scope (`DASH-DATA-002`). |
| `DASH-SCOPE-002` | `bioetl-overview-v2` first window MUST show `Review Selected Run Status` (`9603`) and `Review Run Domains` (`9002`). An unresolved Run ID (`-`) shows `SELECT RUN`; an explicit UUID retains that exact run. Saved verdicts MUST remain separate from labelled CURRENT fleet alert counts and processing-anchor age; those signals never attest the selected run. |
| `DASH-ACTION-001` | Critical operator panels MUST expose an actionable dashboard or runbook CTA without duplicate or conflicting handoffs. |
| `DASH-LAYOUT-001` | Top-level panels MUST NOT overlap or leave unexplained gaps. Additional diagnostics MUST use progressive disclosure. |

## 5. P1 — density, typography, and palette

### 5.1 Data density in additional panel groups

`REQ-DASH-001` / `DASH-DENSITY-001`:

- Apply the effective source definition from §2 to every operator group in
  each profile (currently 13 canonical and 13 Adaptive operator groups, excluding service row 42). The full inventory
  also includes the two provisioned service dashboards per profile, which
  contribute 29 of the 141 data-bearing panels and no operator groups.
- Every additional panel group MUST contain at least one data-bearing panel.
- Let `A(panel) = gridPos.w × gridPos.h`.
- Let `A_total` be the sum of `A(panel)` for all non-row child panels.
- Let `A_data` be the sum for data-bearing child panels.
- The area-weighted density `D_area = A_data / A_total` MUST be at least `0.60`.
- The count density `D_count = data_bearing_panels / child_panels` MUST be at
  least `0.50`.
- Zero-area panels, missing `gridPos`, and empty groups MUST fail closed.

The area-weighted score is the primary density measure because a small help
panel should not carry the same weight as a large data table. `D_count` prevents
one oversized chart from masking a prose-heavy group.

### 5.2 Typography floors

`REQ-DASH-002` / `DASH-TYPOGRAPHY-001`:

- BioETL-authored body copy inside text/navigation panels MUST be at least
  `12pt` (`16px`).
- BioETL-authored panel headings MUST be at least `14pt` (`18.6667px`;
  normally rounded to `19px`).
- Grafana-managed panel titles MUST remain at or above the pinned theme token
  baseline (`14px` in Grafana 12); other Grafana-managed panel text MUST remain
  at or above `12px`. These native surfaces MUST also pass the 200% reflow gate
  below. Global CSS overrides, sanitizer bypasses, and screenshot-only style
  injection are forbidden remedies.
- Text MUST wrap, reflow, or shorten instead of shrinking below the floor.
- Inline HTML/CSS sizes below the authored floor are forbidden in shipped JSON.
- Grafana-managed titles, Markdown, table cells, axes, and plugin-rendered text
  MUST be checked by computed-style render evidence; static JSON alone is not
  sufficient proof.

`DASH-REFLOW-001`:

- Every shipped dashboard MUST pass Dark and Light at 100% and 200% browser
  zoom for the 1366×768 physical viewport.
- The 200% browser profile MUST use a reduced CSS layout viewport plus matching
  device scale. Applying CSS `zoom` to the root document is not browser-zoom
  evidence because it magnifies the desktop layout without reflow.
- No profile may introduce page-level horizontal overflow, clipped titles,
  filters, KPIs or table headers, and controls MUST remain usable.

### 5.3 Palette and area fills

`REQ-DASH-003` / `DASH-COLOR-001`:

- Semantic state colors are fixed: `OK=green`, `WARN=orange`, `CRIT=red`,
  `UNKNOWN/INCOMPLETE=gray` for semantic area fills. For neutral text-only
  cards and table cells, the theme `text` token preserves contrast; a missing
  observation or unsupported replay must remain a textually identified neutral
  state. Native normal-size `color-text` verdicts use `semi-dark-green` for OK
  and `text` for WARN: Grafana's light-theme orange shades do not meet 4.5:1
  foreground contrast. The WARN label remains visible. Native large verdict
  text may use `dark-orange` (at least 3:1). Check rendered numeric values and
  unit suffixes separately. Each part requires 4.5:1 for normal text or 3:1
  for large text (24 CSS px, or 18.67 CSS px when bold). For ordinary table
  text, retain the warning label or measured number using the `text` token.
  SOURCE TIMEOUT and SOURCE QUEUE are
  retryable source failures; the large Replay verdict uses `dark-orange` and
  the Adaptive verdict uses its theme warning color and marker. SOURCE ERROR
  uses red. Navigation MAY use the approved slate/blue
  theme-safe palette from the generated navigation bus.
- Area fills are allowed only in the first window and only when paired with a
  textual state mapping.
- Additional panel groups and root panels below the first window MUST use
  text-only or line-only color encoding.
- Outside the first window, stat panels MUST use `colorMode=value`, tables MUST
  use `color-text` or neutral `auto`, chart/state `fillOpacity` MUST be `0`,
  gradients MUST be `none`, and authored text panels MUST NOT set a background.
- No exception may be added merely to preserve a legacy screenshot. A necessary
  exception requires a documented operator rationale and a contract-test change.

`DASH-COLOR-002` — one color mechanism for the whole fleet:

- Every state color MUST be a named Grafana theme token (`green`, `orange`,
  `red`, `gray`, `yellow`, `blue`, `purple`, `dark-orange`, `text`,
  `semi-dark-green`, `transparent`). Hex literals in `thresholds.steps[].color`, in value
  mappings (`mappings`, `valueMappings`, including field overrides) and in
  any other state color position are forbidden: a literal keeps the value of
  one theme, while a token is resolved against the active theme, so one state
  would otherwise be painted differently in Dark and Light.
- A threshold step MUST NOT repeat the color already in force for the
  preceding range. Such a step can never change the color and is unreachable.
- Replacing a color with a token MUST NOT change threshold values, `noValue`
  text, or the meaning of a panel description.

### 5.4 Scalar information density in additional panel groups

`REQ-DASH-004` / `DASH-DENSITY-002`:

- Scalar panel = `stat`, `gauge`, or `bargauge`. `timeseries`, `table`, `text`,
  and `row` are excluded (their value count is runtime/interpretation dependent).
- Value count is `1` for a single reduced scalar; a multi-value scalar
  (`reduceOptions.values = true`) counts its non-hidden targets.
- Scalar density `rho(surface) = Σ values / Σ (gridPos.w × gridPos.h)` over the
  scalar panels of the surface.
- First screen = root, non-row scalar panels with `gridPos.y < FIRST_WINDOW_Y`.
- For every additional panel group (a `row`) with ≥1 scalar panel:
  `rho(group) > rho(first_screen)` of the same dashboard. Deep evidence groups
  MUST pack scalars more tightly than the prominent answer-first verdicts; a large
  single-value stat buried in a drilldown is the anti-pattern this catches.
- Groups without scalar panels, and dashboards whose first screen has no scalar
  panel, are exempt (N/A). Justified exceptions use the governed `scalar_density`
  allowlist (`owner + rationale + retire_when`).
- Complementary to `DASH-DENSITY-001`: that measures data-vs-chrome area; this
  measures values-per-area for scalars. A `24×6` stat showing one `UNKNOWN` is
  "100% data" under `DASH-DENSITY-001` yet very sparse here (`ρ ≈ 0.007`).
- Enforcement is opt-in per UID via `scalar_density_enforced_uids`
  (`layout-budgets.yaml`); a dashboard is enrolled only after its scalar groups
  out-densify its first screen. Baseline survey 2026-08-14: `1. Trust` groups
  `902/901/903/904` were all below the first screen and await remediation.

## 6. P2 — consistency and maintainability

| ID | Requirement |
| --- | --- |
| `DASH-META-001` | UID, title, tags, timezone, refresh, default range, schema metadata, inventory, and panel docs MUST remain synchronized. |
| `DASH-COPY-001` | Panels MUST have actionable titles, evidence-window wording where applicable, and descriptions that explain meaning and empty-state behavior. |
| `DASH-QUERY-001` | Exact and near-duplicate PromQL MUST be consolidated or explicitly justified by role. |
| `DASH-PERF-001` | First-load query, expression-length, HTTP, refresh, panel-count, and navigation budgets MUST not regress. |
| `DASH-RENDER-001` | Release evidence MUST distinguish healthy, valid-empty, telemetry-absent, explicit-error, incomplete, loading, and blank terminal states. |
| `DASH-META-002` | Panel `id`s MUST be unique within a dashboard and the root `id` MUST be `null` (provisioning-safe import; dataLink/repeat/row-expansion integrity). |
| `DASH-LAYOUT-002` | Every panel `gridPos` MUST stay inside the 24-column grid with positive extents (`x,y >= 0`, `w,h >= 1`, `x + w <= 24`). |
| `DASH-LINK-001` | Every link URL MUST be root-relative, a canonical `github.com/SatoryKono/BioactivityDataAcquisition` URL, a `data:text/plain,` copy-handoff, or the documented local Prometheus (`http://localhost:9090/`) exception. |
| `DASH-LINK-002` | Every internal `/d/<uid>` handoff MUST resolve to a shipped dashboard uid; dangling or removed-dashboard links are forbidden. |
| `DASH-VIZ-001` | `options.reduceOptions.calcs`, when present, MUST be a non-empty list of deterministic reducers (`lastNotNull`, `last`, `min`/`max`/`mean`/`sum`, …). |
| `DASH-VIZ-002` | `panel.type` MUST be an allowlisted modern plugin type; legacy `graph` and unknown/typo plugin types are forbidden. |
| `DASH-PERF-002` | `maxDataPoints`, when set on a panel, MUST be a positive integer within `[1, 5000]`. |
| `DASH-COPY-002` | Verdict severity cards MUST carry a non-empty `description` and explicit value `mappings` (state encoding; no bare numbers). |
| `DASH-COPY-008` | Authored HTML on enrolled dashboards MUST use the five inline copy roles in design-system §9.1: numbered bold dashboard names, italic panel titles, CAPS status/scope without bold, `<code>` 16px field tokens, regular 16px body. Navigation-bus chips are exempt. |
| `DASH-TIME-001` | Operator-facing date/time MUST render as `YYYY-MM-DD HH:mm`. Grafana custom units MUST be `time:YYYY-MM-DD HH:mm` (`mm` is minutes; `MM` is months and is forbidden). Run Explorer Started uses `time:YYYY-MM-DD HH:mm [UTC]Z` to show the full date and numeric UTC offset in browser time. Run Explorer Details preserves the source timestamp in ISO 8601 UTC, including fractional seconds when present. Run Overview uses the same offset unit for Read at, Saved at, and the Native processing-age evaluation clock. HTTP ISO timestamp strings MUST use `convertFieldType` to `time` before either unit. Compose `GF_DATE_FORMATS_*` retains the full-year pattern. |
| `DASH-TIME-002` | The root `timezone` MUST be identical across all five shipped dashboards and MUST be `"browser"`. One fleet-wide zone keeps the same relative range (`now-12h → now`) comparable across dashboards without a manual offset; a per-dashboard zone is forbidden. |
| `DASH-TITLE-001` | No panel title may appear on two shipped dashboards. A surface rendered on several boards MUST be renamed per board: the owner keeps the plain name, a mirror adds an aspect word or an owner qualifier (`· <owner dashboard>`), as defined in design-system §3.3. |
| `DASH-LINK-003` | Every cross-dashboard link that addresses a dashboard root (a `/d/<uid>/<slug>` URL without a `viewPanel` drilldown) MUST carry the canonical label of its addressee published in `navigation-links.yaml`, and each addressee MUST have exactly one such label across the fleet. The navigation bus (`panel 1000`) uses the short visible labels `Runs`, `Overview`, `Replay`, `Quality` and `Incidents`; the Incident cross-domain handoff strip (`panel 2542`) keeps the numbered portfolio titles; a self-addressed row action and a `viewPanel=` drilldown are out of scope. |
| `DASH-CTA-001` | Every answer panel (§7.1) MUST expose a visible next step as a panel-level link. Grafana renders one panel-level link next to the panel title as an always-visible external-link icon whose accessible name is the link label, so the next step is visible without hovering a value or opening the panel. The label MUST be the canonical vocabulary label of the addressee. A persistently visible text label belongs to the text-panel Actions zone and is not required here. |
| `DASH-CTA-002` | No shipped content panel MUST carry a description longer than `action-affordances.yaml:description_budget_chars` without a visible link. A panel whose next step is intentionally text-only MUST be listed in `allowlists.long_description_without_link` with `owner`, `rationale` and `retire_when`. A collapsed row header is not a content panel: its description names what the operator gets by expanding the row. |
| `DASH-CTA-003` | A panel that carries a contracted next step MUST keep exactly one panel-level link. Grafana collapses several panel-level links into a menu, where every label disappears behind a click and the next step stops being visible. |
| `DASH-LIST-001` | Every list that can hold more rows than it shows MUST disclose the cut: a visible row counter (`options.footer.countRows` with `options.footer.show`), an enabled pagination, or an explicit link or title that states the truncation. The disclosure is declared per panel in `action-affordances.yaml:list_completeness`; a bounded table nested in a row is checked like a root panel. |
| `DASH-LIST-002` | A table footer that shows a row counter MUST declare its reducer (`options.footer.reducer`). Grafana 12.2.5 migrates the legacy footer in `migrateFooterV2`, which reads `oldFooter.reducer` and dereferences `reducers[0]` without a guard, so a footer without a reducer makes the panel migration raise a `TypeError`. |

`DASH-TIME-002` supersedes the earlier `bioetl-incident-v1 = "utc"` exception
(#14113 / #14153). That decision left the most loaded dashboard as the only one
reading a different zone, so "last 12 hours" on Incident and on Overview covered
the same absolute interval under different hour labels. The dashboard zone is a
presentation choice, while UTC-native log and alert payloads keep their own unit
in the field values. A field-level format such as `time:YYYY-MM-DD HH:mm [UTC]Z`
stays explicit and is not a dashboard zone.

`DASH-TITLE-001` and `DASH-LINK-003` close the fleet-wide name collisions found
in the 2026-12-14 design audit (#14306). Six panel titles shipped on two
dashboards each, and one addressee was named five ways (`1. Run Explorer`,
`Open Run Explorer`, `Open run in Run Explorer`, `Choose a run in Run Explorer`,
`Browse all pipelines`). A panel title is now a fleet-wide identifier, and every
dashboard addressee has exactly one canonical signature: `Open <dashboard
name>`. The numbered portfolio titles stay reserved for the navigation
surfaces, and the retired `Open Control Plane` naming of the Replay Readiness
board is forbidden.

### 6.1 Geometry & purpose regression locks (added 2026-08-14)

Derived from the geometry-grounded proposal
`reports/quality/dashboard-design-fill-requirements-proposal-2026-08-14.md`. `Status` is
`enforced` (a shipped test asserts it), `pending` (needs a listed prerequisite), or
`blocked` (needs render calibration or a layout change).

| ID | Requirement | Status |
| --- | --- | --- |
| `DASH-LAYOUT-003` | Every `type:"row"` header MUST have `gridPos.h == 1`. | enforced |
| `DASH-LAYOUT-004` | Root data-bearing panels MUST meet a type-aware minimum `gridPos.h`: `table >= 5`; `timeseries`/`heatmap`/`state-timeline >= 5`; `stat`/`gauge`/`bargauge >= 3` (verdict cards SHOULD be `>= 4`); `text >= 2`. Nested children inside additional panel groups use the same floors except `table >= 4` (compact forensic tables). Exceptions live in the governed min-height allowlist. | enforced |
| `DASH-FIT-001` | First-window root **non-row** panels (`y < FIRST_WINDOW_Y`) MUST have `max(y+h) <= VIEWPORT_ROWS` (`16`, calibrated to the 1366×768 first-viewport / kiosk=tv chrome using Grafana stride 38px). Saved evidence MAY remain in root panels below the fold; canonical answers MUST remain first-window under DASH-FIT-003. Collapsed row headers MAY sit on or below the fold. | enforced |
| `DASH-FIT-002` | No always-visible root panel may straddle the fold: `y < FIRST_WINDOW_Y < y+h` is forbidden unless governed-allowlisted. | enforced |
| `DASH-FIT-003` | The per-dashboard canonical answer panel (§7.1) MUST be a root, non-nested panel with `gridPos.y < FIRST_WINDOW_Y` on every dashboard. | enforced |
| `DASH-FIT-004` | Every root non-row panel with `gridPos.y < FIRST_WINDOW_Y` MUST have a recorded first-window containment result. First-window `text`, `stat`, and summary-table panels MUST fail closed when `scrollHeight > clientHeight` or `scrollWidth > clientWidth`, with only the documented browser-rounding tolerance. No first-window overflow exception may be added merely to preserve a failing layout. Horizontal scrolling is allowed only for explicitly named below-fold explorer panels. | enforced |
| `DASH-FIT-005` | Every first-window `table` MUST declare a bounded first-screen row cap in `layout-budgets.yaml` and enforce that cap in the shipped JSON (`topk`, HTTP `limit`, or a deterministic Grafana filter/limit). Full evidence stays below the fold. | enforced |
| `DASH-COPY-003` | Every non-row, non-`text`, non-shell content-panel title MUST start with a canonical action verb (design-system §3.1); parsing is colon-tolerant. | enforced |
| `DASH-COPY-004` | First-window `Monitor*` panels MUST NOT use `$__range` (`Inspect + $__range` forensic panels remain allowed; `$__interval`/fixed windows are not range). | enforced |
| `DASH-COPY-005` | Non-row content-panel titles MUST be unique within a dashboard and MUST NOT be generic placeholders. | enforced |
| `DASH-COPY-006` | First-window verdict cards (background `stat` whose mappings encode `OK` plus `WARN`/`CRIT`) MUST state `OK`/`WARN`/`CRIT`/`UNKNOWN` in the description. The shipped Replay Readiness answer `9422` MUST also state `INCOMPLETE`. `layout-budgets.yaml` `trust_gate_panels` is empty; retired boards `1. Trust` / `3. Pipeline Diagnostics` and Incident CURRENT card `9401` are not trust gates. Presence/coverage gates without that palette are out of scope. | enforced |
| `DASH-COPY-007` | Data-typed panels MUST expose at least one valid effective source for the active mode defined in §2. | enforced |
| `DASH-PERF-003` | The answer fold (`FIRST_WINDOW_Y=16`) and the first-load budget window (`FIRST_LOAD_Y_MAX=28`) MUST stay distinct, named constants. | enforced |
| `DASH-DENSITY-002` | Every additional panel group with ≥1 scalar panel MUST have scalar density (values / `w×h`, `stat`/`gauge`/`bargauge` only) greater than the dashboard's first-screen scalar density (§5.4). | enforced (all 5 uids in scalar_density_enforced_uids) |
| `DASH-IA-001` | A collapsed row MUST NOT hide more child panels than `layout-budgets.yaml:ia_budget.max_children_per_row` and MUST NOT expand beyond `ia_budget.max_expanded_row_height` grid rows. A row that groups panels by operator question keeps the expansion cost of one theme instead of the whole fleet. Exceptions live in the governed `ia_row_children` / `ia_row_height` allowlists. | enforced |

Named constants and governed exception allowlists (`owner + rationale + retire_when`)
live in [`layout-budgets.yaml`](../03-guides/dashboards/contracts/layout-budgets.yaml)
and are loaded by `tests/integration/_dashboard_layout_budgets.py`.

### 6.2 Cross-board design coherence (added 2026-12-15)

The gates above inspect one panel in isolation. The invariants below compare
the five shipped boards with each other, so a divergence between boards cannot
hide behind a single-board gate. The contract is
[`design-consistency.yaml`](../03-guides/dashboards/contracts/design-consistency.yaml),
loaded by `tests/integration/_dashboard_design_consistency.py`, and asserted by
`tests/integration/test_dashboard_design_consistency.py` against both the
canonical and the adaptive profile.

| ID | Requirement |
| --- | --- |
| `DASH-DC-001` | A state color MUST be expressed only as a named Grafana theme token. A hex literal is frozen to one theme and never follows a theme switch. |
| `DASH-DC-002` | A verdict card MUST declare its complete state scale; a missing state leaves the operator without a value for that verdict. |
| `DASH-DC-003` | The root `timezone` MUST be identical across the five shipped dashboards, so the same relative range is comparable between boards without a manual offset. |
| `DASH-DC-004` | A panel title MUST be owned by exactly one board of the fleet; two boards MUST NOT publish the same name for two different surfaces. |
| `DASH-DC-005` | One link destination MUST carry one canonical label inside a board. The destination identity is the target board, the drilldown panel and the link URL, so two links that reach the same panel with a different variable scope stay two distinct actions. A board-root link that addresses its own board is a row action, not navigation. The navigation bus (`panel 1000`) uses the short visible labels; the Incident handoff strip (`panel 2542`) keeps the numbered portfolio titles. |
| `DASH-DC-006` | The first window MUST NOT contain an unfilled cell band; an empty cell reads as a missing panel. Both shipped layout profiles must fill all 24 columns within the first window. |
| `DASH-DC-007` | A collapsed row MUST stay inside the information-architecture budget of child panels and expanded height (`layout-budgets.yaml:ia_budget`). |
| `DASH-DC-008` | An answer panel MUST expose a visible next step; the operator MUST NOT have to read a hover-only description to learn what to do. |

Exceptions live in the governed allowlists of the coherence contract
(`owner + rationale + retire_when`).

## 7. Per-dashboard responsibility

| UID | Required answer |
| --- | --- |
| `bioetl-control-plane-v1` | Can the selected run be exactly replayed from saved inputs? |
| `bioetl-overview-v2` | What is the saved assessment, runtime/domain status, identity, and provider evidence of the selected Run ID? |
| `bioetl-dq-v2` | What is the DQ assessment of the selected Run ID? |
| `bioetl-incident-v1` | What is the highest-confidence active suspect, and which current/global runtime, provider, or control-plane evidence explains it? |
| `bioetl-run-explorer-v1` | Which pipelines ran most recently, and where are their reports? |

### 7.1 Canonical answer-panel map (`DASH-FIT-003` input)

The §7 answers map to these root first-window panels. Panel ids **and** titles
are locked by `DASH-FIT-003` against the shipped JSON and
[`layout-budgets.yaml`](../03-guides/dashboards/contracts/layout-budgets.yaml)
`answer_panels` (three-way parity; F-11 locks `9603` / `9002` / `3010`).

| UID | Answer panel (title / id) | Notes |
| --- | --- | --- |
| `bioetl-control-plane-v1` | `Review Exact Replay Readiness` (`9422`) | exact-run readiness from saved inputs; CURRENT `9401` is not this answer |
| `bioetl-overview-v2` | `Review Selected Run Status` (`9603`) + `Review Run Domains` (`9002`) | Saved HTTP evidence for the selected Run ID. Provider evidence/check remains available at `9480` / `9481`. |
| `bioetl-dq-v2` | `Review Selected Run Quality` (`9406`) | Show the saved Data Quality domain verdict and reason separately from the aggregate Run verdict, Processing and Trust for the same Run ID. |
| `bioetl-incident-v1` | `Inspect Ranked Suspects` (`2010`) | highest-confidence suspect matrix |
| `bioetl-run-explorer-v1` | `Inspect Recent Runs (last 20) · independent of time range` (`3010`) | Browse/select the exact run via picker `3010` only. Identity and processed records are on destination dashboards, not this UID. |

## 8. Verification contract

Coverage matrix (named pytest nodeids / QA `--check` / manual prompt) lives in
[requirement-test-coverage.yaml](../03-guides/dashboards/contracts/requirement-test-coverage.yaml).
Canonical 9204 module: `tests/integration/test_dashboard_requirement_coverage.py`.
Allowlist/operator-question contract: [requirement-gates.yaml](../03-guides/dashboards/contracts/requirement-gates.yaml)
+ `tests/integration/test_dashboard_requirement_gates.py`.


| Requirement | Executable evidence |
| --- | --- |
| Density, typography, and fill policy | `tests/integration/test_dashboard_presentation_requirements.py` + profile-aware extractor `scripts/engineering/qa/dashboard_data_bearing.py` + `tests/integration/test_dashboard_data_bearing_profiles.py` / `tests/unit/scripts/qa/test_dashboard_data_bearing.py` |
| Computed title/body font floors | `scripts/ops/observability/grafana/rerender_grafana_screenshots.cjs` plus `check_grafana_dashboard_audit_preflight.py` and their unit tests |
| State/threshold palette | `python -m scripts.engineering.qa check-dashboard-visual-semantics` |
| Color mechanism and reachable steps (`DASH-COLOR-002`) | `python -m scripts.engineering.qa check-dashboard-visual-semantics` + `tests/integration/test_dashboard_visual_semantics.py` |
| Inventory and metadata | `python -m scripts.engineering.qa report-dashboard-inventory --check --json --all-profiles` |
| Query scope and duplication | `report-dashboard-promql-scope --check`; `report-dashboard-query-duplicates --check` |
| Performance | `python -m scripts.engineering.qa check-dashboard-performance-budgets` |
| Full release render | `python -m scripts.ops run-grafana-audit-cycle` on the supported monitoring host |
| Soft Prometheus-only fallback (`DASH-STATE-005`) | `tests/integration/test_grafana_dashboard_provisioning.py` + `tests/integration/test_grafana_datasource_provisioning.py` |
| Structural & integrity invariants (`DASH-DATA-003/004`, `DASH-SEC-001`, `DASH-STATE-003`, `DASH-META-002`, `DASH-LAYOUT-002`, `DASH-LINK-001/002`, `DASH-VIZ-001/002`, `DASH-PERF-002`, `DASH-COPY-002`) | `tests/integration/test_dashboard_structural_invariants.py` |
| Geometry & purpose regression locks (`DASH-LAYOUT-003/004`, `DASH-FIT-001/002/003/004/005`, `DASH-COPY-003/004/005/006/007`, `DASH-PERF-003`) | `tests/integration/test_dashboard_geometry_and_purpose_contracts.py` + `tests/integration/test_dashboard_first_window_containment.py` + [`layout-budgets.yaml`](../03-guides/dashboards/contracts/layout-budgets.yaml) |
| Operator readability (`DASH-COPY-008`, `DASH-TIME-001`, static `DASH-FIT-004`) | `tests/integration/test_dashboard_operator_readability.py` — required on every `grafana/dashboards/**` change |
| Fleet-wide panel title uniqueness (`DASH-TITLE-001`) | `tests/integration/test_dashboard_panel_titles.py` |
| Canonical dashboard link labels (`DASH-LINK-003`) | `tests/integration/test_dashboard_critical_panels_have_actionable_links.py` + `tests/integration/test_dashboard_cross_scope_titles.py` |
| First-window no-scroll (`DASH-FIT-004` all first-window panels) | `tests/integration/test_dashboard_first_window_noscroll.py` — required on every code, test, or documentation change (workflow `dashboard-first-window-noscroll.yml` is not path-filtered; also Tests semantic gate + pre-push) |
| Scalar information density (`DASH-DENSITY-002`, §5.4) | `python -m scripts.engineering.qa report-dashboard-scalar-density --check` (survey/gate) + `tests/unit/scripts/qa/test_report_dashboard_scalar_density.py` (pure) + enforced-scope gate in `tests/integration/test_dashboard_geometry_and_purpose_contracts.py` |
| Incomplete DASH-* static coverage (`DASH-ARCH-001`, `DASH-DATA-001`, `DASH-STATE-001/002/004`, `DASH-ZERO-001`, `DASH-FIRST-001/002`, `DASH-ACTION-001`, `DASH-COPY-001`, Infinity `parser: backend`) | `tests/integration/test_dashboard_requirement_coverage.py` + [`requirement-coverage.yaml`](../03-guides/dashboards/contracts/requirement-coverage.yaml) + [`synthetic-zero-policy.yaml`](../03-guides/dashboards/contracts/synthetic-zero-policy.yaml) |

Static tests prove repository structure. They do not replace live datasource,
render, or human usability evidence.
