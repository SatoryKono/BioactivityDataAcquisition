# Исследовательский профиль V37 с порогом пропусков 0,5%

Версия для изолированного пересчёта chembl_target 3.7.0 на GtoPdb
2026.3.1 и UniProtKB 2026_04. Требуется пустое поле acceptance. Для
операционного запуска профиль непригоден. Базовый профиль v37-offline
и официальный снимок сохранены.

## Сборка из корня проекта

Выберите новый путь для $dest. Команды PowerShell используют среду BioETL.

```powershell
$src = 'configs/reference/iuphar/2026.3.1/sources'
$inputDir = 'configs/reference/iuphar/v37-offline'
$candidate = 'configs/reference/iuphar/v37-offline-005'
$dest = 'reports/local/v37-replay-005'
python -m scripts.engineering.qa.iuphar_snapshot_build `
  --acquisition "$src/acquisition/acquisition.json" `
  --acquisition-sha256 bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02 `
  --coverage "$src/coverage/coverage.json" `
  --coverage-sha256 b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e `
  --matching-policy-version hgnc-uniprot-reviewed-target-class-v3 `
  --supplemental-csv-dir "$src/reviewed" `
  --reviewed-inputs "$candidate/reviewed-inputs.json" `
  --reviewed-inputs-sha256 991552b6d753127a50e5a8d9283b110d8b03a62b617a9af4a5353fd96e1b52b2 `
  --gold-family-approvals "$inputDir/gold-family-approvals-v3.1.json" `
  --gold-family-approvals-sha256 516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce `
  --output-dir $dest
if ($LASTEXITCODE -ne 0) { throw 'Snapshot build failed' }
Copy-Item -LiteralPath "$candidate/profile-offline.template.json" -Destination "$dest/profile-offline.json"
Copy-Item -LiteralPath "$inputDir/evidence.json" -Destination $dest
Copy-Item -LiteralPath "$candidate/evidence-005.json" -Destination $dest
```

Загрузите profile-offline.json через load_profile с require_acceptance=False
и SHA-256 `4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477`.
Хеш snapshot.json равен `a476ffffe35a670c311471b3cb132bb241f3f946d9273031d38409ad6e3c43e5`.
Проверка воспроизводимости сборки и отказа в рабочем допуске выполняется
в tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py.

## Решения и ограничения

В evidence-005.json приведены 41 индивидуальное решение, источники и
возражения. Ссылки включают SHA-256 файла и идентификатор решения.
Поле approved_class обозначает выбор для проверки. Все решения прошли
AI review. Утверждение человеком и допуск RF-008 отсутствуют.

Сопоставление использует существующий ключ target_id, taxonomy_id и
единственный первичный UniProt accession. Остальные признаки и хеши в
реестре документируют исходное наблюдение. Смена входного релиза,
компонента или функциональной аннотации требует новой оценки.
Правила ниже служат основаниями индивидуального решения. Профиль
не распространяет их автоматически на новые белки.

| Группа | Добавлено | Основание |
| --- | ---: | --- |
| redox-core | 8 | EC комплекса и подтверждённая роль цепи в переносе электронов или связывании субстрата в каталитическом ядре |
| structural-regulator | 15 | Конкретная структурная или регуляторная роль с проверкой альтернатив |
| orthology | 2 | Перенос класса MDM2 и поддержка функционального заключения по KIF6 |
| auxiliary-dcn | 3 | Установленная вспомогательная роль DCNL2, DCNL4, DCNL5 по EC 2.3.2.32 |
| individual-function | 13 | Функциональные опыты и идентификация цепи или изоформы |

Только MDM2 собаки использует origin=ortholog. Остальные записи используют
manual_review как код индивидуального решения. У CHEMBL3308996 и CHEMBL5069362
отклонённые ранее гипотезы о ядерных рецепторах заменены на функциональные
заключения. Обе исходные effective_class были пусты.

В контрольном срезе от 16 декабря 2026 года два полных запуска на 10 714
строках Silver дали одинаковые 9 142 строки Gold. Заполненность выросла
с 9 058 до 9 099. У 11 из 41 дополнительных решений сохранился статус
requires_review, включая девять расхождений с названием активности и
два неоднозначных сопоставления. Для них подтверждён только локальный
верхний уровень в рамках исследования. Данные Delta в профиль не входят.
