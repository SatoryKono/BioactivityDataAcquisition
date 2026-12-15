______________________________________________________________________

Version: 1.0.0
Status: active
Class: non-normative
Owner: BioETL Team
Last verified: 2026-12-14

______________________________________________________________________

# Аудит дизайна дашбордов BioETL — план улучшений

> Не нормативный документ. Не переопределяет `docs/00-project/RULES.md`,
> `docs/01-requirements/REQUIREMENTS.md`,
> `docs/01-requirements/DASHBOARD_REQUIREMENTS.md` и принятые ADR.
> Источник истины по панелям — `grafana/dashboards/*.json`.

## 1. Контекст, объём, метод

| Параметр | Значение |
| --- | --- |
| Ревизия | `615b5a3fd15`, ветка `fix/grafana-remaining-3-final`, дерево чистое |
| Доставка | Ветка `fix/14305-audit-roster` (worktree `D:\github\BioactivityDataAcquisition-worktrees\14305-audit-roster`), PR в `main` |
| Объём | 5 ship-дашбордов: `bioetl-run-explorer-v1`, `bioetl-control-plane-v1`, `bioetl-overview-v2`, `bioetl-dq-v2`, `bioetl-incident-v1` |
| Количество | 143 панели (3 / 13 / 14 / 10 / 103), 12 строк, 9 из них свёрнуты |
| Метод | Статический разбор JSON + прогон репозиторных гейтов. Docker и Grafana не запускались |
| Глубина | `DESIGN=static`, без рендера, без светлой темы, без реальных данных |

### 1.1 Выполненные проверки

| Проверка | Результат |
| --- | --- |
| `pytest` — 18 dashboard-интеграционных модулей | 177 passed, 1 skipped (`test_dashboard_ux_report_freshness`: изменений JSON в diff нет) |
| `report-dashboard-inventory --check` | passed |
| `report-dashboard-promql-scope --check` | passed, 115 строк матрицы |
| `report-dashboard-query-duplicates --check` | passed, `violations: []` |
| `report-dashboard-scalar-density --check` | passed |
| `check-dashboard-visual-semantics` | passed |
| `check-dashboard-performance-budgets` | passed |
| Ответные панели §7.1 | присутствуют во всех пяти, `y < 18` |

### 1.2 Контекст восстановления

