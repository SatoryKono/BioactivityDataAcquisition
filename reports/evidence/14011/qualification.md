# Квалификация свежих таблиц Target V37 для #14011

Проверенное состояние на 2026-12-09 UTC. Изолированная квалификация двух пар
Delta завершилась успешно на когорте из 1 000 мишеней. Эксплуатационное
переключение имеет статус `NOT_RUN` и оформляется отдельно в [#14025][cutover].
Этот отчёт привязан к выполненным запускам и передаётся в паспорт [#14019][passport].

## Входы и запуски

- Ревизия кода `8c930e43f300829352c9a1e58a7a2bcc9c49109a`. Профиль IUPHAR
  2026.3.1 и его SHA-256
  `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`.
- Релиз квалификации `issue-14011-v37-8c930e43f30` объединяет два
  независимых каталога. В каждом проверены состав, размеры и SHA-256
  130 файлов замороженной Bronze от 2026-12-06. Манифест входов имеет
  SHA-256 `7fbf374a590fe0195c7b23e54bf4e4d19610e91c9d06dd92bd59f0346cbf6ec2`.
  Включены Target, три зависимости ChEMBL и две зависимости UniProt.
- Configs в обоих каталогах используют standalone 3.7.0 с `enrich` и
  явно закреплённый Composite 1.7.0. SHA-256 YAML для Target
  `fc44efe9e3556003ef3ba1f48f47a8a5cbb60f88e32cf3f96422363d0cb6c337`,
  для Composite
  `ffeffd0fb49a7e2654076ea9d40c32219cab39b1c10296c69431f4603fdfef11`.
- Workflow standalone `b74b9035-41fd-5bf2-b39d-93597c7949ab`, запуск
  pipeline `09b12b4f-2b76-5c94-83e7-ac691218c411`.
  Запуск Composite `9ea0fb49-6006-5ab3-bfa4-105dbefe4afc`.
  Оба завершились с кодом 0. Штатный Composite replay повторно прочитал
  закреплённые входы и подтвердил `silver_equal=true`, `gold_equal=true` на
  1 000 мишенях. SHA-256 результата replay
  `a4342189ea5b9bf2a06bc7126a697cc8e8fbbf14289da176ff3763c3927f8e7c`.
- Манифесты evidence имеют статус `complete` и тот же SHA-256 профиля.
  SHA-256 standalone-манифеста
  `0fbe551d09b5b1f3ae06e910ca6881bd60f543654df5dc5482985bde6b5afdce`,
  дочернего Target в Composite
  `1de056d91a2e410ebf9b5bee205f2fd4852e49a8fe0fd6c45537999b1c9b58d3`,
  итогового Composite
  `b909b346f7fef27e21cc2c97bb5e890489e217ece381d0325f7e3c13c13750ab`.
  Standalone записал в журнал публикацию метрик в настроенный HTTP gateway.
  Pipeline использовал отдельные каталоги для данных, конфигов и evidence.

## Фактический readback

Все ключи уникальны. Silver standalone и Composite содержат одинаковые 1 000
`target_id`. Штатный фильтр Gold на копии конфига воспроизвёл точный набор
922 standalone-ключей. Он исключил 64 строки с `unicellular` и 14 с
`acellular`. Composite Gold содержит весь набор Silver. В DQ-отчёте
standalone Gold прошли 6 из 6 проверок. В Silver есть одно предупреждение
`null_rate`, в том числе по необязательному `target_subgroup` и одиночным
полям IUPHAR. На всех проверенных таблицах, где есть построчные флаги DQ,
`_dq_error` и `_dq_warn` равны `false`.

| Таблица | Delta ID | Delta | Маркер | Строки | Enzyme / unresolved | Transporter / unresolved | Колонки XLSX |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| ChEMBL Silver | `310828f5-b6c0-4a8c-b15b-1f9aa6606b49` | 0 | 1.1.0 | 1 000 | 491 / 1 | 32 / 2 | 63 |
| ChEMBL Gold | `670fa0bd-386a-47a5-af88-4a3bf1eac423` | 0 | 1.1.0 | 922 | 434 / 1 | 32 / 2 | 63 |
| Composite Silver | `ae79e88b-8f06-4cb6-bd0c-ee1fbd248641` | 0 | 1.1.0 | 1 000 | 491 / 1 | 32 / 2 | 180 |
| Composite Gold | `e6e533a6-6db1-451d-987e-6adf4ddc2644` | 0 | 1.1.0 | 1 000 | 491 / 1 | 32 / 2 | 66 |

Для каждой строки Enzyme и Transporter прочитана ровно одна каноническая
метка в `effective_subclasses` и чистый родитель в `effective_class`.
`Unresolved` входит в покрытие полей и отдельно учитывается при оценке
подтверждённых подклассов. Все четыре таблицы содержат 25 Nuclear receptor
с `iuphar_class=Receptor`, `matched`, `official` и
`target_working_subclass=Nuclear hormone receptors`.

- `CHEMBL1835`, `CHEMBL4834` и `CHEMBL4878` получили
  `Enzyme / ["Multifunctional"]`, `CHEMBL4928` — регуляторную роль.
- `CHEMBL1807` и `CHEMBL4771` получили `Transporter / ["P-type ATPases"]`.
  Для примеров SLC прочитаны семейства SLC12, SLC18, SLC19 и SLC25.
- `CHEMBL5216` отсутствует в замороженной когорте. Его Composite Gold
  readback проверен при приёмке [PR #14043][umps].
- Реестр [#14010][provenance] содержит 22 решения, 21 с подтверждённым
  источником. `CHEMBL3313` получил рабочую метку `SLC`, но остаётся
  `UNVERIFIED` по происхождению курируемого решения. Учитывать этот
  результат отдельно в операторской приёмке.

Все значения в четырёх XLSX сверены по ключу и экспортированным колонкам на
Delta v0 через штатное восстановление XLSX, включая длинный текст. В
sidecar каждой выгрузки проверены имя таблицы и номер прочитанной версии.

| XLSX | SHA-256 |
| --- | --- |
| `silver_chembl_target.xlsx` | `88672d430451ba4b4ddf6fef541b83cf2b7c7c0a777cd59240abda5d1bc5c3be` |
| `gold_chembl_target.xlsx` | `b5e83dded7cd2c2f9812ba7547009f62117653c180e80b88fd4824548d965848` |
| `silver_composite_target.xlsx` | `8f6f55b1ab4b5e39b1e7bad7de2d38d60ff79fde6ed1e079aa549677a43b12a2` |
| `gold_composite_target.xlsx` | `36cc50274e44c125d34af3d5719916a804e3eb8dd74871eba180d9a76252a472` |

## Границы записи и репетиция возврата

Историческая локальная точка возврата — снимок `baseline-02` с ревизией
`6353395ea3ecf6ae9928eb9708ab0b91f99bb8b6` и конфигами 3.1.0/1.1.0.
У всех четырёх таблиц версия Delta 0. Число строк по порядку из таблицы
выше — 1 000, 922, 1 000, 1 000. SHA-256 манифеста запуска
`341d674318cc31cff4d56494c172354dcd6335abde4014115072678ca68c60b0`.
Байты архивных YAML соответствуют Git-объектам этой ревизии.

Оба активных guard отклонили исторические назначения и тестовые копии V37
с маркером `1.0.0`. V36/1.6.0 требуют собственной привязки изолированных
назначений, включая пустые каталоги. Исторические назначения прошли проверки
своих контрактов, а четыре новых — активных. Для статуса переходов и
изолированных путей V33/V34 действуют [#14012][v34] и [runbook][runbook].

В локальной репетиции предыдущие данные и конфигурация были заморожены, а
писатели кандидата завершили работу. Прерывание до публикации локального
указателя сохранило прежние четыре назначения. После публикации проверены
пути, версии, схемы и контрольные суммы строк кандидата. Возврат восстановил
байты прежнего указателя, конфигурацию и readback всех четырёх Delta-таблиц.
Независимая сверка подтвердила прежние хеши деревьев данных до и после
репетиции. Сценарии неполного Composite проверяются по политике
[#14024][recovery]. SHA-256 локального `readback-receipt.json`
`50d214f039c5c9f51875a0045c59dfd524dd902d2e462b69fd137ebdf5797502`.
Опубликованный [протокол](readback-receipt.json) с окончаниями строк LF
имеет SHA-256 `a26056b23ccd55ed009372a3d9f9405448faaab26918320c67c647d2aff54b5e`.

Готовность экземпляров квалификации — `PASS`. Эксплуатационные пути,
закрепление реальных читателей и остановка их писателей в окне обслуживания
ожидают проверки в [#14025][cutover]. Манифесты, XLSX, frozen Bronze,
локальные журналы и полный протокол readback хранятся в каталоге
`reports/local/issue-14011-v37-8c930e43f30` рабочего checkout.

[cutover]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14025
[passport]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14019
[umps]: https://github.com/SatoryKono/BioactivityDataAcquisition/pull/14043
[provenance]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14010
[v34]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14012
[runbook]: ../../../docs/05-operations/runbooks/iuphar-target-classification.md#complete-effective-subclasses
[recovery]: https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14024
