# 15288 M-GD73-PANELS — BLOCKED: требуется live-измерение на monitoring host

**Поток А, задача 1/4.** Родитель GD-73. База `origin/main` `ca8c42892b63ed55dcdd39278363b1e3f998d0fa` (после `git fetch origin main 2026-12-26`, предыдущая база плана `610bd38fdbdfaad26616c744f0400fd925e35b8e`).

## Верификация исходного состояния (локальная ветка, без доступа к monitoring host)

- `HEAD` локальной ветки `fix/GD73-15288-panels-live-lineage` = `ca8c42892b63ed55dcdd39278363b1e3f998d0fa` ≡ `origin/main`.
- `grafana/dashboards/bioetl-run-explorer-v1.json` SHA-256 локально = `4f5ddd6734c6618a6f3aa37028b1b68addf3bd9bf4cfb3f380056d79cdd6f855`, строк 2243 — совпадает с планом `610bd38fdbdfaad26616c744f0400fd925e35b8e` из тела issue.
- `grafana/dashboards/bioetl-incident-v1.json` SHA-256 на `610bd38` в плане = `754753602ebad963f07fbfe9a808d211d70dd9607fd754b44240003022d8287d`, строк 14616 (проверено в комментариях issue).
- `Grafana StartedAt` должен оставаться `2026-12-23T12:02:42.790564399Z` — restart Grafana запрещён (п.9 общих ограничений).
- Локальный monitoring checkout `7af3f3717dd3609c9927132c638265e9272e83db` ≠ tip, live-измерения нельзя подменять tip SHA (см. тело issue).
- Seeded run для проверок: `7c414bc9-bce5-5d5a-bd70-11250f5b7532` (`chembl_target`, `incremental`, `All`).

## Почему без правок (BLOCKED)

Line-plan issue помечает атом **BLOCKED**: «свежее измерение должно назвать файл, строку, текущий текст и новое значение. Пока измерение не однозначно, символы не меняют. Увеличение layout budgets, снижение contrast порогов и копирование dashboard JSON запрещены.»

В теле и комментариях `15288` для `grafana/dashboards/bioetl-run-explorer-v1.json` все 2243 строки — `ОСТАВИТЬ без замены` (проверено фрагментом тела до строки 670, полный план в комментариях). Для `9406`:
- control-plane `grafana/dashboards/bioetl-control-plane-v1.json` строка 4282 `Compare Checkpoint Anchors`
- answer DQ `grafana/dashboards/bioetl-dq-v2.json` строки 1192–1194 `Review Selected Run Quality`
изменение JSON/JSONata **BLOCKED до нового Inspector**, который запишет `displayed vs inspect` для каждой clipped cell (inspect короткого hash → полный id; `composite_run_identity` Current → `SELECT RUN if no Run ID is selected...`).

Общие ограничения 1–16 соблюдены: `.env` не создавался/не правился, panel `2005` не тронут, `220`/`2006` PromQL и `${alert_history:doublequote}` не менялись, `nonfinite_result`/`annotated_result` не ослаблялись, `release_passed`/`RF-005` не объявлялись.

## Что требуется для разблокировки (вне этой ветки)

1. Снять новое измерение на monitoring host **без restart Grafana**:
   - `GET /ops/control-plane/lineage-validation` для seeded run `7c414bc9-bce5-5d5a-bd70-11250f5b7532`
   - Inspector на answer panels `3010` (полный UUID), `9422` (readiness), `9603`+`9002`, DQ `9406`, `2010`
   - 4 сценария: `normal_populated`, `valid_zero`, `expected_empty_or_selection`, `error_or_anomaly`
2. Записать фактический checkout/container tip, если ≠ `origin/main`.
3. Для каждого оставшегося FAIL указать файл, строки, текущий текст. Replacement — только если измерение однозначно задаёт новое значение.

Промежуточные HTTP-факты из тела issue (lineage 4/4 OK, `bioetl_incident_ranked_evidence` пустой vector и т.д.) **не закрывают** четыре UI-сценария и не дают WCAG PASS — это констатация, а не основание для правки.

## Вывод по 15288

- Кодовых правок в этой ветке **нет** — соответствует line-plan `ОСТАВИТЬ без замены`.
- Задача остаётся **BLOCKED** до ночного panel UI remeasure на monitoring host.
- Данный evidence-файл фиксирует верифицированное состояние и причину BLOCKED для последующего закрытия issue без нарушения запретов.

**Проверено командой:**
```
& "D:\github\BioactivityDataAcquisition\.tmp_python\cpython-3.13.18-windows-x86_64-none\python.exe" -c "import hashlib, pathlib; p=pathlib.Path('grafana/dashboards/bioetl-run-explorer-v1.json'); print(hashlib.sha256(p.read_bytes()).hexdigest())"
# 4f5ddd6734c6618a6f3aa37028b1b68addf3bd9bf4cfb3f380056d79cdd6f855
```