Правки выполнялись в governed worktree: параллельная сессия в общем checkout
переключила ветки и откатила незакоммиченные изменения первого прохода. Все
файлы восстановлены по этому же срезу и доставляются веткой
`fix/14305-audit-roster` в `main`. Содержимое `grafana/dashboards/*.json`,
фрагмента `dashboard-requirements-audit.md` и контрактов когерентности
проверено через `git diff 615b5a3fd15..65be57e109d` — расхождений нет, все
находки остаются валидными. Единственное изменение требований после среза —
уточнение формата часов в `DASH-TIME-001` (#14298); вопрос о зоне дашборда
(DES-005) оно не затрагивает.

### 1.3 Что НЕ проверялось

Живой рендер (пиксели, переполнение, реальные шрифты), светлая тема, поведение
при `zoom=200%`, работа с реальными данными Ops HTTP, доступность для
скринридера, поведение на узких вьюпортах. Все выводы ниже — про JSON,
контракт и когерентность, а не про отрисованные пиксели.

## 2. Главный вывод

Механический контракт дашбордов **здоров**: палитра состояний, запрет
выдуманных метрик, дисциплина copy (глаголы действий, единый формат часов),
fold-контракт 18/28, no-scroll гейт, обязательные описания — всё соблюдено,
все гейты зелёные.

Разрыв находится в другом слое. Контракт и гейты проверяют **каждую панель
изолированно**: соответствие одной панели одному правилу. Ничто не проверяет
**когерентность флота между дашбордами** — единообразие механизма цвета,
часового пояса, словаря действий, идентичности названий, ритма сетки и веса
информационной архитектуры. Все 17 находок ниже живут именно в этом слое, и
поэтому ни одна из них не ловится существующими гейтами.

## 3. Находки

| ID | P | Поверхность | Находка | Доказательство |
| --- | --- | --- | --- | --- |
| DES-001 | P1 | control-plane 9422 | Ответная панель «Review Exact Replay Readiness» имела единственный шаг `#555555` при `colorMode=background` — любой вердикт красился одинаково, severity несло только текст. **Закрыто #14302**: шкала severity из 13 значений на именованных токенах | `grafana/dashboards/bioetl-control-plane-v1.json`, панель 9422, `fieldConfig.defaults.thresholds.steps` |
| DES-002 | P1 | 3 дашборда | 21 цвет позиции состояния был задан литеральным hex — 11 шагов порогов (control-plane 1, incident 8, overview 2) и 10 цветов value-mapping (control-plane 5, incident 5): `#555555` ×6, `#9a3412` ×5, `#9f1239` ×5, `#475569` ×3, `#bd5907` ×1, `#14532d` ×1. Hex не переживает смену темы: в тех же позициях 319 именованных токенов. **Закрыто #14302** | `thresholds.steps[].color` и `mappings[].options.*.color` во всех пяти JSON |
| DES-003 | P1 | incident 2010 и ещё 71 панель | 72 панели имеют описание длиннее 200 символов и ни одной CTA-ссылки (3 / 9 / 11 / 5 / 44): следующее действие спрятано в hover-подсказке, в первом окне её не видно. **Закрыто #14304**: контракт `action-affordances.yaml` даёт каждой ответной панели видимую CTA-ссылку, 48 панелей с длинным описанием получили видимую ссылку (0 без ссылки), гейт `tests/integration/test_dashboard_action_affordances.py` | `fieldConfig.defaults.links` и `description` |
| DES-004 | P1 | фрагмент ростера | Фрагмент аудита разошёлся с кораблём: «Inspect Recent Runs (last 10)» при `y=3` против фактических «last 20» при `y=2` (`limit=20`); панель 1 указан в первом окне, фактически `y=32` | `docs/00-project/ai/prompts/fragments/dashboard-requirements-audit.md` §0 против `bioetl-run-explorer-v1.json` |
| DES-005 | P1 | incident | Часовой пояс `utc` против `browser` у остальных четырёх — при одном `now` относительный диапазон `now-12h → now` охватывает одинаковые абсолютные моменты, но отображается разными часами, и оператор не может свести метки incident и overview в одну хронологию. **Закрыто #14303**: единый `browser` во всех пяти дашбордах, закреплён `DASH-TIME-002` | `timezone` во всех пяти JSON |
| DES-006 | P2 | incident 9401 / 18940 | Недостижимые ступени порогов: у 9401 шаг `#475569` @1 повторял базовый цвет `#475569` @null, у 18940 шаг `text` @1 повторял базовый `text` @null — ступень не могла изменить цвет. **Закрыто #14302**: обе ступени сняты, осталось gray@null → orange@2 → red@3 | `fieldConfig.defaults.thresholds.steps` |
| DES-007 | P2 | весь флот | 6 названий панелей повторяются между дашбордами: «Review Selected Run Status» (overview 9603, dq 9406, incident 2101), «Monitor Global Alerts» (overview 2005 и incident 2005 — один и тот же id в двух дашбордах), «Inspect Selected Run Stages» (9460 в трёх), «Review Run Context» (overview 99, dq 9400), «Inspect Selected Run Domains» (9451), «Inspect Selected Run Identity» (9452). **Закрыто #14306**: каждая доска называет поверхность по-своему — `Review Selected Run Status` (overview 9603) / `Review Selected Run Quality` (dq 9406) / `Review Selected Run Verdict` (incident 2101), `Review Run Context` (overview 99) против `Review Selected Run Context` (dq 9400), `Monitor Global Alerts` (incident 2005) против `Monitor Global Alert Snapshot` (overview 2005), `Inspect Selected Run Stages` (dq 9460) / `· Data Quality` (incident 9460) / `Review Selected Run Stages` (overview 9460), `Inspect Selected Run Domains` / `· Data Quality`, `Inspect Selected Run Identity` / `· Run Overview`, `Inspect Saved Run Evidence` / `· Data Quality` | `title` всех панелей |
| DES-008 | P2 | весь флот | Словарь действий не сходится: один и тот же Run Explorer назван пятью способами («1. Run Explorer», «Open Run Explorer», «Open run in Run Explorer», «Choose a run in Run Explorer», «Browse all pipelines»); control-plane на overview назван «Open Control Plane», хотя его собственный заголовок — «2. Replay Readiness». **Закрыто #14306**: у каждого адресата одна каноническая подпись (`Open Run Explorer`, `Open Replay Readiness`, `Open Run Overview`, `Open Data Quality`, `Open Incident Workspace`); нумерованные названия портфеля остались только на навигационной шине и на полосе cross-domain handoff, legacy-подписи `Open run in Run Explorer`, `Choose a run in Run Explorer`, `Browse all pipelines` и `Open Control Plane` убраны | `links[].title` |
| DES-009 | P2 | весь флот | 21 панель начинает описание одной и той же фразой «TIME RANGE SNAPSHOT · Evaluated at the selected period end…» — метка области повторяется прозой вместо чипа; самые длинные описания: 3010 (2037 симв.), overview 99 (1537), incident 8810 (1479) | `description` |
| DES-010 | P2 | overview | Незаполненная полоса первого окна `y=3, x=16..23` (панель 9604 `h=3` рядом с 9603 `h=4`); при этом overview держит ровно 8 панелей первого экрана — потолок `first_screen_max_panels` | `gridPos` |
| DES-011 | P2 | incident | Информационная архитектура: 103 панели (17 корневых, из них 9 строк, плюс 86 вложенных), одна свёрнутая строка 8808 «Pipeline fleet and range, not this Run ID» прячет 69 дочерних панелей на `y=62..356` (~300 grid-строк, ~9000 px). **Закрыто #14307**: строка разделена на три тематические строки 8808/8811/8812 (24/23/22 панели, 101/94/111 grid-строк), состав 69 → 69 сохранён, бюджет IA закреплён в `layout-budgets.yaml` (`ia_budget`) и гейтом `tests/integration/test_dashboard_incident_ia_budget.py` Первое окно — корневые панели с `y < 18`: всего 4 панели, из них 0 stat; все 39 stat-панелей дашборда (38 вложенных) лежат ниже первого окна | `panels[].panels[]` |
| DES-012 | P3 | overview 9481 / 9482 | Две canvas-панели («Review Provider Check», «Review Contract Exclusions»): содержимое canvas не доступно, не копируется, не несёт ссылок, текстового дубля нет | `type: canvas` |
| DES-013 | P3 | весь флот | Дефолтный диапазон `now-12h → now` у всех пяти, тогда как доминирующая семантика панелей — «значение на конце выбранного периода»; видимый диапазон обещает серию, а значение — точку | `time.from`/`time.to` против `description` |
| DES-014 | P3 | incident | Шум от повторяющихся CTA на runbook: «Open Checkpoint Debugging Runbook» ×13, «Open Observability Checklist» ×9, «Open Run Manifest Inspection» ×7, «Open Traceability Signal Ownership» ×4 | `links[].title` |
| DES-015 | P3 | весь флот | `editable: true` у всех пяти: оператор может перетащить панели, изменения теряются молча и без следа | корневой `editable` |
| DES-016 | P3 | ответные панели | Непрозрачность полноты списков: `3010` — `h=30` (~900 px) под ≤20 строк при выключенной пагинации, `2010` — `h=6` (~180 px) без пагинации; `countRows` выключен везде, оператор не может отличить «список полный» от «список обрезан». **Закрыто #14304**: 34 ограниченных списка получили счётчик строк или явное раскрытие обрезки, контракт `action-affordances.yaml:list_completeness` и гейт `tests/integration/test_dashboard_action_affordances.py` | `gridPos.h`, `options.footer` |
| DES-017 | P3 | incident | 20 из 22 временных рядов без `axisLabel` — смысл оси Y восстанавливается только из заголовка панели | `fieldConfig.defaults.custom.axisLabel` |

### 3.1 Разбор P1

**DES-001.** Контракт прямо требует, чтобы цвет не был единственным носителем
смысла, и ответная панель формально соблюдает это правило: слово
`READY`/`INSUFFICIENT`/`BLOCKED` видно. Но панель, отвечающая на вопрос
«можно ли точно повторить этот прогон», единственная ответная панель флота,
у которой нет цветовой шкалы. Собственное описание панели обещает палитру
(«OK/WARN/CRIT palette»), а в JSON нет ни одного шага или маппинга с этими
цветами: фон доверительной панели всегда одинаков. Взгляд на дашборд не даёт
различать «готово» и «заблокировано», оператор обязан читать текст в каждом
выбранном прогоне. Сравните с `bioetl-dq-v2`, где у 9406 есть явные ступени.

Закрыто #14302: панель получила value-mapping на 13 значений (`READY`=green,
`BLOCKED`/`SOURCE ERROR`=red, `INSUFFICIENT`/`SOURCE TIMEOUT`/`SOURCE QUEUE`=orange,
`UNKNOWN`/`INCOMPLETE`/`UNSUPPORTED`/`SELECT RUN`=gray, `null`=gray) и контракт
`DASH-COLOR-002`.

