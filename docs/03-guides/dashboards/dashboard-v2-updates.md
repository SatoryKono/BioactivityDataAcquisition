______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-31'

______________________________________________________________________

## Пропуски в измерениях задержки стадий, #15449

В обоих профилях подсказка Monitor Worst Stage Lag (237) объясняет,
какое 15-минутное окно попадает на карточку и где проверить пропуски.
Переход Inspect Stage Lag открывает график 9105 с теми же фильтрами.
Формула, пороги и способ выбора значения сохранены.

## Время подсчёта блокировок, #15438 и #15449

Подсказка Monitor Active Blocker Count (16) указывает время оценки сигналов.
Окно наблюдения определяет каждое правило. Порог CRIT относится к общему
счётчику. Уровень конкретной причины виден в Review Runtime Blockers (9101).
В Native ещё 16 подсказок Incident Workspace теперь однозначно указывают
на конец периода. Область выбора и независимые часы Adaptive сохранены.
Порядок проверки описан в `docs/reports/dashboard-ux-checks/2027-01-01.md`.

## Сравнение стадий в Incident Workspace, #15440 и #15441

В строке Inspect Fleet Stages, Errors & Blockers панель 2460 занимает
девять единиц сетки по высоте. На узком экране это позволяет сопоставить
несколько записей на одной странице. Для сравнения стадий одного
пайплайна проверьте фильтр Pipeline и порядок сортировки по Lag.

## Проверка числа записей в Data Quality, #15449

В таблицах 9403 и 9473 UNKNOWN означает, что для поля нет подтверждённого
числа. В сохранённом отчёте число может присутствовать. Если суммы по этапам
не сходятся, отчёт нельзя использовать для заполнения пробелов в учёте.
Через Open stage details сравните вход и выход этапов. Для того же Run ID
проверьте раздел `reconciliation` в сохранённом отчёте. Пример проверки
описан в `docs/reports/dashboard-ux-checks/2026-12-31.md`.

## Смена запуска в Replay Readiness, #15444

При смене запуска панели 9418, 9422, 9423 и 9408 скрывают предыдущий
вердикт и его основания. Пока загружаются новые данные, возможен
UNKNOWN. В Adaptive карточка 9422 сохраняет собственный индикатор
загрузки. При отсутствии выбора остаётся подсказка SELECT RUN.
Проверка описана в `docs/reports/dashboard-ux-checks/2026-12-30.md`.

## Выбор pipeline в старых ссылках на Incident Workspace, #15449

В ссылках с префиксом workflow_ карточки 9401 и 18940, публикации 9701
и таблица блокировок 242 используют тот же pipeline, что и при прямом
выборе. Для метки pipeline запросы, у которых нет собственной обработки
старых имён, используют скрытый фильтр trb_pipe. Переходы сохраняют
исходный выбор. Контрольные примеры описаны в
`docs/reports/dashboard-ux-checks/2026-12-29.md`.

## Сравнение контрольных точек Replay, #15449

В Compare Checkpoint Anchors (9406) пустая ячейка Current показывает
UNKNOWN, как и Checkpoint. Итог сравнения указан в Result. Критерии
приведены в `docs/reports/dashboard-ux-checks/2026-12-29.md`.

## Диагностика провайдера, #15446

В Incident Workspace раскройте строку 2020 и выберите провайдера в таблице
Inspect Provider Suspects. В колонке provider оставлено место для кнопок
фильтрации и просмотра ячейки. Щелчок по имени или Enter открывает панель
6 для этого провайдера за выбранный период. Сценарии проверки приведены
в `docs/reports/dashboard-ux-checks/2026-12-28.md`.

В таблице Review Runtime Blockers (9101) выберите значение Action для
прямого перехода к диагностике строки. Ссылки на остальные дашборды
доступны в меню колонки severity. При переходе в Run Overview выбранный
пайплайн сохраняется, а Run ID нужно выбрать заново.

## Счётчики Grafana Metrics, #15450

В строке Grafana inventory подписи Dashboards, Users и Playlists помещаются
рядом с таблицей сборки. Version показывает метку версии, Value — значение
информационной метрики. Единица означает присутствие ряда. Для проверки
смешанных версий сравните обе исходные метрики по экземплярам.
Подробности измерений приведены в `docs/reports/dashboard-ux-checks/2026-12-28.md`.

## Детализация блокировок Incident Workspace, #15447

В панели 242 первыми идут Pipeline, Severity и Reason. Signal содержит
признак из вычисляемого условия. Прочерк в отдельной необязательной
ячейке означает отсутствие поля в этой строке. Он не подтверждает отсутствие
блокировок. Полные метки доступны в исходных кадрах инспектора.

## Область подсчёта Replay, #15438

В панели 130 счётчик и покрытие используют один фильтр trb_pipe.
Он удаляет префикс workflow_ у выбранного pipeline и сохраняет All.
Фильтр вычисляется из выбора оператора и не передаётся в URL.
Порядок расчёта прироста по отдельным счётчикам сохранён.

## Контраст статусов, 2026-12-28

Текст PENDING в таблицах глобальных оповещений и DEGRADED в сводке покрытия
и проверке провайдера использует основной цвет текста текущей темы. Названия
состояний, значения и действия по ссылкам сохранены. Данные измерений
приведены в `docs/reports/dashboard-ux-checks/2026-12-28.md`.

## Выбор оснований Replay, 2026-12-28

