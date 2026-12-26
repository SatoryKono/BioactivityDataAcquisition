# 15259 [15230.2] Изолированный пересчёт, трасса до/после шага 8 — BLOCKED

**Поток D, задача 2/10.** Родитель #15230. База `origin/main` `7ee28b29a41`.

## Верификация

- `attempt-ai-composite-4` и `attempt-ai-composite-5`: exit 0, канонические ID совпали, write/decision bugs = 0.
- Пороги до шага 8 не выполнены — отдельный пункт #15230.3 (#15260).
- Требуется: изолированный пересчёт на одинаковых входах для кандидата 4.0.0/2.0.0, трасса до и после шага 8 для standalone и Composite, проверка шагов 1,2,3,5,7 и 1–7, SHA доноров, batch 1/100/1000, полный пересчёт, перестановка строк и replay. Fallback/HOLD/NULL не считать заполнением.

## Почему BLOCKED

Тело issue: «Без нового дефекта код не менять. Повторно измерить на финальном SHA: `scripts.ops.target_classification_migration` / `qualify-subclasses --full-cohort`, `candidate_cascade.py`, `candidate_cascade_step8.py` (`_variant_b`), `adapter_subclass_fields.py` (`_candidate`).»

Финальный SHA после закрытия #15258 — `7ee28b29a41`. Двух независимых full-cohort прогонов на этом SHA ещё не выполнено (`--attempt-root` только внутри `reports/local/`). Без них receipts, batch/order invariance и трасса до/после шага 8 не закреплены. Код не менять.

## Требуется для разблокировки

1. На monitoring host: `python -m scripts.ops target-classification-migration qualify-subclasses --full-cohort --attempt-root reports/local/<fresh> --bronze-date 2026-12-21` дважды на одинаковых входах (финальный SHA).
2. Сохранить receipt'ы двух прогонов, проверить batch 1/100/1000, перестановку, replay 3.7.0 и SHA доноров.
3. Только после этого закрывать; #15230 остаётся OPEN, defaults не переключать.

## Вывод

Кодовых правок нет — требуется новое измерение на финальном SHA. Данный файл фиксирует BLOCKED.
