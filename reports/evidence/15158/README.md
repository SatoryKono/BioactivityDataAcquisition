# RF-003: квалифицированное применение 979 решений владельца

Issue #15158. Вердикты взяты из замороженного реестра
`configs/reference/iuphar/candidate-v4/owner-decisions-v1.jsonl`
(SHA-256 `f2ac082aecc470344e11dec4d7bc8966b8b998ef2fbadf73ad02a362f7aeb76e`)
по указанию владельца `OWNER-INSTRUCTION-2026-12-24`. Протокол
`owner-review-ai-v1` не применялся.

## Именные вердикты

| Вердикт | Число | Основание |
| --- | ---: | --- |
| APPLY | 848 | SYNC 578, CORRECT 152, REFINE 8, ANNOTATE_ACTIVITY 110 |
| HOLD | 127 | 65 конфликтов статуса, 55 NO_OP Multifunctional, 6 UNIPROT_IDENTITY_HOLD, 1 ADR-066 `CHEMBL5725068` |
| REJECT | 4 | UNIPROT_IDMAPPING_ABSENT |

Поименный журнал: `qualification-ledger.jsonl`
(SHA-256 `4e0d078c22b788729ac0e26869fdd959438a37a39f447d8d1863898d07c9fe26`).
Для каждой записи сохранены `previous_class`, `previous_subclasses`,
`decision_id`, `supersedes`, роли и маркер `blocked_evidence` для HOLD/REJECT.

Контроль: `CHEMBL3255` → `Basic leucine zipper domain TFs`.
Все 113 строк `Multifunctional` сохраняют скаляр; специфичная метка
фиксируется операцией `ANNOTATE_ACTIVITY` по ADR-066.
`CHEMBL5725068` удержан: живой EC имеет статус `conflicting_activity_name`.

Десять RF-112: шесть `HOLD` / `UNIPROT_IDENTITY_HOLD` и четыре
`REJECT` / `UNIPROT_IDMAPPING_ABSENT`. Для каждого отказа в evidence
записывается `owner_review_hold.blocked_evidence`.

## Привязка формы

`identity-forms.jsonl` содержит живые формы ChEMBL для всех 979 ID.
SHA-256 `component_descriptions` совпал с `form_sha256` реестра для 979/979.
Применение проверено на подписанном before-state реестра и этих формах:
848 APPLY прочитаны обратно, `decision_status` и `iuphar_*` не менялись,
устаревший `target_subgroup` сброшен у `CHEMBL3255`.

Физические Delta-таблицы #15101
(`data/campaigns/target-classification-15101/output`) в этой среде отсутствуют.
Свежий пересчёт V4 не подменяет подписанный before-state: устаревшая строка
получает `CONFLICT_HOLD` и не возвращает старую метку.

## RF-117

Согласованное исключение #15159
(`RF117-LEGACY-GOLD-EXCEPTION-2026-12-23`): исторический Composite Gold 1.7
фиксируется как документированный **BLOCKED**, не PASS. Контракт 1.7 сохранён.
Полный физический пересчёт четырёх таблиц в этом выпуске не выполнялся.

## Исторические байты

- `reports/evidence/14804/decisions.csv`:
  `255167c7d473d4e3948a8149ef7f43f81c72d016f6ce2e395ebb941428d91094`
- `reports/evidence/14808/README.md`:
  `5df290c218bd7da18682a5b895d20e259fd5e0d58b0df3c17f421c0e1c39cb42`