Обязательные отсутствующие якоря идут первыми, неприменимые — последними.
Полный список доступен через пагинацию и ссылку на отчёт. Карточка Replay
в Selector Shell 1.1.16 отклоняет несогласованные идентификаторы и оценки
для нескольких запусков. При ошибке повторите запрос для выбранного Run ID.

## Переход из строки блокировки, #15446

В панели 9101 поле action_scope передаёт pipeline выбранной строки.
Диапазон сохраняется, выбор отдельного запуска сбрасывается. Обзор
открывается без привязки к панели. В Data Quality дополнительно выбираются
все стадии. Общие многозначные фильтры сохраняют прежнее поведение.

## Каталог запусков и время проверки качества, 2026-12-28

В Run Explorer сохранены 20 последних запусков и итог без пагинации.
В Data Quality время проверки и время сохранения оценки расположены на
отдельных строках со смещением UTC. Колонки сводки качества делят доступную
ширину. Проверки описаны в `docs/reports/dashboard-ux-checks/2026-12-28.md`.

## Выбор запуска и повторная проверка свидетельств, 2026-12-28

При отсутствии выбора таблицы 9403 и 9473 показывают одну строку SELECT RUN.
Если для выбранного запуска нет манифеста, Replay 9408 показывает TELEMETRY
MISSING. Нулевые значения, поля без наблюдений и ошибки источника различаются.

## Покрытие блокировок Replay, 2026-12-28

Панель 130 в Incident Workspace проверяет длительность доступной истории
нового счётчика. При неполном покрытии сохраняется наблюдаемое число событий.
Порядок интерпретации приведён в `docs/reports/dashboard-ux-checks/2026-12-28.md`.

## Развёрнутые ряды Incident Workspace, 2026-12-28

Панели 104 и 2 теперь стоят рядом для сравнения ошибок журнала.
В строках 8809, 8808, 8813 и 8815 выровнены границы панелей.
Порядок разделов, источники и ссылки сохранены.

## Время проверки, подпись состояния и пустая таблица потерь, 2026-12-27

В Data Quality таблица 9473 при отсутствии результата предлагает проверить
Run ID и статус на панели 9406. Она сохраняет общий источник с панелью 9403.

В Run Overview заголовок `Checked` обозначает время вычисления контекста
запроса. Поле `context_checked_at`, часовой пояс и время сохранения отчёта
не изменились. В Incident Workspace подпись области и значение на панели 9401
получили одинаковый кегль 24 px для контраста на цветном фоне.

Проверка описана в `docs/reports/dashboard-ux-checks/2026-12-27.md`.

## Контекст запуска и резервный профиль, 2026-12-26

На панели Run Overview поля времени переносятся при увеличении масштаба.
В Replay Readiness все шесть значений контрольной точки видны на одной странице.
При переходе на `prometheus_only` уведомление показывает причину и состояние Ops HTTP.
Если источник доступен, проверьте установку полного профиля дашбордов.

Результаты проверки записаны в `docs/reports/dashboard-ux-checks/2026-12-26.md`.

## Static design-audit remediation and theme-token parity, 2026-12-21

Retired `allowlists.link_label_addressees` in `design-consistency.yaml` by unifying
Replay Readiness `#9423` (`View replay checks`) and `#9418` (`Open Selected-Run Trust`),
aligned fleet link labels (`Inspect Telemetry Coverage`, `Open saved run report`,
`Open Review Run Identity`, `Open Run Manifest Inspection`), removed the duplicate
runbook panel link from Run Explorer `3010`, switched hardcoded hex colors on
`bioetl-run-explorer-v1` (`3010`) and `bioetl-incident-v1` (`240`, `238`, `9105`, `8806`)
to named Grafana theme tokens, enabled `colorMode=value` on below-fold severity stats
(`205`, `237`, `220`), mapped `-1` to `UNKNOWN` on Overview `9606`, synced audit-prompt
fold `first_window_y=16`, and closed the `DASH-LINK-001` / `DASH-META-001` test gaps.
Static gate evidence is recorded in `docs/reports/dashboard-ux-checks/2026-12-21.md`.

## Visible next steps and list completeness, 2026-12-15

Every answer panel of the shipped fleet exposes a visible next step, and
every bounded list shows its row counter or an explicit truncation
disclosure. The contract `action-affordances.yaml` and the gate evidence are
recorded in `docs/reports/dashboard-ux-checks/2026-12-15.md`.

The review round on the pull request tightened the contract with the Grafana
12.2.5 rendering and migration sources: a contracted panel keeps exactly one
panel-level link, so Grafana renders the label as the accessible name of the
always-visible icon next to the panel title instead of collapsing several
links into a menu (`DASH-CTA-003`); a table footer that shows the row counter
declares its reducer, so the Grafana 12.2.5 footer migration cannot raise a
`TypeError` while the panel loads (`DASH-LIST-002`) — the contract covers every
footer of the fleet, so no shipped panel is left exposed; and bounded lists
nested in a row are checked like root panels.

## Incident diagnostic paths, 2026-12-16

Coverage and the complete global lists now precede alert history, domain
suspects, and saved-run evidence. Each fleet topic opens separately. The runtime
blocker table retains its ten query targets in a dedicated row. The 105-ID
compatibility map and browser trace are recorded with the 16 December UX checks.

## Incident fleet information architecture, 2026-12-15

