# Проверка физического пересчёта Gold v21

Команда `iuphar-gold-rehearsal` повторяет классификацию 9142 текущих мишеней из Gold v21 на входных полях Silver v79. Для каждой строки вызывается штатный адаптер указанной версии BioETL. Он заново загружает принятый профиль и проверяет его receipt перед каждым из двух прогонов. Реестр независимых решений #13802 задаёт границу разрешённых изменений и ожидаемое доказательство для каждого из 323 новых назначений. Единственное допустимое изменение статуса при пустом классе относится к CHEMBL6066916 с двумя разными обозначениями гена в первичном компоненте.

## Запуск

Потребуются окружение Python проекта, принятый профиль v3 с receipt в его штатном расположении, ранее зафиксированные неизменённые физические деревья Gold и Silver и свободное место для двух копий Gold. Из корня checkout в PowerShell укажите каталоги исходного снимка. До пересчёта команда `baseline` проверяет SHA-256 обоих деревьев, UUID, версии Delta и исходные счётчики.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
$gold = 'reports/local/iuphar-exchanger-v31-copy/candidate/gold'
$silver = 'reports/local/iuphar-exchanger-v31-copy/candidate/silver'
python -B -m scripts.ops iuphar-gold-rehearsal baseline --gold $gold --silver $silver --out reports/local/gold-v3-baseline
```

В принятой квалификации RF-008 проверены профиль `3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe` и receipt `800c7640b57c466ef29370e63b248a1a1ba58131aa46d06a8fe8349ffc5b9e65`. Запускайте команду из checkout с этим CLI и опубликованными данными. В `$kernel` укажите путь к чистому checkout квалифицированной ревизии. Один вызов `rehearse` дважды классифицирует все строки Silver, соответствующие текущим Gold ID. Каждый раз Delta writer сохраняет полную историю Gold в отдельную копию, записывает v22 и читает версии 21 и 22 этой копии. При ручном повторе команды укажите новый каталог `--out`.

```powershell
$revision = '65d60a425e8e6131474f84bf89f8ccf5b8f0ecb6'
$profileSha = '3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe'
$profile = 'configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json'
$scope = 'data/iuphar_target_class/gold-qualification'
python -B -m scripts.ops iuphar-gold-rehearsal rehearse --repo $kernel --gold $gold --silver $silver --approvals "$scope/independent/approvals.json" --review-exceptions "$scope/rehearsal/review-exceptions.json" --expected-revision $revision --profile $profile --profile-sha256 $profileSha --out reports/local/gold-v3-rehearsal
python -B -m scripts.ops iuphar-gold-rehearsal verify-report --report reports/local/gold-v3-rehearsal/result.json
```

Опция `--repo` указывает корень проверяемых исходников. Для отдельного checkout укажите абсолютный путь к зарегистрированному Git worktree того же проекта. Профиль, таблицы и реестры должны находиться внутри checkout запуска или выбранного worktree. Для `verify-report` допустим файл внутри checkout запуска, включая `reports/local`. Результаты `baseline` и `rehearse` пишутся в новый каталог внутри `reports/local` checkout запуска. По умолчанию используется текущий каталог. Опции `--approvals` и `--review-exceptions` позволяют передать содержательно идентичные копии реестров. CLI сверяет хеш каждого файла с опубликованным константным значением. При расхождении класса, признаков, доказательства или источника команда завершится с ошибкой.

## Что подтверждает результат

Файл `result.json` со статусом `REHEARSAL_PASS` создаётся после проверки обеих копий. Он содержит исходные и конечные счётчики, UUID и версии Delta, хеши профиля, receipt и реестров, ревизию до и после каждого прогона, а также хеши построчного чтения, свидетельств ядра и активных модулей обоих прогонов. В нём отсутствуют локальные пути. `verify-report` проверяет структуру и взаимную согласованность этого файла. Физический пересчёт воспроизводится командой `rehearse`.

В итоговой проверке все 37 закрытых версий совпадают с исходными по всем колонкам. Для 8377 ранее классифицированных строк сохраняются класс, источники и бизнес-поля. Из 765 исходно пустых классов получают значение 323, ещё 442 остаются пустыми. Требуемая граница покрытия — 308 новых назначений. Ожидаемое число классифицированных после пересчёта — 8700 из 9142 (95,17%).

Локальные каталоги `run-1` и `run-2` содержат две независимые физические таблицы, построчные фрагменты результата и свидетельства. Общими файлами аудита служат `result.json` и `review-exceptions.json`. При `BASELINE_VERIFIED_V3_NOT_RUN` подтверждены только физические исходные данные и их прежний профиль.
