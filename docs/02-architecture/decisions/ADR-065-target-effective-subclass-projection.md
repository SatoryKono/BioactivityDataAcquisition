Version: 1.3.0
Status: Accepted
Class: internal-published
Owner: BioETL Team

# ADR-065 Target effective subclass projection 1.3

## Context

The active Target contracts are standalone `3.7.0` and Composite `1.7.0`.
A classified row carries one effective subclass. The new policy changes the
meaning of that decision for Enzyme and Transporter and requires a major
contract pair under [ADR-036](ADR-036-gold-contract-versioning-policy.md).

## Decision

Publish candidate contracts standalone `4.0.0` and Composite `2.0.0` with
`effective_subclass_projection_version = 1.2.0` and a physical family-catalog
fingerprint. A previous V37 table and a candidate table are distinguishable
even when both have zero rows.

- For Enzyme, multiple scoped, reconciled top-level EC categories qualify as
  `Multifunctional`. Use the applicable reviewed reaction decision when the
  reported codes describe a transfer of the same reaction.
- For Enzyme and Transporter, multiple exact memberships with distinct concrete
  subclasses qualify as `Multifunctional`. Prefer a concrete subclass over a
  confirmed generic Other Protein membership.
- Keep the parent class and independent catalyst status and evidence. Qualify
  the four provider scalar columns through the extended reference profile.

## Кандидат #15152, этап 1A от 2026-12-22

Для #15151 используем пару `4.0.0` (Target) и `2.0.0` (Composite Target).
Вариант A сохраняет [ADR-068](ADR-068-multidimensional-target-taxonomy.md).
Если доказательств класса нет, `effective_class` и `target_working_subclass`
остаются `NULL`. При известном классе и недоказанном рабочем подклассе
сохраняем класс и исходный массив. Рабочий подкласс остаётся `NULL`.
Шаг 8 в #15156 регистрирует причину и ID. Он не присваивает
`Other Protein Target`, `Uncharacterized proteins` или статус `fallback`
из-за отсутствия данных. Реальные назначения `Other Protein Target`
по подтверждённым основаниям сохраняются.

Пара `3.8.0` / `1.8.0` отклонена по ADR-036. Помимо изменения правил
проекции Enzyme и Transporter, кандидат расширяет закрытый набор статусов
рабочего подкласса значением `owner_approved`. Потребитель `3.7.0` может
отвергнуть такую строку даже при неизменных типах колонок. Состояние
`decision_status` источника остаётся независимым от допуска рабочего подкласса.

Для кандидата действуют [дополнение к ADR-067](ADR-067-controlled-target-class-correction.md)
и [порядок миграции](notes/TC-RF-007-target-contract-migration.md).
Выбор версии не активирует профиль. Действующая пара, допуск и маршруты
повторного воспроизведения сохраняются до отдельного решения по #15159.

## Migration and rollback

Run both contract pairs on separate storage roots and preserve versioned
read-only access to the old pair for at least two releases. Record the source
revision, release, profile and catalog fingerprints, all four Delta identities,
versions, and exports. Confirm the parity checks, more than 90% consumer
adoption and at least 24 continuous hours without critical DQ alerts before
production cutover, under the scoped Target exception accepted by the owner
on 2026-12-22 in [ADR-036](ADR-036-gold-contract-versioning-policy.md).
Record the actual observation interval; all other migration and rollback
requirements remain applicable.

Rehearse switching and restoring all four standalone and Composite Silver and
Gold pointers with the matching configuration. Restore the previous deployment
if contract validation failures exceed baseline by 30%, a critical BI smoke
test fails, or more than 5% of batches hard-fail DQ. Production cutover date is
pending.


## Composite 2.0 RF-117 source compatibility

On 2026-12-23 the owner approved `channel_priority` as an additional
`effective_source` only for candidate Composite Gold `2.0.0`. The canonical
`ion_channel_over_enzyme` rule retains Ion Channel when supported channel and
enzyme evidence conflict. Its original source disposition, subclass decision,
official fields and EC axis stay governed by their existing validators. The
Composite V4 classifier retains the actual rule witness, candidate classes and
bound target/provider/profile scope in `target_subclass_evidence.channel_priority`.
The full source replay and accepted decision seal verify this proof before
compaction. The compact contract checks the proof against its persisted row.
A new independently supported source conflict follows the same validation.

The same-input isolated RF-117 reproduction of legacy Composite Gold `1.7.0`
is allowed to retain the documented `BLOCKED` result for exactly the four
observed rows rejected by its closed source vocabulary. Legacy Composite
`1.7.0` remains unchanged. This exception applies to the legacy Gold
reproduction only. The qualification still requires the full candidate pair,
remaining parity and physical controls, independent scientific admission,
consumer and DQ gates, and the rollback of all four authenticated pointers.