**DES-002.** В 194 шагах порогов использовались именованные токены темы
(`text`, `green`, `orange`, `red`), и только 11 — литеральный hex.
Разнобой выглядел случайным, но он ломал именно то, ради чего существует
тема: `#9a3412` и `#9f1239` — это тёмные варианты WARN и CRIT, зашитые
под тёмную тему. При переключении на светлую тему эти 11 шагов оставались
тёмными на светлом фоне, а соседние панели перекрашивались. Класс дефекта —
дефект темизации, а не палитры. Тот же дефект жил и в value-mapping: ещё
10 hex-литералов в `mappings[].options.*.color` (control-plane 5, incident 5) —
суммарно 21 цвет позиции состояния против 319 именованных токенов.

Закрыто #14302: hex в позициях состояния заменён именованными токенами во
всех пяти дашбордах и в adaptive-проекции; контракт `DASH-COLOR-002`
запрещает литералы и недостижимые ступени.

**DES-003.** 72 из 143 панелей не имеют ни одной ссылки и полагаются только на
описание. Для части из них это норма (контракт требует токен следующего
действия в описании), но 44 такие панели — это incident, у которого в первом
окне ответная панель 2010 «Inspect Ranked Suspects» показывает 1119 символов
описания без единого видимого действия. Оператор должен навести курсор, чтобы
понять, что делать дальше.