The collapsed fleet shelf of Incident Workspace is split into three themed
rows (8808/8811/8812) with 24/23/22 child panels, the fleet panel set is
unchanged at 69, and the information-architecture budget is shipped in
`layout-budgets.yaml` as `ia_budget`. The measurement and the gate evidence
are recorded in `docs/reports/dashboard-ux-checks/2026-12-15.md`.

## Cross-board design coherence, 2026-12-15

The five shipped boards are now compared with each other by a machine contract,
`docs/03-guides/dashboards/contracts/design-consistency.yaml`, and the gate
`tests/integration/test_dashboard_design_consistency.py`. Eight invariants
(`DASH-DC-001`…`DASH-DC-008`) cover named state-color tokens, the complete
verdict scale, one fleet timezone, one owner per panel title, one canonical
label per link addressee, an unfilled-free first window, the
information-architecture budget of a collapsed row, and a visible next step
on every answer panel.

Three inherited exceptions stay in the contract allowlist with owner,
rationale and retire_when: the two label duplications on the Replay Readiness
board (panels 9423 and 9418) and the unfilled Overview first-window band
`y=3, x=16..23`. No panel JSON and no performance budget changed.

## Fleet timezone unification, 2026-12-14

All five shipped boards now read one dashboard timezone, `browser`; the
`bioetl-incident-v1 = "utc"` exception from #14113 / #14153 is retired. The
decision, the `DASH-TIME-002` contract and the gate evidence are recorded in
`docs/reports/dashboard-ux-checks/2026-12-14.md`.

## Fleet color mechanism, 2026-12-14

Every state color of the five shipped boards is a named Grafana theme token
again; the hardcoded hex literals, the two unreachable threshold steps and the
single-color replay verdict card are recorded in
`docs/reports/dashboard-ux-checks/2026-12-14.md`.

## Class-lane dashboard contract remediation, 2026-12-11

Timezone, scope-copy, status palette, thresholds and link-dedupe edits for the
five shipped boards are recorded in
`docs/reports/dashboard-ux-checks/2026-12-11.md`.

## Grafana first-window answers, 2026-12-08

The first-window measurements, browser zoom and deployment check are recorded in
`docs/reports/dashboard-ux-checks/2026-12-08.md`.

## Grafana audit fixes, 2026-12-04

The profile geometry, Overview and DQ first-window layout, exact Run ID
selection and Run Explorer capture changes are recorded in the dated UX check
report `docs/reports/dashboard-ux-checks/2026-12-04.md`.

## CI contract corrections — 2026-11-17

Alert completeness, missing-sample semantics, repeatable CURRENT evidence and
scope/time handoffs are covered by the source UX check report
`docs/reports/dashboard-ux-checks/2026-11-17.md` (evidence, not a normative source).
The released host-image snapshot and the adaptive candidate have separate
provenance. Existing acceptance statuses and saved ERROR are unchanged; this
source report does not claim a new browser or runtime acceptance pass.

## Consolidated audit corrections — 2026-11-16

Replay Readiness explicitly requires a Run ID before requesting the shared
selected-status assessment. Its selection state cannot reuse the Overview AUTO
cache and the evidence table shows one selection instruction instead of 44
unrequested anchors. Overview and DQ retain AUTO selection. Missing required
replay evidence remains INSUFFICIENT; saved ERROR verdicts are preserved.

Run Context separates the saved assessment timestamp, HTTP cache freshness and
query evaluation time. Overview distinguishes saved run outcome from current
pipeline health in the first navigation band. Provider Check explains cached
Bronze as NOT PROBED; incomplete contract-exclusion accounting points to the
stage evidence. Explorer descriptions consistently state 20 launches. The saved refresh value
is 1m (60 seconds), matching the Grafana interval list; 60s was not selectable.

Stable UID suffixes and role-specific variables remain unchanged. The shared
status vocabulary documents their separate meanings and the existing cache,
workflow-publication and refresh clocks; it introduces no launch-cadence SLA.
Existing acceptance declarations and LA issue states are unchanged.

## Twenty recent launches in one wide table — 2026-11-16

Run Explorer requests and retains up to 20 recent launches, newest first and
independent of the dashboard time range. The wide adaptive table respects the
disabled pagination option; rows use scrolling when the panel is too short.
The compact summary and its per-run navigation remain available. All status,
scope and exact-run handoff semantics are unchanged.
The background browse snapshot covers 20 rows and also serves smaller unscoped
limits without a second catalog scan. Scoped or larger requests retain their
normal query path; no filter is silently widened to All.

## Workflow failure explanation and FK scope — 2026-11-16

Run Overview uses a smaller paginated FK comparison panel. Recorded failed and
skipped FK steps remain visible even when no comparison counts or snapshots
were produced: Workflow step identifies the step, Result states FAILED or
SKIPPED, and Interpretation retains its recorded error type and message.
Unrecorded scope and counts remain UNKNOWN. The short overall reason reads
Workflow failed; the saved ERROR verdict and evidence revision are unchanged.
Only the exactly bound parent workflow can contribute these details.

## Wide catalog decision fields — 2026-11-16

The optional adaptive Run Explorer wide table exposes Workflow, Duration,
Replay Readiness and Data Quality alongside Pipeline, Run ID, Started and
Overview. Replay Readiness retains its existing contract; it does not assert
that an independent reproduction has succeeded. Missing duration and incomplete
evidence retain the backend values. The compact four-field summary, native
fallback, full Details view, row identity and last-ten-launch scope are unchanged.

All five active dashboards share the ordered navigation header. Its links retain
the selected time range and each target's explicitly allowed context variables.

