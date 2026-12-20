# Привязка решений о рецепторах к исследовательскому профилю

Для #14819 версия `TC-RF-209-research-v1` подключает выводы #14818 к
неизменённым значениям `effective_subclasses` Gold v13. Профиль проверен на
базе `d171167656c317fbc581599fee356c9efa921e5b`. Модуль
`src/iuphar_target_class/receptor_decision_profile.py` работает только на чтение.

| Группа #14818 | Входы | Поддержан контекст | HOLD | Отклонена роль |
| --- | ---: | ---: | ---: | ---: |
| Исходные Receptor | 20 | 10 | 9 | 1 |
| Предложения перехода | 21 | 12 | 8 | 1 |
| Связанные случаи | 49 | 7 | 15 | 27 |
| Всего | 90 | 29 | 32 | 29 |

## Решение профиля

- `load_receptor_profile(root)` сверяет контрольную сумму `profile.json`,
  манифеста #14818, пяти файлов доказательств и четырёх источников репозитория.
  Для текстов нормализуются переводы строк CRLF в LF. Версии зафиксированы
  в `profile.json` и `reports/evidence/14818/manifest.json`. Изменение решения
  или состава требует новой версии после проверки входов.
- `validate(row)` принимает проекцию из 44 полей по списку
  `gold.projection_fields`. Эталон берётся из закреплённого среза #14818.
  Проверяются весь набор полей и привязка через
  `valid_effective_subclasses(row, accepted=expected)`, в том числе ключ
  мишени, компонент, таксон, accession, профиль, официальные поля и история
  класса. Пустое значение подгруппы допустимо. Пропуск самого поля или удаление
  исторического значения меняют эталонную проекцию и приводят к отказу.
- `project(row)` применим к 90 проверенным случаям. Только для 29 SUPPORT
  он выдаёт `supported_context` с наблюдением, ограничением, записью UniProt и
  версией. Предложенные значения родителя и подкласса туда не попадают.
  Для 32 HOLD и 29 REJECT возвращаются ссылка на решение и причина отказа.
  В `connection.json` ключом `decisions` служит `target_id`. После знака
  `#` в `review` указан ключ строки исходного CSV. У всех 15 конфликтов
  с официальным классом сохранён статус `OFFICIAL_CONFLICT`.
- Вход #14818 не содержит независимого допуска компонента и формы или
  подтверждённого изменения класса. Ни один из 90 случаев не получил
  `component_role_ref`, новую метку или разрешение на запись. Исторические
  значения сохранены, включая GPCR и подгруппу A у CHEMBL3875 при HOLD
  идентификации. Среди 90 проверенных ID 53 имеют пустой итоговый список,
  34 сохранили Other protein targets, два Catalytic receptors и один
  G protein-coupled receptors.
- `connect_receptors` требует полное множество из 176 уникальных ID.
  К 90 случаям добавлены 86 контрольных строк из #14620 без доступа к
  `project`. Все 20 исходных рецепторов входят также в контроль.
  В `rejected_controls` поимённо перечислены 20 отказов Hydrolase и 86
  отказов GPCR в партиях 44 и 42. Менялось только `effective_subclasses`
  в копиях. Вызов валидатора без эталонной проекции из #14635 этим профилем
  не заменён. Пропусков и необъяснённых решений нет.

## Повтор

Из корня полного дерева с зависимостями проекта достаточно сохранённого
среза. У CLI единственный результат в stdout. Физический вариант дополнительно
проверяет ID таблицы, версию и SHA-256 активной части Delta, число актуальных
строк и уникальность 9 142 ID. Затем из таблицы читаются поля проверяемого среза.

```powershell
$env:PYTHONPATH = "$((Get-Location).Path)/src"
$env:MYPYPATH = $env:PYTHONPATH
python -B -m iuphar_target_class.receptor_decision_profile --slice
$root = 'D:/github/BioactivityDataAcquisition'
$env:RF209_GOLD = "$root/reports/local/gold13-0025-a58d6f14/a2/full/data/output/gold/chembl/target"
python -B -m iuphar_target_class.receptor_decision_profile --gold $env:RF209_GOLD
```

Оба запуска воспроизвели `connection.json` побайтно. SHA-256 файла
`4aeba216880f4e1a8f48d4bbe9a671088e45b122be5e8a649109a8ddc8d95ca0`.
SHA-256 176 проекций до и после совпал с `gold-slice.jsonl`
(`1f42fe6bff37cdc3c3a275b59cfc982c402e560d3d5417a444d55e2f71e21b80`).
Хешируются строки компактного JSON в UTF-8 с отсортированными ключами
и LF после каждой строки в порядке `target_id`.

Локально прошли 187 проверок, включая физическое чтение при заданном
`RF209_GOLD`. Проверены все подмены, перестановка TSPO в обе стороны,
партнёры с общим лигандом, чужие ортологи, ошибочные ссылки и профили,
дубликаты, пропуск и обмен метками при одинаковых итогах.

```powershell
$src = 'src/iuphar_target_class/receptor_decision_profile.py'
$test = 'tests/unit/iuphar_target_class/test_receptor_decision_profile.py'
python -B -m pytest -q -o addopts= --tb=short $test tests/unit/iuphar_target_class/test_receptor_cohort_14818.py tests/unit/iuphar_target_class/test_receptor_groups.py tests/contract/test_target_candidate_decision.py tests/contract/test_target_effective_subclass.py
python -m ruff check $src $test
python -m ruff format --check $src $test
python -m mypy --strict --follow-imports=silent $src $test
```

Проверка охватывает исследовательский профиль и закреплённый вход Target.
Регрессия с чтением обеих таблиц и паспортом родителя остаётся в #14820.
