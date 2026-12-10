# Target migration recovery coverage — #14018

Измерение выполнено 10 декабря 2026 года. Исходная ревизия кода `cc136b5c1a3d436f71263103eb6680e553e93245`. Ветка тестов основана на `c9c87220d92b26d6e433167427ec653bb08b582a`. Байты измеряемых модулей совпадают на обеих ревизиях и после синхронизации PR с `20db7649e006124ae0a2abc0743ed935525ab788`. Прогоны ограничены записью, восстановлением и проверкой доказательств Target. Глобальный снимок покрытия от 20 ноября не пересчитывался.

Windows использовал Python 3.13.7 и Delta Lake 0.25.5. Linux использовал WSL Ubuntu 24.04, Python 3.13.18 и Delta Lake 1.7.0 из `uv.lock`. На обеих системах измеряли покрытие строк и ветвей через coverage.py 7.15.2.

## Состав измерения

Отобраны восемь модулей миграции из области аудита с исходным показателем ниже 50%. Добавлены три модуля независимо от процента, потому что они управляют восстановлением активной пары, физическим переносом и записью журнала. Windows до и после запускал одинаковые файлы из `tests/unit/infrastructure/storage/` по именам `test_target_migration_journal_io`, `test_target_classification_migration`, `test_target_v33_rehearsal`, `test_target_migration_physical_v33`, `test_target_migration_composite`, `test_target_migration_composite_validation`, `test_target_migration_admission`, `test_target_migration_dependencies`, `test_composite_target_pair_recovery`. Также включены `test_classification_evidence_boundaries`, `test_target_migration_binding`, `test_target_migration_rehearsal` и `test_target_classification_rehearsal_receipt` из их unit-слоёв.

| Модуль | Windows до | Windows после | Владелец и оставшиеся ветки |
| --- | ---: | ---: | --- |
| `target_migration_writer_arguments` | 95,06% | 95,06% | Storage migration. Входы `python -m` и управляемые писатели проверены. Пропущены собственный PID и отдельные развилки обхода аргументов. |
| `target_rehearsal_binding` | 93,81% | 93,81% | Storage migration, исторические привязки V31–V34. Остались отдельные отказы при отсутствующем admission и несовместимых YAML. Сверка исходных байтов, CRLF и закреплённого SHA выполнена. |
| `target_migration_composite` | 87,96% | 87,96% | Storage migration, исторические четыре таблицы. Остались отдельные ошибки согласования строк и метаданных старых снимков. |
| `target_migration_composite_checks` | 91,72% | 91,72% | Storage migration, исторический Composite. Остались отдельные проверки ошибочных схем и состава старых входов. |
| `target_migration_synthetic` | 55,22% | 55,22% | Storage migration, изолированный V33. Windows отклоняет secure rename этого режима, Linux выполняет его. |
| `target_migration_rehearsal` | 34,76% | 34,76% | Storage migration, основное непокрытое тело относится к исторической проверке четырёх таблиц, evidence и cohort V33. |
| `target_migration_rehearsal_access` | 23,73% | 23,73% | Storage migration, исторический reader V33. Windows-замер почти целиком отражает импорт. |
| `target_migration_rehearsal_receipt` | 23,14% | 23,14% | Storage migration, исторические build/verify receipt V33. Windows-замер отражает определения функций. |
| `target_classification_migration_bundle` | 84,69% | 84,69% | Storage migration, физические перемещения. POSIX `renameat2` и дескрипторы каталогов проверены отдельным прогоном. |
| `target_migration_journal_io` | 55,63% | 55,63% | Storage migration, отказ публикации проверен в уже посчитанной строке. Процент не различает успех и исключение одной операции. POSIX-ветки подтверждены отдельно. |
| `composite_target_pair_recovery` | 92,41% | 93,67% | Storage Composite 1.7. Отдельный Windows-прогон добавил строку и ветвь отказа при отсутствии предыдущей Silver-версии и чужом Gold. Остались другие диагностические отказы, включая отсутствующий Silver и несовпадающий восстановленный журнал. |

В первых десяти строках сравниваются два одинаковых набора файлов. Последний показатель включает новый отдельный прогон всего файла восстановления пары, выполненный после добавления последнего регрессионного случая. Точный numerator для этой строки изменился с 115 до 116 строк из 122 и с 31 до 32 ветвей из 36.

