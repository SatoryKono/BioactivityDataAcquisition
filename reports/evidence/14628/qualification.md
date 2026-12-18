# RF-113 · Dual write admission and rollback rehearsal (#14628)

Проверенное лабораторное состояние на 2026-12-18 UTC. Оба процесса записи
(`chembl_target`, `composite_target`) независимо проходят
`require_acceptance=True` и `validate_target_write_admission` на действующем
допуске `configs/reference/iuphar/operational-admission.json`. Две
изолированные репетиции восстановления четырёх таблиц завершились успешно.
Производственное переключение **не включено** и остаётся решением владельца.

## Вердикты

| Контур | Вердикт |
| --- | --- |
| Лабораторный допуск `chembl_target` | `GO` |
| Лабораторный допуск `composite_target` | `GO` |
| Совместная лабораторная готовность | `GO` |
| Производственное переключение | `NOT_ENABLED` → итог готовности `NO-GO` |

Блокеры производственного GO: незакрытые #14624 (L2D), #14627 (полный цикл
записи), #14636 (полный запуск/откат выбранных контрактов), а также отдельное
решение владельца о cutover.

## Входы

- Исходный SHA артефактов `143ab7099570c7edadac617263260d08e115208e` (ветка `cursor_back/l2-rf113-admission-rollback-0148`).
- Профиль IUPHAR `2026.3.1/profile-gold-family-v3.1.json`, SHA-256
  `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`.
- Acceptance
  `438cc2bf299ab81830193e1892bf37c67b603e12c21670ce01bd6fd0a4f26f29`.
- Snapshot
  `2dcfde4b7790845383781b79e540b52ede0abf01def04a53cf952fd2c7bc0f1e`.
- Реестр `gold_family_approvals`
  `b172a2ed38ccdb32a5dbaca9c61d16d6694f3ca795fdfccf42f66cdc8b95eac8`.
- Контракты `3.7.0` / `1.7.0`. Authority допуска `issue-14009` до активации
  EX-014/EX-015.
- База сверки Flow A: `1b5892a6`.

## Матрица допусков

Файл [`admission-matrix.json`](admission-matrix.json):

- положительный сценарий: оба pipeline admitted;
- отрицательные: чужие назначения Composite, перепутанная пара, чужой
  `composite_contract` — запись отклонена;
- `production_cutover=NOT_ENABLED`.

Матрица миграции V30…V37: [`migration-matrix.json`](migration-matrix.json).

## Репетиции восстановления

Изолированные каталоги, исходные таблицы не менялись за пределами репетиции.

1. [`recovery-interrupt-switching_config.json`](recovery-interrupt-switching_config.json)
   — `stop-writers` → `switch-config` → `interrupt --after switching_config` →
   `rollback`. Readback четырёх таблиц и `config_sha256` совпал с pinned
   legacy baseline (`readback_equal=true`).
2. [`recovery-switch-tables-rollback.json`](recovery-switch-tables-rollback.json)
   — новый журнал, `switch-tables` до `active`, полный `rollback`, повторный
   readback совпал.
3. [`recovery-pointer-interrupts.json`](recovery-pointer-interrupts.json)
   — четыре прерывания в `switching_tables` и `rolling_back` до и после
   публикации `active-deployment.json`. До согласования журнала и активных
   корней обычная запись заблокирована; после перезапуска повтор идемпотентен,
   четыре таблицы совпали с исходными хешами и ключами.

Кандидатный baseline с RF-113 `release_pins` и `key_set_sha256`:
[`candidate-baseline.json`](candidate-baseline.json).

## Правило первого сбоя (#14024)

[`first-failure-verdict.json`](first-failure-verdict.json): частичный Composite
Silver без подтверждённой Gold-пары даёт `NO-GO` и требует новый изолированный
корень. Это включено в четырёхтабличную проверку RF-113 и не ослабляет
действующий recovery-контур.

## Решение владельца (черновик)

[`owner-decision-draft.json`](owner-decision-draft.json) — лабораторный GO по
обоим допускам, двум репетициям восстановления и четырём прерываниям указателя;
производственный cutover `NOT_ENABLED`.
Контрольные суммы всех файлов комплекта: [`SHA256SUMS`](SHA256SUMS).

## Ограничения

- Локальный комплект Flow A `l2-14615-14636-20261218T1051Z` не входит в
  tracked tree; воспроизведение выполнено штатными CLI/unit контурами.
- XLSX readback против квалифицированных производственных Delta не повторялся
  в этой задаче: использованы изолированные synthetic-пары для протокола
  отката и хешей.
- Действующий operational admission и производственные корни не переключались.
