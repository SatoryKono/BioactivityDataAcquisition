# Соответствие десяти осей B.1 и семи признаков плана (TC-RF-211)

Issue: #14843 (атомарная подзадача 1/3 родителя #14658).
Основание: ADR-068 v1.2.0 (`ADR-068-multidimensional-target-taxonomy.md`),
инвентарь RF-211 (`reports/evidence/target-gold-v13/rf211-taxonomy-inventory.md`),
влитые PR #14761, #14773, #14779.

Входы и хеши (blob SHA на main `114f0ba506d6fd81818bde5c24a1e78916890e2a`):
- ADR-068: `9da273835cade1b8823d209d7943ecbfb5768b61`
- rf211-taxonomy-inventory.md: `71dbe92c421c42fc69577f4347aca0922ea593ee`
- target_classification_contract.py: `f425d0f8033f016022984d6810e0bb8e37770c4a`
- Gold v13: 9 142 мишени, Delta ID `1ae0e175-045e-418f-b537-e6623be4aabb`,
  версия 13, ID SHA-256 `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf`

Пять фармакологических родителей сохраняются неизменными: Enzyme, Receptor,
Ion Channel, Transporter, Other Protein Target. Дополнительная роль или
контекст родителя автоматически не меняют. Новые физические столбцы не
вводятся; недостающие значения — ссылкой на неизменяемый реестр
(IUPHAR, EC, GO), а не дублирующим текстовым столбцом.

## Таблица соответствий

| Ось B.1 | Решение | Целевые ключи | Уровень сущности | Кратность | Источник | Допустимое отсутствие | Существующее поле |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `provider` | сохранение | provider dump | target | 1 | ChEMBL entity provider, закреплённый снимок IUPHAR | NOT_NULL | YAML `provider`; столбца Gold нет |
| `pharmacology` | сохранение | `effective_class` | target | 1 | разрешение BioETL, ADR-067 | отсутствующий класс остаётся незаполненным, не равен Other Protein Target | `effective_class` |
| `family` | сохранение, подсемейство — дочерняя метка | `effective_subclasses` | target | 0..n | каталог семейств IUPHAR | EMPTY при неразрешённом семействе | `effective_subclasses` |
| `function` | разделение с катализом | `target_xref_go_function` | component | 0..n | GO Molecular Function cross-ref | unknown sentinel, отличим от доказанного отсутствия | `target_xref_go_function` |
| `catalysis` | разделение | `ec_assignment_status` + номера EC | component | 1 + 0..n | реестр EC, UniProt | `unknown` отличим от пустого списка EC | `ec_assignment_status`, `ec_evidence`, `target_ec_numbers` |
| `role` | сохранение отдельной логической ссылкой | логический `component_role_ref` | component | 0..1 | версионированная проверка компонента и формы в этой мишени | unknown без применимой проверки; несовпадение компонента/формы роль не даёт | выделенного столбца нет; `target_subgroup` — историческая подгруппа, роль из неё не выводится |
| `gating` | сохранение | логический `gating_mechanism` | target | 0..1 | аннотация gating IUPHAR | NULL, если не ионный канал | выделенного столбца нет; `effective_subclasses` не переиспользовать |
| `process` | сохранение как часть контекста | `target_xref_go_process` | target | 0..n | GO Biological Process cross-ref | EMPTY или unknown sentinel | `target_xref_go_process` |
| `location` | сохранение как часть контекста | `target_xref_go_component` | target | 0..n | GO Cellular Component cross-ref | EMPTY или unknown sentinel | `target_xref_go_component` |
| `provenance` | сохранение | конверт доказательств (evidence envelope) | assignment | 1 | источник, слой, версия, проверка | NOT_NULL для сохранённого назначения | `effective_source`, `decision_status`, `classification_evidence_refs` |

Объединений осей нет: каждая ось B.1 сохраняется отдельно, `function` и
`catalysis` разделены, контекст разделён на `process`, `location` и условия
наблюдения (условия наблюдения остаются в `provenance` и доказательствах
проверки). Переиспользование существующего столбца под другую семантику —
ошибка ревью.

## Соответствие семи признакам плана

| Признак плана | Ось B.1 | Связь |
| --- | --- | --- |
| семейство | `family` | `family_contains_subfamily` |
| подсемейство | `family` (дочерняя метка) | хранится через `effective_subclasses` и каталог семейств, не второй родитель |
| молекулярная функция | `function` | GO MF, отделена от каталитического статуса |
| каталитический статус | `catalysis` | `catalytic_status_binds_ec_reaction`: статус связан с реакциями EC через `target_ec_numbers` и `ec_assignment_status`; пустой список EC не доказывает отсутствие катализа |
| роль компонента | `role` | `role_does_not_replace_parent`: роль в комплексе официальный класс не замещает |
| механизм активации | `gating` | применим к ионным каналам, NULL вне их |
| контекст | `process` + `location` + `provenance` | `context_splits_process_location_observation`: процесс, локализация и условия наблюдения разделены |

Оси `provider` и `pharmacology` признаками плана не являются: `provider` —
идентичность источника, `pharmacology` — фармакологический родитель
`effective_class`, сохраняемый отдельно от семи признаков.
`provenance_binds_assignment`: каждое назначение несёт свой конверт
происхождения.

## Примеры и отрицательные случаи

- TRPM7 `CHEMBL1250412`: родитель Ion Channel; семейства TRP и ChaK —
  контекст, родителя не меняют.
- Регуляторная субъединица PPP1R10 `CHEMBL5725163`: роль субъединицы
  официальный класс не замещает; без применимой проверки роль unknown.
- Эндогенный лиганд IL5 `CHEMBL1169600`: родитель Other Protein Target;
  цитокиновая идентичность новым родителем не становится.
- Белок с несколькими функциями HSD3B1 `CHEMBL1958`: родитель Enzyme,
  несколько номеров EC при одном родителе.
- Каталитический рецептор `CHEMBL5169215`: активность киназы и родитель
  Receptor сохраняются одновременно (положительный сценарий).
- Отрицательный сценарий: историческое значение `target_subgroup` само по
  себе роль компонента не даёт; повтор семантики существующего столбца
  отклоняется.

## Границы

Изменения данных исключены: записи Gold/Silver — 0, новых физических
столбцов — 0, accepted_gain — 0. Перечень осей и типов связей передаётся в
#14659 и #14660. ADR с решением владельца и маршрут обратной совместимости —
подзадачи #14844 и #14845.
