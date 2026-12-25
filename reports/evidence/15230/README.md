# Физическая квалификация каскада RF-004 / RF-006 (#15230)

Финальный этап после слияния реализации #15155 (`09961517`) и #15156
(`c6297c9c`). `qualification_status=PENDING`. Исторический
`reports/evidence/15101/passport.json` и утверждённый манифест
`reports/evidence/15153/control-criterion-v1/` не переписывались.
Производственный default остаётся Target `3.7.0` / Composite `1.7.0`.
Cutover и production writes в этой задаче не выполняются.

Реализация #15231/#15232 и реестровые сверки не являются физической
приёмкой. Физический остаток #15155 и #15156 перенесён в #15230.

## Закреплённые кандидатные таблицы #15159

Каталог `data/campaigns/target-classification-15101/output` содержит
кандидатные Delta с ветки `cursor_back/15159-qualification-prep-b078`
(коммит `a4a6acb639`). Это не исторические UUID паспорта #15101.
Синтетика не создавалась. Идентичность — UUID, Delta version и SHA-256
активных Parquet, не число строк.

| Поверхность | UUID | version | rows | keys SHA-256 LF |
| --- | --- | --- | --- | --- |
| Target Silver `silver/chembl/target` | `df3a296a-1664-452f-9982-87b87b844a32` | 22 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Target Gold `gold/chembl/target` | `c78e694f-1733-454c-bfc4-70b5d50422b0` | 11 | 9142 | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |
| Composite Silver `silver/composite/target` | `0d2303fa-3a84-4c1f-aaac-9c36b371bd79` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Composite Gold `gold/composite/target` | `2252ee8f-7b9c-4720-a832-dffe0277630b` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |

`gold/composite.target.csv` — 10714 строк. Проекции
`silver/composite/target_classification` и
`gold/composite/target_classification` в этом каталоге отсутствуют и не
использовались как полный Composite.

Исторические #15101 UUID `459c236d-0274-4fc3-9287-a092625ae9be` /
`c7398de6-1602-4a86-a1df-894efa019ce7` на этих путях не совпали.
Контрольные native Silver 1000 / Gold 922 кампании
`chembl-target-1000-20261214T062439Z-verified` в этом checkout отсутствуют.

## Что подтверждено реестрами

По опубликованным реестрам подтверждены 27/383, манифест
`d3b680a1eadc35d10de33f0ee0492ddfe51dd3082b7e6fb521c4a275af8f9c54`,
309 пар, 71 ID, 10 RF-112, 1 694 шага 7, 43 Gold, 1 572 Silver-only,
431/401 и манифест RF-005
`c657d5d3878d4496236aa57cee28058c17e86add906a506ecdd83ce189b2eac7`.
Историческое множество AUD-017 27→26/25 сохраняет
`MISSING_AUTHENTICATED_COHORT`.

## Физический readback кандидатных таблиц

Поимённые CSV: `physical-27-target-silver.csv`, `physical-383.csv`,
`physical-309.csv`, `physical-71.csv`, `physical-1694.csv`,
`physical-gold-43.csv`, `physical-silver-1572.csv`, `physical-431.csv`,
`physical-401.csv`. Числа и disposition — в `qualification-receipt.json`.

До шага 8 Composite Gold на знаменателе 9142: заполненный
`effective_class` 8515, `target_working_subclass` 7865. Порог ≥9121/9142
не выполнен. Fallback / HOLD / NULL в порог не входят. Порог standalone
≥85/103 требует native control Silver 1000 и остаётся BLOCKED.

XLSX readback четырёх кандидатных таблиц выполнен локально в
`reports/local/15230-xlsx/` (в git не коммитится): ID и
`target_working_subclass` восстанавливаются. Четыре метрики на полных
10714/9142 посчитаны; срезы 1000/922 BLOCKED.

Полный Target Silver, 383 ID: 159 `COMPATIBLE_PAIR`, 93
`VARIANT_B_ACCOUNTING`, 65 `GENERIC_OFFICIAL`, 51 `NULL_HOLD`, 10
`UNRESOLVED_ARRAY_SCALAR`, 5 `MISSING_SCALAR`. Native control для 27 ID
отсутствует; на полном Silver 27 ID: 18 совместимых, 6 generic official,
3 Variant B. Глобально на Target Silver/Gold остаются 69 строк
`MISSING_SCALAR` / `UNRESOLVED_ARRAY_SCALAR` / `DIFFERENT_SPECIFIC_LABEL_HOLD`.

Доля шага 7 на 1694 ID: исторически 1694/10714, сейчас шаг 7 у 1090/10714.
Batch-инвариантность 1/100/1000/full не запускалась. 43 Gold: 21
расхождение с реестром (исторический RETAIN стал Variant B fallback).
1 572 Silver-only: 11 `KNOWN_PARENT_NULL_SUBCLASS` теперь имеют рабочий
подкласс. 431: 428 с рабочим подклассом, 3 both-null. 401: 398 / 3.

71 ID: подписанный APPLY, физически все 71 — `CONFLICT_HOLD` /
`OWNER_REVIEW_HOLD` / `MISSING_L3A_ADMISSION`. 10 RF-112: причина и
`blocked_evidence` сохранены, owner APPLY повторно не применён.
CHEMBL2669: standalone Gold — Variant B fallback; Composite Gold —
`Enzyme` / `Regulatory enzyme subunit`. CHEMBL5500294/5500295/3390824 —
`INCOMPLETE_IDENTITY_KEY`, fallback не присвоен. CHEMBL2065 на полном
Silver — `Enzyme` / `Hydrolase`; в Gold отсутствует. CHEMBL1075094 —
`Other Protein Target` / `Other protein targets`.

Replay `3.7.0` на аутентифицированных одинаковых входах не выполнен:
Bronze cache в checkout отсутствует. RF-117 — только `BLOCKED` по
`RF117-LEGACY-GOLD-EXCEPTION-2026-12-23`, не PASS. Репетиция отката
принадлежит #15159 и здесь не объявляется выполненной.

## BLOCKED / невыполненный остаток приёмки

- исторические Delta #15101 по UUID/version/Parquet паспорта;
- native control 1000/922 и порог standalone ≥85/103;
- Composite Gold ≥9121/9142 до шага 8;
- изолированный batch 1/100/1000, перестановка строк и replay на
  аутентифицированных Bronze/профилях;
- same-input replay `3.7.0` с receipt;
- четыре метрики на контрольных срезах 1000/922;
- физический 27 на native control (сейчас прочитан только полный Silver);
- 0 несовместимых/неизвестных меток глобально;
- совпадение ожиданий реестров 43 Gold и 1 572 Silver-only;
- 71 ID: подписанный APPLY на физических таблицах не подтверждён;
- независимое научное заключение #15159;
- `qualification_status` остаётся `PENDING`.

Пока любое обязательное условие не принято, задачу не закрывать.
Ссылку на этот пакет передать в #15159 и epic #15151 после публикации
ветки. PR с `Closes #15230` не открывается.

## Повтор сверки

```text
python -m tests.unit.iuphar_target_class._physical_qualification_15230
pytest tests/unit/iuphar_target_class/test_physical_qualification_15230.py
```