## Selected-run source and catalog checks — 2026-11-13

Static checks cover dashboard-specific selected-run variables, generated request
fixtures and bounded catalog traversal. Live browser/render acceptance remains
`NOT_RUN`; prior acceptance records retain their original scope.

An explicit Run ID that is missing from the selector catalog retains its requested
pipeline and UUID. Saved-run panels report the missing run; they do not silently
fall back to the latest run from another pipeline. Automatic selection still uses
the resolved identity when available.
Manifest validation preserves a missing-run diagnosis after checking the selected
evidence root; invalid locations and conflicting identities still fail closed.

## Compact Run Explorer catalog — 2026-11-12

The first screen shows Pipeline, Run ID, Started, Overview and Replay Readiness.
Workflow, Provider, Duration, Saved Evidence and Data Quality remain in the
table data inspector. The Run ID menu also retains the hidden columns' passport
and evidence links, using the full identity of that row. The catalog still
contains the last ten launches and preserves the full UUID in its data.

The static width check includes both fixed and minimum widths and retains its
existing 643 px budget; the five visible columns require 565 px. Browser/render
acceptance for this layout remains `NOT_RUN`.

## Run Explorer first-window follow-up — 2026-11-07

The static UX check at `docs/reports/dashboard-ux-checks/2026-11-07.md` records the local first-window and navigation results and the outstanding browser verification.

## Silver accounting and standalone FK scope — 2026-10-06

Run Overview records the synthetic ChEMBL protein-class root as one filtered
Silver record. Batch and streaming results carry the same filtered count,
so lifecycle events exclude the root from valid records without writing it
to quarantine. Confirmed standalone runs display `N/A` for workflow FK scope;
missing workflow evidence continues to display `UNKNOWN`. Panel 9482 is named
`Review Contract Exclusions` to identify the scope of its verdict.
The evidence artifact `docs/reports/dashboard-ux-checks/2026-10-06.md` records the
browser observation and its evidence limitations.

## Retirement route corrections — 2026-10-02

Provider and runtime links resolve to Run Overview and preserve run identity
and time range. Provider alert links target evidence panel 9480. The
validation artifact `docs/reports/dashboard-ux-checks/2026-10-02.md` records
static checks and outstanding full-suite and browser acceptance gaps.

______________________________________________________________________

## Approved five-dashboard cutover — 2026-10-02

ADR-053 records the maintainer-approved current portfolio: Replay Readiness,
Run Overview, Data Quality, Incident Workspace and Run Explorer. Saved provider
checks belong to Overview; fleet/range runtime diagnostics belong to Incident.
Contracts and tests follow these five UIDs without raising layout, readability,
coverage or debt thresholds. Earlier dated entries below describe their original
surfaces and are not current routing requirements.

Static UX evidence and explicit live-render limitations:
2026-10-02 UX check
(`docs/reports/dashboard-ux-checks/2026-10-02.md`).

## UX report artifact requirement

The GR-DB-CORR acceptance report `docs/reports/dashboard-ux-checks/2026-09-21.md`
records observed improvements and remaining verification gaps.

## State and navigation follow-up — 2026-09-14

All seven dashboards now distinguish missing evidence from measured empty
results. The change corrects selected verdicts, Provider handoffs, Trust reason
wrapping, full evidence tables, stage coverage, terminal event age and DQ history.
See `docs/reports/dashboard-ux-checks/2026-09-14.md`
for the browser observations and the limits of this validation pass.

## Run Explorer simplification — 2026-09-13

Run Explorer now contains navigation, a scope banner and the last ten launches
in one table without pagination. Selected Run Details and Browse Workflow Runs
were removed with their nested panels. The banner starts Pipeline on a new line;
incoming run links select a row without targeting a removed panel. Report links
continue to open the exact row's report.

Current UX artifact: `docs/reports/dashboard-ux-checks/2026-09-13.md`.

## Earlier changes

