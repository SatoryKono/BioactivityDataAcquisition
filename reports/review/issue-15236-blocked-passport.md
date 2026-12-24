# BLOCKED passport — issue #15236

Verdict: **BLOCKED**. `release_passed=true` не объявляется. Findings receipt не подаётся. `actual=1` для F16/F17/E02 не ставился.

Проверено: 2026-12-24T18:06:23Z  
Checkout / origin/main: `c6297c9c1245db67ad52a254610103681b6c76c7`  
Issue SHA: `6930d9978764a3403d80b10263236334b96b79c0` (не предок текущего main)

## Текущий каталог (живой Ops HTTP `:8000`)

- `GET /ops/observability/pipeline-run-reports?pipeline=chembl_assay&limit=10`
  - `count=0`
  - `index_state=tree_missing`
  - дерево `reports/run-reports` отсутствует
- `GET /ops/observability/workflow-run-reports?limit=10` — `tree_missing`, `count=0`
- `GET /ops/control-plane/filter-options?pipeline=chembl_assay` — `run_ids=[]`
- `GET /ops/observability/pipeline-run-report?pipeline=chembl_assay&run_id=a72f6bc0-d3cb-5e9f-bd7d-00763ec963c8` — `not_found`
- `GET /ops/observability/processed-records?...` — `manifest_missing`
- `python scripts/ops/runtime/docker/verify_report_bind.py --pipeline chembl_assay` — FAIL: source attestation missing, host pipeline count 0
- Grafana `:3000` недоступна; Docker в среде отсутствует
- Запуск из предыдущего evidence `7c414bc9-bce5-5d5a-bd70-11250f5b7532` в этой среде отсутствует
- Gold written 86 / excluded 14 в текущем каталоге тоже не наблюдаются

## Поименный остаток

| ID | Критерий | Факт | Статус |
| --- | --- | --- | --- |
| RUN-1520 | запуск 06.09 15:20 в текущем каталоге | нет | BLOCKED |
| RUN-1422 | запуск 06.09 14:22 в текущем каталоге | нет | BLOCKED |
| RUN-1419 | запуск 06.09 14:19 в текущем каталоге | нет | BLOCKED |
| F16 | три запуска 06.09 различимы на 1366 и 900 px без горизонтальной прокрутки | каталог пуст, Grafana нет | CANNOT_VERIFY |
| GOLD-983 | Gold=983 на реальных данных выбранного запуска | в текущем каталоге нет | BLOCKED |
| EXCL-17 | исключения=17 | в текущем каталоге нет | BLOCKED |
| INPUT-1000 | вход 1000 для E02 | в текущем каталоге нет | BLOCKED |
| F17 | все стадии, Gold=983 и исключения=17 без внутренней прокрутки; `actual=1` только при полном тексте | не доказано | CANNOT_VERIFY |
| E02 | 1000 / 983 / 17, однозначный цвет строки; `actual=1` только при полном тексте | не доказано | CANNOT_VERIFY |
| RECEIPT | findings receipt после доказанных критериев | не подавался | BLOCKED |
| FINDINGS-48 | 48/48 `CANNOT_VERIFY` | не закрыто; 86/14 не подставлялись | CANNOT_VERIFY |

## Что найдено в историческом bundle, но не принято как текущий каталог

Источник: commit `3217ca33408b000cfa4d15a6065c391a973272ea`, ZIP SHA-256 совпали с `archive-index.json`. Сентябрьский PASS на candidate `d62d78a0` на текущий SHA не переносится.

В `live-integrity/persisted-references.json` есть разобранные JSON-тела, не исходные файлы на диске:

- `a72f6bc0-d3cb-5e9f-bd7d-00763ec963c8` started `2026-09-06T12:20:49.943419+00:00` (15:20 Europe/Kiev), backfill, gold_written 983, excluded 17, silver_valid 1000, вход gold 1000
- `c405a5d8-4fda-51d2-b77f-f461ca3b2dbc` started `2026-09-06T11:22:26.606903+00:00` (14:22 Europe/Kiev)
- `d7861cba-585a-52e7-a9fa-43956f23b7ed` started `2026-09-06T11:19:28.992538+00:00` (14:19 Europe/Kiev)

Почему это не восстановление текущего каталога:

- исходных файлов `pipeline-run-report.json` / `.md` внутри ZIP нет
- Markdown-тела в `persisted-references.json` отсутствуют
- заявленный SHA-256 JSON не воспроизводится из разобранного body
- байты с этими SHA-256 внутри ZIP не найдены
- подстановка этих тел в `reports/run-reports` была бы реконструкцией, не честной фикстурой

Исторический browser dump `integration/regression-1366/bioetl-run-explorer-v1-all-initial.txt` показывает UTC-строки `2026-09-06 12:20`, `11:22`, `11:19`. Это снимок 2026-09-08, не текущий каталог и не доказательство F16 на текущем SHA.

## Запреты соблюдены

- `actual` не подставлялся числами 86/14
- запуски 06.09 не выдумывались и не записывались в каталог
- PASS не подставлялся
- пороги 4.5 / 3 не менялись
- Grafana не перезапускалась
- live panel 2005 не снималась
