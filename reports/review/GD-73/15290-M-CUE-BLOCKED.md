# 15290 M-CUE — BLOCKED: accessibility остаётся NOT_PROVEN без source-bound cue review

**Поток А, задача 3/4.** База `origin/main` `ca8c42892b63ed55dcdd39278363b1e3f998d0fa` (план `610bd38fdbdfaad26616c744f0400fd925e35b8e`).

## Верификация

- Line-plan для cue: **BLOCKED** — `Assess без source-bound --cue-review оставляет accessibility NOT_PROVEN` (п.13 общих ограничений).
- Проверено: локальный HEAD ≡ origin/main ca8c428, Grafana StartedAt `2026-12-23T12:02:42.790564399Z` без restart, monitoring checkout `7af3f3717dd3609c9927132c638265e9272e83db` ≠ tip — live-измерения нельзя подменять tip SHA.
- Ограничения 1–16 соблюдены: `220`/`2006`/`2005`/`.env`/`release_passed`/`RF-005` не тронуты, layout budgets не подняты, contrast 4.5/3.0 не снижены.
- Предыдущий plan `25af4204..610bd38` — только `target_qualification_tooling.py`, observability/Grafana не менялись.

## Почему BLOCKED

Для WCAG/axe `assess` требуется явный `--cue-review` привязанный к источнику (source-bound). Без него любой `assess` оставляет вердикт `NOT_PROVEN`. Issue не объявляет WCAG PASS.

Требуется:
1. Снять новое измерение на monitoring host без restart Grafana.
2. Запустить `assess` с `--cue-review` (source-bound) на tip.
3. Записать фактический checkout/container tip, если ≠ origin/main, и для каждого FAIL — файл/строки/текущий текст.

До этого замена символов запрещена; увеличение budgets/снижение contrast/копирование dashboard JSON запрещены.

## Вывод

Кодовых правок нет — соответствует `ОСТАВИТЬ без замены`. Задача остаётся BLOCKED до cue review. Данный файл фиксирует состояние для закрытия issue без нарушения запретов.