**DES-004.** Ростер во фрагменте — снимок на 2026-09-30. Снимок разошёлся, и
это опаснее обычного дрейфа документа: аудит, который сверяет JSON с этим
ростером, будет получать ложные расхождения или, что хуже, не заметит
реальных. Аудиторский промт требует сверять ростер с JSON, но не требует
**сообщать** о расхождении — поэтому дрейф и не всплыл за три месяца.

**DES-005.** Единственный дашборд с `utc` — самый нагруженный. При одном
значении `now` относительный диапазон `now-12h → now` охватывает одинаковые
абсолютные моменты в обоих поясах, поэтому данные не сдвигаются — расходится
отображение. Оператор, сопоставляющий «последние 12 ч» в incident и в
overview, читает на метках времени разные часы и не может свести их в одну
хронологию. Унификация `timezone` — мера согласованности отображения, а не
исправление сдвига данных.

**Закрыто #14303.** Решение владельца: `timezone: "browser"` во всех пяти
дашбордах. Оно осознанно пересматривает исключение `bioetl-incident-v1 = "utc"`
из #14113 / #14153: то решение оставило самый нагруженный дашборд единственным
с другой зоной. Полевое форматирование вида `time:YYYY-MM-DD HH:mm [UTC]Z`
сохраняется — это формат значения, а не зона дашборда. Контракт
`DASH-TIME-002` в `DASHBOARD_REQUIREMENTS.md` §6 запрещает индивидуальную зону
на уровне дашборда; гейт `test_dashboard_timezone_is_browser` проверяет все пять
JSON. Откат согласованный, а не только правка поля: значение `timezone` в
`_incident_alert_history.py`, требование `DASH-TIME-002` в
`DASHBOARD_REQUIREMENTS.md` §6 и его регистрация в
`requirement-test-coverage.yaml`, правило в `design-system.md` §8 и ожидаемое
значение в трёх проверках (`test_dashboard_json_metadata_contract.py`,
`test_dashboard_scope_refactor.py`, `test_grafana_layout_and_metadata.py`),
плюс регенерация адаптивной проекции и ledger'ов.

**DES-007.** Шесть названий панелей повторялись между дашбордами, причём часть
повторов делила и `id`: 2005, 9451, 9452 и 9460 стоят на двух-трёх досках.
Ссылка «по id» переставала быть однозначным дескриптором: «Review Selected Run
Status» на overview 9603 и на dq 9406 — разные источники (`-- Dashboard --`
против `bioetl-ops-http`), а «Monitor Global Alerts» на overview 2005 —
встроенный снимок флота, на incident 2005 — таблица с историей. Оператор,
переходя по скриншоту или ссылке, не мог определить, куда попал.