Tables and accounting presentation (#10178, #10179, #10180, #10192, #10183):
selected-run summaries put status, coverage and local timestamps before the
UUID. Recent-run timestamps use reserved widths; workflow runs have direct
report links and a compact selection marker. Provider severity codes use the
same named states in summary and fleet detail. Optional latency uses a stat.
DQ range cards share a two-column grid, height and value font size. Current DQ
reasons distinguish explicit OK from unavailable evidence. Processed-record
counts and percentages are neutral quantities; layer label colors identify
Bronze/Silver/Gold, not quality. Percentages use one to three decimal places
consistently, preserving small exclusions and UNKNOWN denominators.

Для любого PR с изменениями `grafana/dashboards/*.json` change notes MUST
содержать ссылку на UX artifact:
`docs/reports/dashboard-ux-checks/YYYY-MM-DD.md`.

Previous dashboard UX artifact:
`docs/reports/dashboard-ux-checks/2026-09-07.md`. The Overview, Runtime and
Incident follow-up (#10176, #10177, #10181, #10193, #10194) adds readable
routing priorities, a first-screen blocker action, explicit global incident
scope and unverified confidence, complete alert names and neutral telemetry
evidence. Common navigation uses three grid rows on all seven dashboards;
the existing text sizes and query budgets remain unchanged.

Panel 205 now evaluates the
selected window once and preserves absent counters. Incident 2010 combines the
three recorded ranking metrics in one short union so Priority has one numeric
field before sorting. The earlier long raw-query union limitation no longer
applies to these recorded metrics.
(prior: `docs/reports/dashboard-ux-checks/2026-08-17.md`)
(prior: `docs/reports/dashboard-ux-checks/2026-08-11.md`;
visual-audit closeout: sequential expanded-row bands and a compact Incident
alert-state history layout, without query or verdict changes)
(prior: `docs/reports/dashboard-ux-checks/2026-08-05.md`)
(prior: `docs/reports/dashboard-ux-checks/2026-07-30.md`;
threshold-only repair: shipped dashboards now use the canonical gray base
threshold color without changing queries or operator workflows)
(prior: `docs/reports/dashboard-ux-checks/2026-07-28-drmr.md`;
also: `docs/reports/dashboard-ux-checks/2026-07-28.md`; canonical baseline:
`docs/reports/dashboard-ux-checks/2026-05-19.md`)

## First-window containment gate and dense P1 tables (2026-08-17)

- Render evidence now records per-panel first-window containment
  (`clientHeight`/`scrollHeight`/`clientWidth`/`scrollWidth`) and fails closed
  on internal overflow for text, stat, and summary-table panels (`#8896`).
- Provider Health first-screen tables are capped at four worst/deviating rows;
  `9104` ends at row 18 and the fold-straddle allowlist is retired (`#8900`).
- Incident `Inspect Ranked Suspects` keeps domain/signal provenance and an
  outer five-row cap (`#8902`). A single union query exceeds the first-screen
  PromQL length budget, so the bound is `topk(5)` per domain plus a Grafana
  `limit=5`.
- Run Explorer first screen shows the latest four runs and 4-row
  identity/accounting summaries; the last-20 browser and full tables stay in
  Selected Run Details (`#8903`).

## P2 first-window copy compaction (2026-08-17)

- Overview, Trust, Pipeline Diagnostics, and Data Quality first-window text
  panels keep the operator question or primary action and move selection
  procedures, pipeline examples, and coverage caveats into descriptions.
- Overview `Review Domain Status` (`9002`) is now a `topk(4)` deviation-first
  summary; the complete domain matrix is `Review All Domain Status` (`9031`)
  under collapsed Domain Status Tracks.
- Trust `Review Recovery Action` no longer relies on `overflow:hidden`.
- Trust `Review Recovery Action` (`id=906`) omits native Grafana title chrome
  (`bioetlDisplayTitle`) and keeps a one-line 16px rail so `gridPos.h=2`
  does not internally scroll (`DASH-FIT-004`). Caveats stay in the description.
- Trust authored HTML uses inline copy roles: numbered bold dashboard names,
  italic panel titles, CAPS status/scope, `<code>` 16px fields, regular 16px
  body (`design-system.md` §9.1).
- Pipeline Diagnostics no longer treats SCRAPING as proof of delivery health.

## Operator readability gate (2026-08-17)

- Required check on every `grafana/dashboards/**` change:
  `pytest tests/integration/test_dashboard_operator_readability.py`.
- Covers inline copy roles (design-system §9.1), operator clock
  `YYYY-MM-DD HH:MM` (`time:YYYY-MM-DD HH:mm`), and first-window no-scroll
  declarations. Wired in CI Tests and the `check-dashboard-operator-readability`
  pre-push hook.

## Dashboard clock format (2026-08-17)

- Operator-facing date/time on shipped dashboards is `YYYY-MM-DD HH:mm`
  (Grafana custom unit `time:YYYY-MM-DD HH:mm`; `mm` is minutes).
- Run Explorer `Completed` columns convert ISO `completed_at` strings to
  a time field, then apply that unit. DQ `Inspect Latest Successful Data`
  uses the same unit. Grafana `GF_DATE_FORMATS_*` in
  `docker-compose.monitoring.yml` applies the same pattern to the time
  picker and timeseries axes.
- Do not use `dateTimeAsIso` (ISO-8601 with `T` and offset) on operator
  panels.

## Run Explorer timestamps (2026-08-25)

- `Inspect Recent Runs` formats `started_at` / Started and `completed_at` /
  Completed with the canonical dashboard clock unit above.
- Pipeline index items also show `workflow_run_id` as Workflow run.

## Run Explorer Completed timestamp format (2026-08-05)

- `Inspect Recent Runs` formats `completed_at` / `Completed` with the
  canonical dashboard clock unit above.
- The BioETL Ops HTTP query, field value, run-selection flow, navigation, and
  empty-state semantics are unchanged.

## Selected-range description sync (2026-07-30)

- Control-plane panels backed by `$__range` now identify the selected range in
  their operator-facing descriptions.
- DQ freshness and provider status/matrix descriptions use the shared
  `TELEMETRY MISSING` fail-closed language.
- Navigation descriptions use the shared sanitizer/accessibility and
  cross-scope handoff contract across all shipped dashboards.
- Global-scope and telemetry-absence caveats remain explicit.
- PromQL, layout, navigation, variables, and thresholds are unchanged.

## DRM residual migration (2026-07-28, epic #6844)

- Metrics Evidence replaces SCRAPING jargon on Runtime trust gate.
- DQ Now vs Range lanes no longer peer-compete on first path.
- Incident: Active Suspects by domain; Current Alerts + Alert State History (range).
- Run Explorer: pipeline-run-reports list + pipeline-run-report funnel/reasons/artifacts.
- Recording rules: retired `action_target=silver_reject_explorer` → `data_quality`.
- UX freshness gate: calendar today/yesterday (no frozen 2026-05-19 policy date).


Version: 1.0.2
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Last verified: '2026-05-19'

______________________________________________________________________

# Dashboard v2 Updates (Shipped Surface 2026-05-19)

> **Removed 2026-07-23:** Silver Reject Explorer dashboard, Loki/Tempo Explore adjuncts, Quarantine Explorer datasource (replaced by BioETL Ops HTTP on :8000).
> Use CLI ioetl quarantine inspect for record-level forensics. See [monitoring-surface-reduction](../../05-operations/runbooks/monitoring-surface-reduction-2026-07-23.md).



Источник истины: `grafana/dashboards/bioetl-*.json`

Этот changelog описывает **текущий shipped contract**, а не historical patch
notes. Если prose ниже расходится с JSON, править нужно prose, потому что JSON
остаётся SSOT.

## Dashboard System 2.0 (2026-07-28, epic #6800)

- Operator UX foundation: `operator-ux-v2.md`, `verdict-ontology.md`, `migration-map-v2.md`.
- First-screen evidence density on primary five boards; shared context shell retained.
- Adjunct workspaces: `bioetl-incident-v1`, `bioetl-run-explorer-v1` (portfolio = 7).
- Metrics Evidence remains the scrape/metrics-trust gate title (operator wording in description).
- First Action panels remain the primary CTA surface across boards.
- Provider causes use existing `bioetl_provider_current_cause` recording rules.

## Phase-2 residual (2026-07-28, epic #6828)

- SSOT: `dashboard-system-2.0-phase2-residual.md` (greenfield Unified Plan not executable).
- Visualization: color-background status tables; dual-row nav 0–4 / 5–6.
- Incident: domain-separated suspect tables (Runtime / Provider / DQ).
- Run Explorer: HTTP narrative + ≤4 next actions; nav owns board hops.
- Empty-state / CTA chrome standardized across boards.
- Usability re-measure: `reports/observability/usability-baseline.md` post-Phase-2 section.

## Проверенные дашборды

- `bioetl-control-plane-v1` (1. Trust)
- `bioetl-overview-v2` (2. Overview)
- `bioetl-runtime` (3. Pipeline Diagnostics)
- `bioetl-provider-health-v2` (4. Provider Health)
- `bioetl-dq-v2` (5. Data Quality)
- `bioetl-incident-v1` (6. Incident Workspace)
- `bioetl-run-explorer-v1` (Run Explorer)

**Retired (not shipped JSON):** `bioetl-workflow-overview`, `bioetl-alerts-slo`,
`bioetl-silver-reject-explorer` — use Runtime workflow band, Overview Alert/SLO
row, and CLI `bioetl quarantine inspect` respectively.

## Current shipped baseline

- All **7** shipped dashboards use `refresh: 1m` and typically
  `time.from=now-12h` (see live JSON for exact time defaults).
- Shared context shell on all 7: `$workflow`, `$pipeline`, `$run_type`,
  `$run_id`.
- `$workflow` is single-select with Include All on all shipped boards.
- `$pipeline` is single-select; `bioetl-overview-v2` intentionally defaults to
  `All`; other boards fail-close to `unknown`.
- `$run_type` is multi-select with Include All (Overview default `All`; others
  default `backfill`).
- `$run_id` is HTTP-backed identity context via
  `/ops/control-plane/filter-options`; not a Prometheus label.
- Role extensions: `$stage` (Runtime; default All), `$provider` (Provider
  Health, Incident; default unknown), hidden `$pipeline_context`/`$adapter`
  (Provider Health), hidden `$provider_hint` (Runtime).
- Forensic reject narrowing is **CLI** (`bioetl quarantine inspect`), not a
  Grafana board.

## Navigation contract now in force

- Canonical top-level bus is text navigation panel `id=1000` with links
  `0..6` only (Trust → Run Explorer).
- Dashboard-to-dashboard links use `includeVars=false` and pass only
  allowlisted `var-*` target scope.
- Same-tab navigation remains required for shipped dashboard handoff.
- **Do not** reintroduce bus adjuncts `Silver Reject Explorer`, `Explore Logs`,
  or `Explore Traces` on the default shipping surface (Loki/Tempo/Explorer
  removed 2026-07-23).
- The current dashboard remains visible as a disabled theme-safe item; the bus
  preserves contrast in dark/light themes.

## First-screen / panel-title updates

- `bioetl-overview-v2` canonical CTA panel title = `First Action`
  (`id=215`).
- ~~`bioetl-workflow-overview`~~ (**retired**): historically used `First Action`
  (`id=9`) as first-screen handoff CTA.
- Workflow selected-range evidence lives on `bioetl-runtime` workflow band:
  `Track Failed Workflow Runs`, `Track Failed Workflow Steps` (PromQL must not
  mask absence with `or vector(0)`).
- `bioetl-runtime` keeps `Metrics Evidence` as a first-screen datasource
  trust marker and now reserves readable dashboard width for that panel.
  `Status` / `Runtime Status` are trust-gated by this marker, and compact
  selected-range zero cards render as neutral evidence instead of green
  verdicts when scrape/rule health is degraded.
- `bioetl-control-plane-v1` keeps first-screen trust evidence dashboard-first:
  replay safety, checkpoint freshness, manifest/ledger integrity, telemetry
  missing, and `Review First Recovery Action` (next-step rail; id=906).

## Current key surfaces

- `bioetl-overview-v2`: `id=99`, `214`, `215`, `9300`, `9301`,
  `9002..9007`, `9013`, `9018..9021`
- `bioetl-control-plane-v1`: `id=891..894`, `906`, `907`, `908`, `130`,
  `9400..9407`
- `bioetl-runtime`: `id=9400..9403`, `9991`, `9100..9102`, `16`, `205`,
  `220`, `237`, `242`, `250..258`
- `bioetl-dq-v2`: `id=9400..9403`, `9100..9103`, `1`, `121`, `153..155`
- `bioetl-provider-health-v2`: `id=9400..9403`, `9002`, `9100..9103`,
  `1`, `2`, `7`, `31`, `32`, `102`, `104..114`
- `bioetl-incident-v1`: triage panels under shared shell + `$provider`
- `bioetl-run-explorer-v1`: Inspect Recent Runs + canonical ID/Processed hub
- ~~`bioetl-workflow-overview`~~ (**retired** — historical panel ids only)

## 2026-05-19 remediation set

1. Formalized the `bioetl-control-plane-v1` navigation exception in active
   operator docs and removed the universal-doc claim that every `id=1000`
   must expose direct Explore adjunct links.
2. Synced selector docs to the shipped `$workflow` contract:
   single-select with Include All across primary dashboards.
3. Promoted workflow CTA naming from stale `Next Diagnostic Surface` mirrors to
   shipped `First Action`.
4. Updated panel-title/checklist/requirements/test-proposal mirrors to the
   current shipped workflow and overview titles.
5. Widened `bioetl-runtime` first-screen `Metrics Evidence` panel so the
   trust marker remains readable above fold.
6. Made Runtime status trust-gated by `Metrics Evidence` and neutralized
   compact selected-range zero cards so scrape/rule gaps visually outrank `0`
   evidence.
7. Converted `Workflow Run Outcomes / Range` from a colored bar gauge to a
   compact neutral `stat` for selected-range empty evidence.
8. Added fresh UX evidence and CI guards for active dashboard-doc drift.

## Validation pointers

- JSON SSOT: `grafana/dashboards/*.json`
- Navigation contract: `docs/03-guides/dashboards/contracts/navigation-links.yaml`
- Selector contract: `docs/03-guides/dashboards/contracts/selector-contracts.yaml`
- Active operator docs:
  - `docs/03-guides/dashboards/README.md`
  - `docs/03-guides/dashboards/dashboard-v2-usage.md`
  - `docs/03-guides/dashboards/variable-reference.md`
  - `docs/05-operations/01-monitoring-guide.md`
  - `grafana/README.md`

## 2026-09-16 — persisted Selected Run

Six domains use saved exact-run evidence; CURRENT remains separate. See the
UX check `docs/reports/dashboard-ux-checks/2026-09-16.md` for observed checks
and open boundaries.

## CURRENT scope explanation — 2026-09-25

Overview and Incident Workspace identify one worst workflow and domain beside
the CURRENT verdict. Run ID does not filter this card; the selected-run tables
remain persisted historical evidence. A workflow-wide failure can affect its
planned pipeline scope even when that step was skipped, and must not be read as
a failure of the selected pipeline run. Tied worst domains may exist.

Click the card to inspect the responsible workflow and gateway publication time.
The metric does not expose the exception message: Reason unavailable is honest,
and the stored workflow/pipeline reports provide the detailed failure. Critical
workflow actions rank above DQ warnings and route to current workflow evidence.

Validation receipt: `docs/reports/dashboard-ux-checks/2026-09-25.md`.

## Global alert pipeline labels

The compact and full Incident Workspace alert tables use English presentation
labels: N/A — Docker infrastructure for BioETLDockerRuntimeProbeMissing without
a pipeline label, and Not provided for other missing pipeline attributes. Real
pipeline labels, severity and FIRING/PENDING states are preserved. Alert names
link to the Docker stability runbook for that alert and the incident response
runbook otherwise; pipeline presentation labels are not navigation filters.

Live Prometheus query verified Docker, generic missing-pipeline, and real-pipeline
rows. Required readability/no-scroll checks passed. The broader state-followup
test has an unrelated Overview idempotence failure.

## Provider attribution in global alerts

Missing alert providers are enriched from positive bioetl_workflow_pipeline_expected
series only when exactly one distinct provider exists for the pipeline. Explicit
alert providers take precedence. Ambiguous or absent mappings remain Not provided.
The Docker runtime probe without a pipeline/provider uses N/A — Infrastructure.
Provider identifiers remain unchanged; chembl is displayed as ChEMBL.

Promtool verified five cases: explicit provider, unique mapping, missing mapping,
ambiguous mapping and infrastructure. The live query preserved all seven alert
rows and their severity/state. Required readability/no-scroll checks: 19 passed.


## Runtime completeness and monitoring quality

Pipeline Diagnostics separates pipeline evidence completeness from monitoring
quality. Historical rule failures or missed evaluations no longer force a
complete pipeline to INCOMPLETE for the remainder of the ten-minute window.
Monitor Coverage exposes these warnings as Monitoring quality (10m): DEGRADED.
Missing stage evidence, invalid/missing publication and missing pipeline metrics
still fail closed. Endpoint SCRAPING and 100% stage presence do not prove freshness.

Regression coverage includes a recovered scheduling miss with complete stage
signals: monitoring remains degraded while pipeline status is OK. Live Prometheus
confirmed chembl_target/backfill status 0 with monitoring gap 1 after rule reload.
Rule syntax validation passed (234 rules); 63 rules-config/readability/no-scroll
checks passed. Broader metric semantics: 57 passed, one unrelated Provider Health
copy-contract failure. Full promtool has two existing provider-fixture failures
caused by additional generated infrastructure-alert rows.

Final targeted promtool runtime/recovered-rule suite: SUCCESS. Live browser
confirmed Pipeline Status OK, stage coverage 100%, and separate orange DEGRADED
monitoring quality, with all four coverage values visible without panel scrolling.
Runtime mirrors and src/bioetl were not modified; full repository tests were not run.


## 2026-11-09 — runtime access and audit correctness

Private report/checkpoint readers now follow the non-root host writer identity under the managed POSIX runtime. Dashboard empty-state, date and table readability fixes are covered by the UX verification note `docs/reports/dashboard-ux-checks/2026-11-09.md`. Missing saved counts remain UNKNOWN; see the verification limits before claiming full live acceptance.

## 2026-11-09 — exact-run accounting and final audit

Processed Records supplements incomplete legacy ledger snapshots with explicit
counts from the saved report only when full tracking, run and current manifest
identity, selectors, existing ledger values, and both layer balances agree.
Resumed runs may include predecessor manifests. Missing or contradictory evidence
remains UNKNOWN; original reports and ledger entries are not rewritten.

Overview now materializes complete saved stage rows with the Infinity backend
parser, avoiding a mixed-frame join that discarded them. The live auditor interpolates All
as a wildcard for unformatted Prometheus selectors while preserving HTTP selector
values. Empty monitoring series still require review; they are not healthy zeros.


## 2026-11-11 — аудит контрактов и первого экрана

Таблицы контекста сохраняют AUTO/EXPLICIT и общий donor; ширины адаптируются к доступной области, inspect включён. DQ больше не оставляет пустой промежуток перед Run Identity и подробностями. Overview ограничивает запрос краткой сводки двумя приоритетными предупреждениями, полный список сохраняет все строки. Отчёт аудита `docs/reports/dashboard-ux-checks/2026-11-11.md` отдельно фиксирует ограничения работающей среды.

## Incident coverage: сохранение вычислений — 2026-11-16 (2026-11-15 UTC)

Карточки `9102` и `9491` явно показывают отдельные результаты после стандартного
`reduceFields:lastNotNull`. Запросы, mappings и высоты 8 сохранены; adaptive
CURRENT stat получает то же преобразование ровно один раз. Источники, 14
библиотечных случаев и ограничения описаны в
UX-отчёте `docs/reports/dashboard-ux-checks/2026-11-15.md`. Live browser/render acceptance
остаётся `NOT_RUN`; полный integration и итоговый CI ещё требуются.


## 2026-11-17 — saved outcomes, current signals and clock provenance

All five active dashboards expose the same ordered navigation bus. Run Explorer
keeps twenty launches in a wide, unpaginated table with a 30-unit panel; compact
row details remain available. Workflow passports and Data Quality actions use
the clicked row's context. Replay requires an explicit run instead of borrowing
an AUTO assessment. Workflow failure details and FK comparison scope retain the
saved verdict while making its evidence readable.

Overview separates saved run assessment from complete CURRENT fleet alert
counts and processing-anchor age. The historical name
`bioetl_data_freshness_seconds` identifies a successful-DQ run-start anchor,
not a provider input-event or completion clock. Incident retains complete
suspect/alert lists, distinguishes diagnostic priority from alert severity and
cause verification, and exposes exact-scope stage snapshot clocks. Legacy
missing projection and input-event times remain UNKNOWN; gateway publication
is not substituted for either.

The bounded stage-projection timestamp emitter is implemented and tested for
future runner integration. Existing retained snapshots cannot be retrospectively
assigned a producing run or primary event clock. Local visual evidence covers
pinned runtime overlays (Overview 241 / Incident 165), rather than deployment of
the whole PR candidate. Existing acceptance statuses remain unchanged.

## 2026-12-14 — единый словарь заголовков и подписей флота

Заголовок панели стал идентификатором поверхности во всём флоте: ни один
заголовок не повторяется на двух досках. Владелец поверхности сохраняет
plain-имя, зеркало получает аспект (`Review Selected Run Quality`,
`Review Selected Run Verdict`) или квалификатора владельца (`· Data Quality`,
`· Run Overview`). У каждого адресата ссылок одна каноническая подпись —
`Open Run Explorer`, `Open Replay Readiness`, `Open Run Overview`,
`Open Data Quality`, `Open Incident Workspace`; нумерованные названия портфеля
остались только на навигационной шине и на полосе cross-domain handoff в
Incident Workspace. Контракты `DASH-TITLE-001` и `DASH-LINK-003` закреплены в
`DASHBOARD_REQUIREMENTS.md` §6, словарь подписей опубликован в
`navigation-links.yaml`. UX-отчёт:
`docs/reports/dashboard-ux-checks/2026-12-14.md`.

## 2026-12-28 — лимит времени сбора в Prometheus 2.0 Stats (#15450)

Панели 40 и 14 читают `scrape_timeout_seconds` для каждого экземпляра.
При отсутствии согласованного лимита у job ориентируйтесь на p95
в секундах и проверьте цели. Порог 80% имеет смысл только при известном
лимите. Панель 38 по-прежнему показывает p99 запросов к Prometheus.

## Run Overview 9481, #15455

Для проверки провайдера без обязательных доказательств указан статус `UNKNOWN`.
Пояснение `VALID EMPTY` осталось только у успешного пустого ответа.
