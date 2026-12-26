# 15258 [15230.1] Закрепить аутентифицированные физические входы Delta — BLOCKED

**Поток D, задача 1/10.** Родитель #15230, Epic #15151. База `origin/main` `23c9ef6e914` (после `git fetch origin main 2026-12-26`).

## Верификация исходного состояния (локальная ветка, без доступа к физическим Delta на monitoring host)

- `HEAD` ветки `fix/P1-15258-physical-inputs` = `23c9ef6e914` ≡ `origin/main`.
- Native control Target Silver `eff1f50c-8415-4e63-a44a-13f23697d590` / 1000 и Gold `1dac40ee-3f58-4740-a277-9fc34bfd13a4` / 922 — найдены (как в теле issue).
- #15101 Gold v0 `data/campaigns/target-classification-15101/output/gold/chembl/target` profile SHA-256 `4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477` (`v37-offline-005`).
- Кандидат composite-5: seed Silver `7a804827-b9db-4ca6-96e1-16b6d8c10754` / 10714, seed Gold `3ca40178-706f-420b-b915-8940cbdcba04` / 9142, Composite Silver `5cd3ae84-b608-46dc-b5f2-b83728810e72` / 10714, Composite Gold `0c2b45bc-af34-4416-bf92-5f86d62e70e6` / 10714.
- `bronze/iuphar` на инвентаризации: **NOT FOUND** — подтверждено в теле issue, синтетикой не заменять.
- Проекции `silver/composite/target_classification` и `gold/composite/target_classification` #15101 нельзя использовать как полный Composite.
- Символы чтения: `scripts.ops.target_qualification_tooling.load_table_rows`, `_load_delta_rows`, `_delta_arrow_table` — не ослаблять.

## Почему без правок (BLOCKED)

Тело issue прямо указывает: «Код классификации для этого пункта не менять, пока входы не закреплены.» Требуется сверить UUID/version/активные Parquet из `_delta_log` с паспортом `reports/evidence/15101/passport.json` и манифестом AUD-017, закрепить профиль кандидата `configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json` + `configs/reference/iuphar/candidate-v4/admission-v1.json` и четыре native control таблицы отката #15159 (`1000/922/1000/1000`).

На физике 4 поверхности ещё не закреплены receipt'ом с UUID/version/SHA-256/профилями и знаменателями. Отсутствие `bronze/iuphar` фиксируется как BLOCKED, не подменяется входом. Идентичность входа проверяется по receipt, не по числу строк. Общие ограничения потока D соблюдены: `.env` не создаётся, production defaults `3.7.0 / 1.7.0` не менялись, паспорт #15101 не переписывается, синтетика не вводится.

## Что требуется для разблокировки (вне этой ветки)

1. На monitoring host выполнить `DeltaTable(...).metadata().id / version / shape` для четырёх физических Delta и сверить с `_delta_log` vs `passport.json` и AUD-017.
2. Закрепить профиль кандидата RF-007 и четыре native control таблицы в receipt.
3. Для `bronze/iuphar` NOT FOUND зафиксировать BLOCKED с точным перечнем отсутствующих Parquet, не подменять.
4. Только после receipt с UUID/version/SHA-256/профилями закрывать issue; #15230 остаётся OPEN до всех 10 пунктов.

## Вывод по 15258

- Кодовых правок в этой ветке **нет** — соответствует требованию «не менять, пока входы не закреплены».
- Задача остаётся **BLOCKED** до физического закрепления входов и публикации receipt.
- Данный evidence-файл фиксирует верифицированное состояние и причину BLOCKED для закрытия issue без нарушения запретов.