**Закрыто #14306.** Заголовок стал идентификатором поверхности во всём флоте:
владелец сохраняет plain-имя, зеркало получает аспект
(`Review Selected Run Quality`, `Review Selected Run Verdict`) или
квалификатора владельца (`· Data Quality`, `· Run Overview`). Глаголы и
scope-метки не менялись. Контракт `DASH-TITLE-001` в
`DASHBOARD_REQUIREMENTS.md` §6, правило в `design-system.md` §3.3 и гейт
`test_panel_titles_are_unique_across_the_fleet` запрещают повтор заголовка
между досками.

**DES-008.** Один адресат Run Explorer был назван пятью способами, а
control-plane на overview — «Open Control Plane», хотя его собственный
заголовок «2. Replay Readiness». Подпись перестала быть однозначным
указанием адресата: «Open run in Run Explorer» и «Choose a run in Run
Explorer» не сказали, что это тот же каталог, что и «1. Run Explorer» на шине.

**Закрыто #14306.** У каждого адресата одна каноническая подпись —
`Open <имя дашборда без номера портфеля>`: `Open Run Explorer`,
`Open Replay Readiness`, `Open Run Overview`, `Open Data Quality`,
`Open Incident Workspace`. Словарь опубликован в `navigation-links.yaml`
(`canonical_dashboard_link_labels`), контракт `DASH-LINK-003` закрепляет
правило, гейт
`test_cross_dashboard_links_use_one_canonical_label_per_addressee` проверяет
флот. Нумерованные названия портфеля остались на навигационной шине
(`panel 1000`) и на полосе cross-domain handoff incident (`panel 2542`) —
явное исключение из правила подписей.

## 4. План улучшений

### W1. Контракт когерентности и гейт (P1, основная работа) — issue #14308

Единственное изменение, которое превращает разовый аудит в постоянный контроль.

1. Новый машинный контракт
   `docs/03-guides/dashboards/contracts/design-consistency.yaml`: палитра
   (только именованные токены), единый `timezone`, уникальность заголовков
   между UID, словарь CTA, отсутствие пустых ячеек в первом окне, шкала
   severity у ответных панелей, отсутствие недостижимых шагов порогов, предел
   числа дочерних панелей в строке.
2. Новый гейт
   `tests/integration/test_dashboard_design_consistency.py` — по образцу
   `_dashboard_layout_budgets.py`. Сейчас репозиторий держит 14 гейтов
   презентации; отсутствие гейта когерентности и есть первопричина того, что
   находки живут месяцами.
3. Каждая находка DES-001…DES-011 превращается в строку контракта, а не в
   разовую правку JSON. Исключения — только через allowlist с
   `owner`/`rationale`/`retire_when`, как это уже сделано в
   `layout-budgets.yaml` и `requirement-coverage.yaml`.
4. Новый контракт не может поднять `performance-budgets.yaml` и бюджеты
   техдолга — ограничение из корневого контракта сохраняется.

**Закрыто #14308.** Контракт
`docs/03-guides/dashboards/contracts/design-consistency.yaml` публикует восемь
инвариантов `DASH-DC-001`…`DASH-DC-008`, гейт
`tests/integration/test_dashboard_design_consistency.py` проверяет их на обеих
раскладках (канонической и адаптивной), а исключения живут только в
allowlist с `owner`/`rationale`/`retire_when`. DES-010 стал правилом, а не
правкой JSON: единственный незаполненный участок первого окна
(`overview y=3, x=16..23`) внесён в allowlist как наследуемое исключение.
Два унаследованных дубля подписей на Replay Readiness (панели 9423 и 9418)
тоже живут в allowlist контракта. Бюджеты `performance-budgets.yaml` и
техдолга не подняты, JSON досок не менялся.

### W2. Ростер и фрагмент (P1) — issue #14305

1. Фрагмент `dashboard-requirements-audit.md` перестаёт хранить рукописный
   снимок ростера: панельные таблицы генерируются из
   `grafana/dashboards/*.json` (`panel-matrix.csv`) и публикуются как
   сгенерированный артефакт, а фрагмент хранит только контрактные утверждения.
2. Исправить §0 (`last 10` → `last 20`, `y=3` → `y=2`, панель 1 —
   `y=32`, а не первое окно) — синхронно с шагом 1, чтобы промт не ссылался
   на заведомо устаревшие числа.
3. Добавить в гейт правило «фрагмент не может быть старше JSON»: расхождение
   ростера — находка против фрагмента, JSON выигрывает всегда.

