# #15263. Replay 3.7.0 и RF-117 без фиктивного PASS

Родитель: #15230. Связано с #15159 и #15274. Epic: #15151.
`qualification_status=BLOCKED`. `production_cutover=false`.
Исторический паспорт `reports/evidence/15101/passport.json` не переписывался
(SHA-256 `3534d7150a9d2973d0641bf30109f40c8f090e44092dc24f5eb0679f37cc27ed`).
Production defaults остаются Target `3.7.0` / Composite `1.7.0`.
`configs/composites/target.yaml` не содержит production `gold_contract_version: "2.0.0"`.
В исторический контракт 1.7.0 `channel_priority` не добавлялся.

## Replay

На `origin/main` `610bd38fdbdfaad26616c744f0400fd925e35b8e` изолированные
копии configs подготовлены под `reports/local/15263/`. Команды
`qualify-subclasses workflow|composite --full-cohort --bronze-date 2026-12-21`
не выполнили same-input replay: подлинный Bronze `2026-12-21` отсутствует.

Инвентарь `reports/evidence/14807/batches.csv` (SHA-256
`ca726c51075d2e77bba0f43a7c47100a66466315a81c7a088fc2d3a340743b15`)
содержит 197 пакетов Composite. Найдено 0/197. `bronze/iuphar`: NOT FOUND.
Живая выгрузка и синтетика не подставлялись.

Без каталога Bronze команда завершается кодом 2:
`prepare local configs and data/output/bronze first`.
Пустой каталог Bronze даёт код 82:
`Cached Bronze execution requires at least one persisted batch file for snapshot provenance`.
Этот код 82 не является отказом Composite Gold 1.7.0 по `channel_priority`
и не переименовывается в PASS. Исторический факт `reports/local/q2984d`
на этой VM не переигрывался: Silver 10714 этого replay не записан, отказ Gold
не наблюдён заново.

## RF-117

Статус исключения `RF117-LEGACY-GOLD-EXCEPTION-2026-12-23`: **BLOCKED**, не PASS.
Контракт 1.7.0 по-прежнему допускает только
`iuphar_normalized|local_rule|ec_rule|keyword_rule|none`.
Правило `CHANNEL_PRIORITY_RULE=ion_channel_over_enzyme` сохранено.

Кандидатные таблицы прочитаны с
`cursor_back/15159-qualification-prep-b078` коммита `a4a6acb639`.
Это кандидат 4.0.0/2.0.0, не replay 3.7.0. На всех четырёх таблицах
четыре ID `CHEMBL1250412`, `CHEMBL1628470`, `CHEMBL3714706`, `CHEMBL3721309`
имеют `effective_source=channel_priority`, `effective_class=Ion Channel`,
`decision_status=requires_review`. Проекция этих строк на схему Gold 1.7.0
отклоняет `channel_priority`. Кандидатный Gold 2.0.0 принимает те же строки
при проверке происхождения. Приём кандидатом не делает legacy PASS.

Полный receipt: `reports/evidence/15263/replay-receipt.json`.

## Закрытие

Issue #15263 не закрывается: нет replay receipt 3.7.0 и нет заново
сохранённых Silver / отказа Gold. #15230 остаётся OPEN.
