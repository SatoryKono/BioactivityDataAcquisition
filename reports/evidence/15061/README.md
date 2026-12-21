# Класс для 22 мишеней только с подклассом

В `reports/evidence/15051/assignments.csv` у 22 ID остатка RF-005c
есть конкретный подкласс и `parent=NULL`. Для каждого ID класс
восстановлен по канонической таксономии уже назначенного подкласса.
Подклассы не менялись. У 21 ID без подкласса и без родителя статус
сохранён.

| Подкласс | Класс | ID |
| --- | --- | ---: |
| Translocase | Enzyme | 5 |
| Transferase | Enzyme | 3 |
| Hydrolase | Enzyme | 3 |
| Isomerase | Enzyme | 1 |
| Oxidoreductase | Enzyme | 1 |
| Lyase | Enzyme | 1 |
| Ligand-gated ion channels | Ion Channel | 1 |
| RNA-binding proteins (RBPs) | Other Protein Target | 2 |
| Zinc finger TFs | Other Protein Target | 3 |
| Intermediate filament proteins | Other Protein Target | 1 |
| Ribosomal proteins | Other Protein Target | 1 |

Итого: Enzyme 14, Ion Channel 1, Other Protein Target 7.

После назначения паспорт покрытия Gold v13:

- класс и подкласс: 9 121 / 9 142
- только подкласс: 0
- ни класса, ни подкласса: 21

## Как читать результаты

- В `assignments.csv` одна строка на каждый из 22 ID. Поля `subclass`,
  `source_step`, `source_basis` и `uniprot` скопированы из снимка #15051.
  Поле `class` — назначенный родитель. Поле `basis` называет словарь
  таксономии: `EC_ENZYME_SUBCLASS_LABELS`, `OFFICIAL_SUBCLASS_CLASSES`
  или `LOCAL_OTHER_PROTEIN_LABELS`.
- В `passport.json` числители, знаменатель и SHA-256. Для списков ключей
  используется сортировка строк ID с LF после каждого ключа. Файлы
  репозитория хешируются с LF.

Ферментные подклассы из семи меток EC дают Enzyme. Подкласс
Ligand-gated ion channels даёт Ion Channel. Остальные четыре подкласса
входят в локальный словарь Other Protein Target.

Рабочие таблицы, RF-112 и квалификация L2D в этот пакет не входят.
Точность назначения не измерялась.

## Повтор

```text
python -m pytest tests/unit/iuphar_target_class/test_subclass_class_15061.py
```

Автономный тест сверяет 22 ID со снимком #15051 и каноническими
словарями, не требуя доступа к Gold parquet.
