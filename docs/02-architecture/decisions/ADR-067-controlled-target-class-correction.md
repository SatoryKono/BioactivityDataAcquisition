Version: 1.1.0
Status: Accepted
Class: internal-published
Owner: SatoryKono / BioETL Team
Related: ADR-065, ADR-066
Issues: #14651 (TC-RF-203), #14615, #14616, #14617, #14652, #14676, #14677

# ADR-067 Controlled correction of target class and subclass assignments

## Context

L2D fills gaps in the Gold subclass remainder. It must not rewrite an already
assigned parent or subclass. Appendix A of the 2026-12-18 audit carries 67
parent-change proposals; 28 of them diverge from the official `iuphar_class`
and form a separate category. Candidate replay against a sealed projection
proves consistency of a row, not authority to correct a parent. Strict identity
binding remains owned by TC-RF-204 (#14617). Production writer cutover remains a
separate owner decision.

## Decision

Adopt the executable authority matrix in
`bioetl.domain.normalization.target_classification_correction` at rules version
`tc-rf-203-correction-1.0.0`.

### Operations and review statuses

| Kind | Codes |
| --- | --- |
| Operations | `FILL_MISSING`, `CORRECT_PARENT`, `CORRECT_SUBCLASS`, `REFINE_FAMILY`, `ANNOTATE_ROLE`, `ANNOTATE_ACTIVITY` |
| Review statuses (not operations) | `HOLD`, `REJECT` |

### Profile × operation × required roles

| Profile | Operation | Required roles | Precondition | Refusal |
| --- | --- | --- | --- | --- |
| L2D | `FILL_MISSING` | `write_admission` | previous class and subclasses empty | `REFUSE_NONEMPTY_ASSIGNMENT` |
| L3A | `FILL_MISSING` | `scientific_reviewer`, `write_admission` | previous empty | `REFUSE_NONEMPTY_ASSIGNMENT` |
| L3A | `CORRECT_PARENT` | `owner`, `scientific_reviewer`, `independent_reviewer`, `write_admission` | exact previous parent; atomic compatible subclass set | `REFUSE_PARENT_CORRECTION` / `CONFLICT_HOLD` |
| L3A | `CORRECT_SUBCLASS` | `scientific_reviewer`, `independent_reviewer`, `write_admission` | parent unchanged; previous subclass set exact | `REFUSE_SUBCLASS_CORRECTION` |
| L3A | `REFINE_FAMILY` | `scientific_reviewer`, `write_admission` | parent unchanged | `REFUSE_FAMILY_REFINEMENT` |
| L3A | `ANNOTATE_ROLE` | `scientific_reviewer` | annotation only | `REFUSE_ROLE_ANNOTATION` |
| L3A | `ANNOTATE_ACTIVITY` | `scientific_reviewer` | annotation only | `REFUSE_ACTIVITY_ANNOTATION` |

Unknown operations, unknown profiles, incomplete identity keys, missing
approvals, ambiguous inheritance, `supersedes` cycles, conflicts and review
`HOLD`/`REJECT` refuse the change and leave the previous qualified assignment.

### Decision binding

Every applyable decision binds: full identity key (`target_id`, `component_id`,
`taxon`, `accession`, `entity`), `snapshot_version`, `previous_class`,
normalised `previous_subclasses`, `decision_id`, `supersedes`, `rules_version`,
evidence hash, independent conclusion (required for corrections) and the role
approvals above. Parent change and dependent subclasses are one atomic
operation. On incompatibility keep the previous decision and record
`CONFLICT_HOLD`.

### Синхронизация рабочего подкласса в кандидате #15152

Дополнение от 2026-12-22 действует только для пары `4.0.0` / `2.0.0`
из [ADR-065](ADR-065-target-effective-subclass-projection.md). В этапе 1B
операция требует отдельной версии правил и допуска. Исполняемая матрица
`tc-rf-203-correction-1.0.0` продолжает отклонять её как `UNKNOWN_OPERATION`.

| Профиль | Операция | Обязательные роли | Условие | Отказ |
| --- | --- | --- | --- | --- |
| L3A | `SYNC_WORKING_SUBCLASS` | `scientific_reviewer`, `independent_reviewer`, `write_admission` | Скаляр меняется с `NULL` на единственную подтверждённую метку при неизменных классе и массиве | Отказ без записи при нарушении условий, `CONFLICT_HOLD` при конфликте |

При заполненном классе `FILL_MISSING` неприменима. При неизменном массиве
`CORRECT_SUBCLASS` по-прежнему возвращает `REFUSE_NO_SUBCLASS_CHANGE`.
Проверка `REFINE_FAMILY` не связывает прежнее значение скаляра с новым.
Профиль L2D остаётся ограничен заполнением пустого назначения.

1. Для каждого процесса и слоя берём `previous_class` из `effective_class`,
   `previous_subclasses` из декодированного `effective_subclasses` и
   `previous_working_subclass` из `target_working_subclass` одной строки
   [снимка #15101](notes/TC-RF-007-target-contract-migration.md).
   Сверяем идентификатор и версию таблицы, профиль и отпечаток снимка.
   При расхождении с состоянием перед применением отклоняем решение.
1. Помимо общих привязок выше, проверяем шесть полей реестра #15158
   (`target_id`, `entity_id`, `component_id`, `taxon`, `accession`,
   `form_sha256`), исходный статус, оба значения скаляра, версию правил
   и хеш профиля кандидата. Требуем положительное независимое заключение,
   допуск записи и вердикт `APPLY`. Проверки `supersedes` действуют полностью.
1. Родитель задан, совпадает с одобренным и совместим с меткой по каталогу.
   Исходный массив содержит ровно одну непустую метку, равную `approved_label`
   и `proposed_working_subclass`. Проверяем размер до нормализации.
   Условие `previous_working_subclass IS NULL` исключает как повторную запись,
   так и замену другого скаляра. Догадки, псевдонимы и выбор одного из
   нескольких элементов запрещены.
1. При допуске заполняем `target_working_subclass` и фиксируем
   `target_subclass_status = owner_approved` с основанием решения.
   Сохраняем `effective_class`, `effective_subclasses`, происхождение класса,
   `iuphar_*` и исходный `decision_status`. Проверяем совместимость
   `target_subgroup` с новым скаляром и очищаем устаревшую подгруппу.
1. Неразрешённый конфликт, сомнение в идентичности, `HOLD` или `REJECT`
   сохраняют прежнее состояние. Фиксируем причину и идентификатор основания.
   Последующие шаги каскада не могут повторить отклонённое решение.
   Для пересмотра нужны независимые доказательства и новый допуск.

### Official IUPHAR fields and the 28-mismatch category

Local inference never mutates `iuphar_class`, `iuphar_subclasses`,
`iuphar_target_id` or `iuphar_match_status`. The 28 candidates among the 67
parent-change proposals that diverge from the official parent are category
`OFFICIAL_PARENT_MISMATCH`. Subject review of those IDs is owned by #14652.
The cohort key digest for the 67 IDs is
`a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9`
(from #14650). Category membership alone never authorises a write.

### Replay, stale state and rollback

Replaying an already known `decision_id` without a new superseding decision is
refused. A new version may supersede a prior decision; cycles and self-edges
are refused. Rollback restores the last qualified build. Historical snapshots
are immutable. No parallel classifier is introduced. Addressability rules for
scoped re-application transfer to #14676 and #14677 before repeat-application
campaigns.

### Execution layers

| Concern | Layer |
| --- | --- |
| Authority matrix and binding checks | Domain: `target_classification_correction` |
| Candidate sealed-projection match | Domain: `target_subclass_candidate` (does not grant correction) |
| Writer admission / profile load | Composition + infrastructure runtime |
| Subject review of the 67 / 28 | Issues #14652 / #14650 inputs |
| Production cutover | Separate owner decision after #14657 |

## Consequences

- L2D remains fill-only: zero corrections of existing classes under L2D.
- L3A corrections are evaluable before any writer is armed.
- Official IUPHAR annotation stays invariant under local and L3A paths.
- Downstream packets (#14676, #14677, #14652) consume this matrix without
  inventing a second authority source.

## Alternatives rejected

- Allow L2D to correct a non-empty parent when a candidate match succeeds:
  conflates consistency proof with write authority.
- Mutate official IUPHAR fields in place: destroys provenance and breaks
  provider replay.
- Soft-fail missing approvals: fails open against the audit control of
  2026-12-18.