### W3. Промт аудита (P1) — выполнено в этом цикле

`docs/00-project/ai/prompts/library/audit/dashboard.md` обновлён до
`2.3.0`:

- **Режим доказательности** `EVIDENCE=static|live|both`. Раньше при
  `MONITORING=false` живые контуры молча вырождались в «нет данных»;
  теперь статический режим объявлен полноценным классом аудита, а
  непроверяемое обозначается `NOT_VERIFIABLE` с причиной.
- **Контур `consistency`** — 8 междашбордовых проверок (механизм цвета,
  шкала severity, семантика часов, словарь заголовков и действий, метки
  области, ритм сетки, вес IA). Это прямой ответ на DES-002, DES-005,
  DES-007…DES-011.
- **Канал design-observation** — находки без `DASH-*` id пишутся как
  `OBS-*` с обязательным `operator_task_at_risk`; изобретать `DASH-*`
  запрещено, автофикс запрещён — только предложение. Это делает легитимным
  DES-003, DES-012…DES-017, которые иначе пришлось бы либо выдумать как
  нарушения контракта, либо потерять.
- **Отчёт о дрейфе ростера** — обязательный артефакт `roster-drift.md` и
  явное правило «JSON выигрывает, расхождение — дефект фрагмента».
- **Карта чтения** (§0) — по контуру к конкретному SSOT, вместо ссылки на
  один фрагмент; добавлен `requirement-coverage.yaml`.
- **Контур `affordance`** — видимое следующее действие, раскрытие предела
  списка, стоимость раскрытия строки.

### W4. Правки панелей (P1→P3, после W1) — issues #14302, #14303, #14304, #14306, #14307

| Находка | Действие | Риск |
| --- | --- | --- |
| DES-001 | Шкала severity для 9422: `READY=green`, `INSUFFICIENT=orange`, `BLOCKED=red`, `UNKNOWN/INCOMPLETE` — серый | Низкий: меняется только окраска — выполнено в #14302 |
| DES-002 | Заменить 11 hex-шагов именованными токенами (`orange`, `red`, `text`) | Низкий; проверить контраст в тёмной теме — выполнено в #14302 (21 цвет позиции состояния, включая value-mapping) |
| DES-003 | Видимые CTA-чипы у ответных панелей 2010 и 9406; сократить описания до «вердикт + действие» | Средний: затрагивает текст, нужны новые UX-отчёты |
| DES-005 | `timezone: browser` в incident | Низкий; изменит отображаемые часы на метках времени, абсолютные моменты не сдвинутся — выполнено в #14303 (единый `browser` во всех пяти, `DASH-TIME-002`) |
| DES-006 | Убрать недостижимые ступени в 9401 и 18940 | Низкий — выполнено в #14302 |
| DES-007 | Уточнить 6 совпадающих заголовков (в пределах правил глаголов) | Низкий; ломает ссылки в runbook → нужен поиск по репозиторию — выполнено в #14306 (7 коллизий, 0 междашбордовых совпадений) |
| DES-008 | Свести CTA к одному словарю («Open <Dashboard title>») | Низкий — выполнено в #14306 (канонические подписи; шина осталась нумерованной) |
| DES-009 | Заменить повторяющуюся фразу области на метку-чип; сократить описания | Средний |
| DES-010 | Выровнять 9604 по нижней кромке 9603 | Низкий; проверить no-scroll |
| DES-011 | Разбить строку 8808 на 2–3 тематические строки с лимитом дочерних панелей | Высокий: затрагивает 69 панелей и все связанные гейты |
| DES-012 | Заменить canvas на text/table | Низкий |
| DES-013 | Либо `now-30m`, либо явная метка «снимок на конце периода» в первом окне | Средний: меняет дефолт |
| DES-014 | Свести runbook-ссылки в один хаб | Средний |
| DES-015 | `editable: false` в provisioning | Низкий, но требует проверки provisioning-теста |
| DES-016 | Раскрыть полноту списка (`countRows` или видимый «показаны первые N из M») | Низкий |
| DES-017 | `axisLabel` для 20 рядов | Низкий |

Порядок: сначала W1–W3 (контроль и промт), затем W4 повалочно по P1 → P3.
Каждый шаг W4 проходит полный набор гейтов из §1.1 и обновляет
`docs/reports/dashboard-ux-checks/<YYYY-MM-DD>.md` — этот отчёт требуется
гейтом свежести при изменении `grafana/dashboards/*.json`.

