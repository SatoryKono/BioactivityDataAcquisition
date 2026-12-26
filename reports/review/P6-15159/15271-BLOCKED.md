# 15271 [15159.4] Сверка Delta, XLSX round-trip и Composite — BLOCKED

**Поток P6, задача 1/6.** Родитель #15159. База `origin/main` `785976b68d6`.

## Верификация

- Требуется сверить Delta, XLSX (`restore_xlsx_table` из `src/bioetl/infrastructure/export/xlsx_workbook.py`) и Composite по ID, значениям, происхождению и четырём метрикам на 6 поверхностях: Target Silver compact/full, Target Gold compact/full, Composite Silver generic full, Composite Gold generic full.
- Поклеточный XLSX round-trip на финальном кандидате в этом ходе не подтверждён.
- Adoption 100% внутренних потребителей, 2 dual-service релиза и ≥24h DQ не установлены. Глобальное adoption `NOT_ESTABLISHED`. Прямой internal reader на preflight: `composite_target`.

## Почему BLOCKED

Код не менять, пока readback не выполнен. Требуется 6 XLSX readback receipts и поимённое принятие внутренних потребителей. Без них сверка канонического ID, набора столбцов и Delta ID/version не закрыта. #15159 остаётся OPEN, cutover не выполнять.

## Требуется для разблокировки

1. На финальном кандидате выполнить `restore_xlsx_table` readback для 6 поверхностей и сохранить receipts с Delta ID/version.
2. Получить поимённое принятие adoption (`CONFIRMED-INTERNAL-ADOPTION-SCOPE-2026-12-23`) — 100% потребителей, 2 релиза, ≥24h DQ.
3. Только после этого закрывать.

## Вывод

Без правок — BLOCKED до XLSX readback и adoption.
