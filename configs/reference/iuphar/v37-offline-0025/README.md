# Локальная квалификация V37 на Gold v13

Профиль для ChEMBL 37 и IUPHAR 2026.3.1 продолжает v37-offline-005.
Суффикс 0025 обозначает целевой порог. Он пока не достигнут.
В двух независимых запусках на одном срезе Silver из 10 714 строк
число заполненных effective_class выросло с 9 099 до 9 114 из 9 142.
Осталось 28 пропусков при допустимых 22. Изменений прежних классов нет.

## Границы применения

Все 15 записей в evidence-0025.json имеют статус AI review без
утверждения человеком. Поле approved_class относится только к проверке
профиля в изоляции. В шаблоне acceptance равен null.
Для отдельной локальной копии пройдена проверка RF-008 на 22 эталонных
примерах. Дополнительно сверены 90 утверждённых классов в Silver, из
которых 70 присутствуют в Gold. Новые 15 назначений не входят в эти
112 контрольных строк. Локальная квитанция зависит от запуска и его путей.
Она не входит в шаблон и не подтверждает научную точность новых решений.
Профиль не подключён к штатному обогащению.

Существующая логика V37 использует точную тройку из target_id, таксона
и единственного первичного accession. Решения применяются в отсутствие
официального класса и конфликтующих идентификаторов. Прежние отвергнутые
предложения Receptor.Nuclear receptor для CHEMBL4096 и CHEMBL4296006
заменены в копии справочника. Обе мишени были без класса. Предыдущие
ссылки сохранены в v37-offline-005. У ATF2 прежняя гипотеза о ядерном
рецепторе также отвергнута. Для RPL9 проверены компонент и HGNC.

| ID в журнале | Число | Основание индивидуального решения |
| --- | ---: | --- |
| V37-025-TF | 5 | Связывание ДНК или РНК и регуляторная роль |
| V37-025-FUNCTION | 6 | Конкретная структурная роль, связывание или образование комплекса |
| V37-025-ORTHO | 2 | Ортология 1:1, проверка цепи и сохранения ферментативной функции |
| V37-025-B55 | 1 | Регуляторная субъединица с сохранёнными интерфейсами |
| V37-025-NLK | 1 | Ассоциация с NLK и функциональный опыт с вариантом FAM222B |

Это закрытый список для контрольного среза. Общие названия белков,
перенос роли отдельного домена и совпадение символов не активируют эти
решения. Идентификатор компонента и хеш последовательности входят в
доказательства. Перед применением к иной версии данных нужна повторная
сверка этих атрибутов. У новых решений сохраняется source_unavailable
для официального источника. Оба ферментативных подкласса не определены.

## Сборка в новом каталоге

```powershell
$src = 'configs/reference/iuphar/2026.3.1/sources'
$inputDir = 'configs/reference/iuphar/v37-offline'
$candidate = 'configs/reference/iuphar/v37-offline-0025'
$dest = 'reports/local/v37-replay-0025'
python -m scripts.engineering.qa.iuphar_snapshot_build `
  --acquisition "$src/acquisition/acquisition.json" `
  --acquisition-sha256 bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02 `
  --coverage "$src/coverage/coverage.json" `
  --coverage-sha256 b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e `
  --matching-policy-version hgnc-uniprot-reviewed-target-class-v3 `
  --supplemental-csv-dir "$src/reviewed" `
  --reviewed-inputs "$candidate/reviewed-inputs.json" `
  --reviewed-inputs-sha256 7659eb2b2dd599f26f762825c96bcc19ad1a8357e9ffee1b7d0d4c3ab258e91e `
  --gold-family-approvals "$inputDir/gold-family-approvals-v3.1.json" `
  --gold-family-approvals-sha256 516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce `
  --output-dir $dest
if ($LASTEXITCODE -ne 0) { throw 'Snapshot build failed' }
Copy-Item -LiteralPath "$candidate/profile-offline.template.json" -Destination "$dest/profile-offline.json"
Copy-Item -LiteralPath "$inputDir/evidence.json" -Destination $dest
Copy-Item -LiteralPath "configs/reference/iuphar/v37-offline-005/evidence-005.json" -Destination $dest
Copy-Item -LiteralPath "$candidate/evidence-0025.json" -Destination $dest
```

Загрузите profile-offline.json через load_profile с require_acceptance=False.
Проверку сборки, ограничений идентичности и отказа в рабочем допуске
выполняет tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py.

SHA-256 профиля `f3d343b48f8f18557d3348f63d69c5cd8b391a68af5031b4fe6d2e5b0c0f5527`.

SHA-256 снимка `ee5eb4619f04f42072366054db24b6e60c2d478bf6dedb758ed3a77d56e83627`.
