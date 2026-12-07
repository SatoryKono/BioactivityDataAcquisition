# Квалификация локальных классов для мишеней ChEMBL Gold

На закреплённой копии Gold доля текущих мишеней без класса снизилась **с 8,37% до 4,83%**. Профиль v3 дал **323 новых назначения** по 23 правилам. В двух независимо записанных и повторно прочитанных копиях Gold v22 результат совпал. Условие приёмки — не более 5% пустых классов. [Цель и критерии #13795](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13795) · [Результат физического чтения](rehearsal/result.json)

## Измеренный результат

Единица учёта — уникальный `target_id` с `_is_current = true`. Числитель — число таких мишеней с `effective_class IS NULL`. В знаменателе 9142 текущие мишени. Ещё 37 закрытых версий проверены как история и исключены из знаменателя.

| Показатель | Исходная Gold v21, профиль v2 | Копия Gold v22, профиль v3 |
| --- | ---: | ---: |
| Текущие мишени | 9142 | 9142 |
| С заполненным классом | 8377 (91,63%) | 8700 (95,17%) |
| С пустым классом | 765 (8,37%) | 442 (4,83%) |

Лимит пустых классов равен `floor(9142 × 0,05) = 457`. Требовалось минимум `765 − 457 = 308` новых назначений. После пересчёта осталось `765 − 323 = 442` пустых класса, на 15 меньше лимита. У 441 из этих мишеней статус решения сохранён. У одной статус изменился с `unresolved` на `requires_review`. [Манифест исходной когорты](../gold-cohort-v21/manifest.json) · [Физическая репетиция #13803](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13803)

## Кандидаты и принятые назначения

Исследовательский отбор выделил 329 уникальных кандидатов среди 765 исходно пустых строк. Состав кандидатов и признаки правил зафиксированы до независимой сверки. Для допуска проверялись идентичность мишени и вида, первичный белковый компонент ChEMBL, совпадение функционального класса и отпечаток тех признаков, которые фактически читает классификатор. По каждой допущенной строке сохранены правило, accession, таксон, компонент, хеш входа и ссылка на источник. [Выборка #13796](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13796) · [Проекция входов #13797](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13797) · [Реестр кандидатов](../gold-cohort-v21/candidates.jsonl) · [323 допуска](independent/approvals.json)

| Предметная проверка | Правила и число допусков по каждому | Кандидаты | Допущено | Удержано |
| --- | --- | ---: | ---: | ---: |
| [Транспорт, каналы, GTPазы #13798](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13798) | `SLC` 3, `TRP` 2, `Rho` 4 | 10 | 9 | 1 |
| [Рибосома, инициация трансляции, РНК #13799](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13799) | `GO:Ribo` 80, `GO:Init` 19, `GO:RNA` 44, `RBP2` 9, `RBP3` 12 | 166 | 164 | 2 |
| [Лиганды и регуляторы #13800](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13800) | `GO:Ligand` 40, `TF` 17, `Cyclin` 10, `Nucleus-readers` 8, `14-3-3` 6, `Exportin` 6, `IGFBP` 6, `GEF` 4 | 97 | 97 | 0 |
| [Структурные белки и комплексы #13801](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13801) | `structural-complex` 24, `GO:Chr` 6, `GO:Cyto` 6, `GO:ECM` 6, `GO:Ker` 4, `GO:Pore` 4, `RPA` 3 | 56 | 53 | 3 |
| **Итого** | **23 правила** | **329** | **323** | **6** |

По итоговым классам получены 314 назначений `Other Protein Target`, четыре `Enzyme.Hydrolase` для Rho GTPаз, три `Transporters.SLC superfamily of solute carriers` и два `Ion Channel`. Для `Other Protein Target` требовалось положительное свидетельство роли белка или его принадлежности к проверенному семейству. [Решения и основания по всем 329 строкам](independent/adjudication.jsonl)

### Почему удержаны шесть строк

| ChEMBL ID | Основной accession | Белок | Основание |
| --- | --- | --- | --- |
| CHEMBL6066835 | A0A1D5QMT1 | TRPA1 макаки | Канальная функция показана для того же вида и гена. Идентичность экспериментальной последовательности конкретному accession не установлена. |
| CHEMBL4296007 | Q00839 | HNRNPU человека | Предложен `Other Protein Target`. Независимая оценка выявила собственную АТФазную активность домена и дала `Enzyme.Hydrolase`. |
| CHEMBL6066916 | P32969 | Рибосомный белок uL6 человека | Функциональные классы совпали. В первичном компоненте обнаружены два разных обозначения гена, поэтому ядро оставило класс пустым и вернуло `requires_review`. |
| CHEMBL5724678 | P17096 | HMGA1 человека | Предложен `Other Protein Target`. Экспериментальная AP/dRP-лиазная активность поддерживает независимый класс `Enzyme.Lyase`. |
| CHEMBL4105857 | P61158 | Arp3 человека | Данных недостаточно, чтобы однозначно отнести собственную каталитическую активность к этой субъединице комплекса Arp2/3. |
| CHEMBL6090 | P61160 | Arp2 человека | Эксперименты с комплексом и с субъединицами другого вида не разрешают каталитическую роль индивидуальной человеческой субъединицы. |

В слепом входе были только ChEMBL ID, accession, таксон и название белка. До предметной квалификации слепой вывод совпал с предложенным классом у 325 из 329 кандидатов (98,78%). Получены два расхождения и два ответа `insufficient_evidence`. Два дополнительных удержания относятся к совпавшим классам и отражают ограничения привязки к компоненту. Разметку выполнил ИИ-ассистент с извлечением аннотаций UniProtKB 2026_04 и ChEMBL_37. Ручная проверка человеком не зарегистрирована. Доля совпадений относится к отобранным кандидатам. В receipt RF-008 статус `PASS` относится к 99 контрольным записям, область научной приёмки — `bounded_reference_cases_only`. [Независимая сверка #13802](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13802) · [Методика, источники и лицензии](independent/README.md) · [Результат сверки](independent/qualification.json) · [Receipt RF-008](../../../configs/reference/iuphar/2026.3.1/acceptance-gold-family-v3.json)

## История Gold и данные провайдера

На каждой из двух новых копий штатный адаптер классифицировал входные бизнес-поля из Silver v79. После записи Gold заново прочитаны обе версии, v21 и v22. Сохранены схема, ключи версий, значения всех колонок 37 закрытых строк, прежние классы 8377 текущих мишеней и бизнес-поля. Для текущих строк проверены ссылка на профиль и пересчитанный `content_hash`. Построчные результаты двух чтений совпали по SHA-256. [Порядок физических проверок](rehearsal/README.md)

У всех 323 новых назначений `local_class = effective_class`, `effective_source = local_rule` и `decision_status = resolved`. Значение `iuphar_match_status = source_unavailable` сохранилось во всех 323 строках. Поля `iuphar_target_id`, `iuphar_class` и `iuphar_annotation_status` остались пустыми.

**Три ранее принятых натрий-водородных обменника** имели пустой класс в Gold v20. Политика exchanger v2 присвоила им `Transporters.SLC superfamily of solute carriers` в v21. В v22 сохранились этот класс, `effective_source = keyword_rule` и статус `resolved`. Все три уже входят в исходные 8377 классифицированных мишеней. Три новых SLC в группе #13798 — CHEMBL2073715, CHEMBL3509595 и CHEMBL4523388. [Профиль exchanger v2](../../../configs/reference/iuphar/2026.3.1/profile-exchanger-v2.json) · [Новые назначения группы #13798](13798/decisions.jsonl)

| ChEMBL ID | Основной accession | Обменник | Вид |
| --- | --- | --- | --- |
| CHEMBL2865 | P23791 | Sodium/hydrogen exchanger 1 | Кролик, таксон 9986 |
| CHEMBL3770 | P50482 | Sodium/hydrogen exchanger 2 | Кролик, таксон 9986 |
| CHEMBL3879868 | Q9XSD0 | Sodium/hydrogen exchanger isoform 3 | Свинья, таксон 9823 |

## Воспроизведение и границы результата

| Объект | Идентификатор или SHA-256 |
| --- | --- |
| Исходная Gold v21 | UUID `78adb08d-7826-4f81-a057-a3dfd55b8cfd`, SHA-256 дерева `2b07bfa4d6bb85f23d862d9adbe45cd07ecccb472adaf557e6ef8f5f110bfa76` |
| Исходная Silver v79 | UUID `45e3006f-b5df-4870-b129-1c7b2a2acad8`, SHA-256 дерева `32882cdb364dfba3a3f4492ae2cbda70f93f7fed9449812ebe9833fc7e7acbcc` |
| Квалифицированный профиль v3 | `3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe` |
| Receipt RF-008 | `800c7640b57c466ef29370e63b248a1a1ba58131aa46d06a8fe8349ffc5b9e65` |
| Реестр допусков | `d5c9be10face06e9aa339c8185a97491764bc13fe7a268c3ac0e341757c666ba` |
| Построчное чтение Gold v22 в каждом прогоне | `1fb14f997b9af422b6397f6e87dd866351530a826df62674f6354f7f53269ac3` |
| Переносимый физический отчёт | `bedfb7520b916431940ccede5a4484bf9f8a49319f4892f75fa1ed8f6ddd9163` |
| Проверенная ревизия классификатора | Git `65d60a425e8e6131474f84bf89f8ccf5b8f0ecb6` до и после каждого прогона |

Из корня проекта можно автономно проверить закреплённую когорту, 329 решений и переносимый отчёт. [CLI когорты](../../../src/iuphar_target_class/gold_cohort.py) · [CLI независимой сверки](../../../src/iuphar_target_class/gold_qualification_reconciliation.py) · [CLI физической репетиции](../../../scripts/ops/iuphar_gold_rehearsal.py)

```bash
python -B -m iuphar_target_class.gold_cohort
python -B -m iuphar_target_class.gold_qualification_reconciliation
python -B -m scripts.ops iuphar-gold-rehearsal verify-report --report data/iuphar_target_class/gold-qualification/rehearsal/result.json
```

Для повторения физического измерения нужны закреплённые деревья Delta и зависимости проекта. Команда `rehearse` вызывает штатное ядро дважды с принятым профилем, пишет две отдельные копии и проверяет их. Показатель 4,83% измерен именно на этих копиях указанного снимка. Обновление рабочей таблицы и применимость к будущим выпускам ChEMBL лежат за пределами измерения. [Параметры физического запуска](rehearsal/README.md) · [Профиль v3](../../../configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json)