## 4.5 Созданные GitHub issues

Цикл аудита 14.12.2026, префикс `[Grafana][P<n>][Audit 14.12]`. Находки P1 и P2
сведены к корневым причинам; остальные идут в журнал наблюдений (см. §3), а не
в issues.

| Issue | Приоритет | Находки | Корневая причина |
| --- | --- | --- | --- |
| [#14302](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14302) | P2 | DES-001, DES-002, DES-006 | Механизм цвета состояния не зафиксирован в контракте |
| [#14303](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14303) | P2 | DES-005 | Часовая зона задаётся каждой моделью отдельно |
| [#14304](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14304) | P2 | DES-003, DES-016 | Контракт допускает указание следующего действия только в описании |
| [#14305](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14305) | P2 | DES-004 | Ростер — рукописный снимок, дрейф не отслеживается |
| [#14306](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14306) | P3 | DES-007, DES-008 | Нет словаря подписей и правила уникальности между UID |
| [#14307](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14307) | P2 | DES-011 | Нет бюджета информационной архитектуры |
| [#14308](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14308) | P2 | W1 (системно) + DES-010 как правило | Нет машинного контракта когерентности и гейта |

Без issues остаются наблюдения P3/P4 реестра: DES-009, DES-012, DES-013,
DES-014, DES-015, DES-017 — они описаны в §3 и должны быть пересмотрены, когда
контракт когерентности (#14308) появится.

## 5. Матрица валидации

| После шага | Обязательные проверки |
| --- | --- |
| W1 (контракт + гейт) | `pytest tests/integration/test_dashboard_design_consistency.py`, весь dashboard-набор, `check-dashboard-performance-budgets` |
| W2 (ростер) | Гейт дрейфа ростера, `report-dashboard-inventory --check`, `check_documentation_cleanup_inventory` |
| W3 (промт) | `python -m scripts.ai.prompts check-registry`, `python -m scripts.ai.prompts check`, `python -m scripts.ai.prompts lint` |
| W4 (панели) | 18 dashboard-интеграционных модулей + 6 QA-гейтов из §1.1 + свежий UX-отчёт + `check-dashboard-first-window-noscroll` |

Изменения `grafana/dashboards/**` обязаны проходить
`bash scripts/ai/junie/check_junie_mirror.sh --check` только если затронуты
runtime-зеркала; сами дашборды в зеркала не входят, но их правки обязаны
проходить `pytest tests/integration/test_dashboard_operator_readability.py`
и `pytest tests/integration/test_dashboard_first_window_noscroll.py`.

## 6. Границы

- Ни одна находка не является нарушением действующего контракта, кроме
  DES-004 (дрейф ростера) и, частично, DES-002 (нарушение правила
  темизации). Остальное — наблюдения дизайна, которые этот план вводит в
  контроль через W1.
- Находки основаны на JSON и контрактах, а не на рендере. DES-003, DES-009,
  DES-012, DES-016 затрагивают читаемость, окончательная формулировка
  требует живого рендера и UX-отчёта.
- Бюджеты техдолга и `performance-budgets.yaml` не увеличиваются.
- `.env`, Docker- и Redis-зависимости не затрагиваются.

## 7. Связи

- [`docs/01-requirements/DASHBOARD_REQUIREMENTS.md`](../01-requirements/DASHBOARD_REQUIREMENTS.md)
- [`docs/03-guides/dashboards/design-system.md`](../03-guides/dashboards/design-system.md)
- [`docs/03-guides/dashboards/verdict-ontology.md`](../03-guides/dashboards/verdict-ontology.md)
- [`docs/03-guides/dashboards/contracts/layout-budgets.yaml`](../03-guides/dashboards/contracts/layout-budgets.yaml)
- [`docs/03-guides/dashboards/contracts/requirement-coverage.yaml`](../03-guides/dashboards/contracts/requirement-coverage.yaml)
- [`docs/00-project/ai/prompts/library/audit/dashboard.md`](../00-project/ai/prompts/library/audit/dashboard.md)
- [`docs/00-project/ai/prompts/fragments/dashboard-requirements-audit.md`](../00-project/ai/prompts/fragments/dashboard-requirements-audit.md)
- [`.codex/skills/observability-dashboard/SKILL.md`](../../.codex/skills/observability-dashboard/SKILL.md)