## Платформенные результаты

| Путь | Проверка | Windows | Linux |
| --- | --- | --- | --- |
| Отказ атомарной публикации журнала | `test_failed_journal_replace_preserves_committed_bytes_and_allows_retry` | Прежний журнал сохранён, временный файл убран, повтор прошёл | Те же результаты, операция использовала дескриптор ожидаемого каталога |
| Побайтовая привязка YAML | `test_old_copy_rejects_equivalent_yaml_with_different_line_endings` | CRLF и LF имеют одинаковое содержимое YAML и разные байты. Привязка отклонена | Та же проверка прошла |
| Физический перенос и V34 | `test_four_real_delta_tables_promote_and_restore_exact_bytes`, `test_v34_recovers_after_interruption_between_renames` | Выполнены поддерживаемые сценарии | Перенос через `renameat2`, перенос Silver и Gold и чтение после отката проверены |
| POSIX-дескрипторы и confined hashing | `test_promotion_refuses_missing_renameat2_before_moves`, `test_rename_refuses_ancestor_link_substituted_after_path_check`, тесты `test_confined_hash_*` | POSIX-only, пропущены по объявленной возможности платформы | Все выбранные проверки прошли |
| Symlink | Lock, данные Delta и временный журнал в существующих V33-тестах | Восемь случаев пропущены только по `WinError 1314` в общем хелпере. Ещё одна проверка этого класса использовала уже существующий skip | Все выбранные проверки реальных ссылок прошли |
| Composite 1.7 | `test_first_silver_version_with_foreign_gold_requires_manual_reconciliation`, неполная пара и возобновление | Обе таблицы остались на версии 0 и с прежними байтами Delta log. Журнал восстановления не опубликован | Те же результаты |
| Evidence | `test_finalize_retry_after_manifest_write_interruption`, `test_complete_evidence_wins_after_marker_cleanup_interruption` | Повтор и проверка приоритета принятого манифеста прошли | Обе проверки прошли |

Изначальный Windows-прогон дал 775 успешных тестов, 13 ошибок и 4 пропуска. Восемь ошибок вызвала недоступная привилегия symlink, четыре — обращение к `Schema.to_arrow()` в Delta Lake 0.25.5, одна — Windows-запуск V33 с обязательным secure rename. Исправленный прогон дал **781 успешный тест и 13 пропусков**, дополнительный прогон активного восстановления пары дал **16 успешных тестов**. Отдельный короткий Windows-прогон дал **13 успешных тестов и 7 пропусков**. Linux дал **34 успешных проверки** платформенной матрицы и **4 успешных проверки** активной пары. В этих количествах есть пересечение, поэтому они приводятся по отдельным запускам.

В платформенном Linux-прогоне получено 76,87% для `target_classification_migration_bundle`, 65,56% для `target_migration_journal_io` и 57,03% для `iuphar_target_class.stage0.io`. У этого набора другие границы, чем у широкого Windows-прогона. Строки отсутствующей платформенной реализации в одном запуске не считаются доказательством для другой платформы.

В расширенной проверке test governance три проверки исторических `generated_artifact` остаются красными на базовом `main`: в инвентаре 87 помеченных repo-backed файлов из 88, а категория `intentional_no_exception_contract` содержит 70 при значении 67 в политике. Эти значения сохранились после обновления. Актуальные отчёты test governance и flaky fingerprint пересобраны штатным генератором. Порог и бюджеты не менялись.

Расширенная попытка обновить измерение исторического интеграционного V33 receipt завершилась по тайм-ауту WSL при вычислении полного digest CLI. Для этого интеграционного прогона нового процента нет. Физический перенос и восстановление V33 прошли в указанном платформенном наборе.

## Контрольные суммы сырых отчётов

| Отчёт | SHA-256 |
| --- | --- |
| Windows baseline | `fc6bf8f5460a128e3d03c591b61ad4d008328f390330069199a172e825a7a239` |
| Windows candidate | `c292b9fd7ea40c6d675de28c49b835686645cd3992c6d6d69eb2127819950097` |
| Windows Composite pair | `c75851c52e21c2de64f855d958279926f7a8c6530283316106da3911606d7132` |
| Linux platform | `958ae56813800d631ebbb160c5adb752e0c52a92481ded7a8b03b3fda5e8b512` |
