# 15263 [15230.6] Replay 3.7.0 и исключение RF-117 — BLOCKED

**Поток D, задача 6/10.** Родитель #15230, связано #15159/#15274.

## Верификация

- Legacy composite short root `reports/local/q2984d`: exit 82, Composite Silver 10714 записан, Composite Gold отсутствует — Gold 1.7.0 отверг `channel_priority`.
- RF-117 статус: **BLOCKED**, не PASS.
- `configs/entities/chembl/target.yaml` остаётся `table_contract: 3.7.0` — defaults не переключались.
- Исторический паспорт `reports/evidence/15101/passport.json` не переписывается.

## Почему BLOCKED

Нельзя добавлять `channel_priority` в исторический контракт 1.7.0. Исторический Composite Gold 1.7 допускается только как документированный BLOCKED по RF-117, без фиктивного PASS. Требуется replay на одинаковых подлинных входах и профиле — на текущем физическом входе replay не даёт Gold.

## Требуется для разблокировки

1. Выполнить replay 3.7.0 на закреплённых входах #15258.
2. Зафиксировать RF-117 BLOCKED с сохранением Silver/отказ Gold и паспорта.
3. Не переключать production defaults до отдельного решения.

## Вывод

Без правок — BLOCKED, RF-117 остаётся исключением без PASS.
