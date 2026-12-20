# Паспорт слепой независимой проверки target-class

**Исполнитель:** агент-рецензент (независимая линия). Это не заключение специалиста-человека и не человеческое утверждение.

**Задачи:** [#14654](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14654), [#14655](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14655), [#14656](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14656).

**Режим:** слепая независимая проверка именованных случаев и когорт. Issues этим документом не закрываются. Производственное переключение не предлагается.

**База:** исходный снимок ревью — `origin/main` = `1fd0d33578f741d2d3d2a4c82fd3df57f3992c43`. После первой публикации ветка слита с `origin/main` = `f33ada776f4def070a130f7c254abaf60f80a73f`.

**Дата сверки первичных источников:** 2026-12-20 (UTC).

## 1. Протокол слепоты

Не открывались:

- тела и diff PR #14763, #14765, #14767;
- файлы `enzyme_activity_*`, `receptor_boundary.py`, инвентарь ионных каналов серии, паспорта BLOCKED;
- ключ соответствия, прогнозы и исторические вердикты разработчиков серии;
- постановки зависимых issues #14650, #14651, #14616, #14618, #14620, #14621, #14622, #14635, #14649, #14680 и соседних задач передачи.

Читались только постановки #14654, #14655, #14656 (цель, объём, критерии) и первичные записи IUPHAR/GtoPdb, ChEMBL, UniProt, EC/IUBMB, PubMed, плюс входные поля артефактов `reports/evidence/target-gold-v13/`.

Колонки чужих вердиктов (`ai_review`, `claim`, `review`, `decision`, `verdict`, `review_verdict`, `suggested_parent`, `checked_function` и аналоги) не использовались как основание заключения. Из gold-артефактов брались идентификаторы, accession, ген, таксон, компонент и исходный `effective_class`/`parent`, где эти поля являются входной разметкой, а не выводом серии.

`NOT_RUN` и `NOT_VERIFIABLE` не переводились в PASS. Числа когорт не подменялись соседними счётчиками gold.

## 2. Журнал доступа

| Что открыто | Зачем | Что не читалось |
| --- | --- | --- |
| Тела issues #14654, #14655, #14656 | цель, объём, критерии, именованные ID | комментарии issues: у всех трёх `comments = 0` |
| `AGENTS.md`, `.codex/agents/CODEX-RUNTIME.md`, `.codex/skills/grilling/SKILL.md`, `.codex/skills/py-audit-bot/SKILL.md`, `.codex/agents/py-audit-bot.md`, `docs/00-project/ai/grok/skills/bioetl-session/SKILL.md`, `docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md` | контракт репозитория | runtime Devin не открывался |
| `.github/pull_request_template.md` | шаблон PR | |
| Список файлов и схемы `reports/evidence/target-gold-v13/` | входные идентификаторы | содержимое колонок вердиктов не использовалось |
| `qualification.json`, заголовки и identity-поля CSV gold v13, `rf005a-review.json`, `rf001a-review.json`, `rf005b-qualification.json` | версии входа, хеши, наличие Gold parquet | вердикты этих JSON не переносились в заключения |
| `data/iuphar_target_class/gold-cohort-v21/manifest.json` и первая строка `source.jsonl` | проверка, есть ли полный Gold v13 | не использовалось как когорта 83/20/21 |
| `configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv` и `_IUPHAR_family.csv` | закреплённый официальный снимок GtoPdb | approvals и reviewed-решения серии не читались |
| Живые ChEMBL 37, UniProt 2026_04, Expasy ENZYME, PubMed/Europe PMC | первичные записи | |
| `git log` и `git diff --name-only HEAD origin/main` после fetch | зафиксировать актуальный main | содержимое новых файлов серии, включая `src/iuphar_target_class/enzyme_activity_*.py`, не открывалось |
| Имя пути `docs/plans/14634-protocol-A-verification-BLOCKED.md` попало в поиск имён | журнал | файл не открывался |
| Лог CI `Docs lane / validate-mkdocs` и `pr-gate-complete` | причина красного гейта: рассинхрон `documentation-cleanup-inventory` из-за нового файла паспорта | тела PR серии и выводы разработчиков не открывались |
| `git merge origin/main` до `f33ada776f` | привести ветку к актуальному main | содержимое `reports/evidence/target-gold-v13/tc-rf-218-duplicate-registry.json` и связанного теста не открывалось и в заключения не входило |

Служебные касания, которые не являются чтением выводов серии: сообщение коммита `1fd0d33578` в `git log`; список имён файлов нового main, включая `f33ada776f`. Тела PR серии не запрашивались.

## 3. Входы и версии

| Источник | Версия / дата | Хеш или идентификатор |
| --- | --- | --- |
| Gold v13 qualification | `as_of_utc` 2026-12-17T11:10:11.834322+00:00; `gold_parquet_sha256` `c7824ef961f9198da61275b3af00ec41ff20057d5ca411f614fc4b940b451d2d` | файл `qualification.json` sha256 `c9395bfed6d0c41710471056f71e681643e2d91f2988a802c35e5dbe8ce9611f` |
| Gold parquet v13 | в checkout отсутствует | воспроизведение полного знаменателя 9142 = `NOT_VERIFIABLE` |
| `rf003b-pairs.csv` | входной `effective_class` | sha256 `8a3c32fd7afef286ef15835e3afb59308c2b684c797553602ff9d49af53453d0` |
| `rf003b-review.csv` | identity-поля | sha256 `bdc1a05d03348fccc59b9f27040893c369e9c8aba42b34c20f3763a8ea55a768` |
| `rf005c-remaining.csv` | входной `parent` | sha256 `b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521` |
| GtoPdb `targets_and_families.csv` | Version 2026.3.1, published 2026-10-12 | sha256 `9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb` |
| Живой GtoPdb REST/HTML/download | 2026-12-20 | HTTP 401 / redirect на login; живая сверка = `NOT_VERIFIABLE` |
| UniProtKB | release 2026_04, дата релиза 2026-11-04; REST deployment 2026-12-15 | |
| ChEMBL | `ChEMBL_37`, release 2026-05-01, status UP на 2026-12-20 | |
| Expasy ENZYME | страницы EC, сверка 2026-12-20 | |

## 4. Когорты: что удалось и что не восстановлено

Постановки требуют списки из протокола A / #14650 и связанных реестров. Эти списки в разрешённый вход не входили, а Gold parquet в checkout нет. Поэтому точные когорты не выдаются за проверенные.

| Требуемая когорта | Наблюдение во входных gold-артефактах | Статус |
| --- | --- | --- |
| 83 записи Ion Channel приложения A | в `rf005c-remaining.csv` 93 строки с `parent=Ion Channel`; в `rf003b-pairs.csv` 47 строк и 25 уникальных `target_id` с `effective_class=Ion Channel` | ни 93, ни 25, ни 47 не равны 83. Состав 83 = `NOT_VERIFIABLE` |
| 18 смен родителя + 65 сохранений класса = 83 | список предложений серии не открывался | `NOT_VERIFIABLE` |
| 83 отрицательные подстановки `Hydrolase` | прогон не выполнялся | `NOT_RUN` |
| 20 исходных Receptor и 21 предложение перехода | в remaining 355 строк `parent=Receptor`; в pairs 121 уникальный Receptor | точные списки 20 и 21 = `NOT_VERIFIABLE` |
| 15 переходов Other Protein Target → Receptor | список не восстановлен | `NOT_VERIFIABLE` |
| 20 подстановок `Hydrolase` и 86 подстановок #14620 | прогон не выполнялся | `NOT_RUN` |
| Реестр 685 / списки 67 и 158 / 58 назначений #14680 | полный реестр и номенклатурный список не входили в разрешённый вход; `rf005a-independent.csv` содержит 685 строк расширения, это другой кадр | членство именованных контролей в A = `NOT_VERIFIABLE`. Первичные заключения по контролям даны отдельно |
| Выбор `receptor_group` по всем путям | код серии не открывался и не запускался | `NOT_RUN` |

Именованные контроли проверены по собственным идентификаторам независимо от того, входят ли они в невосстановленные списки.

## 5. Словарь решений

- `ESTABLISHED` — первичный источник прямо поддерживает утверждение для этой формы, вида и accession.
- `NOT_ESTABLISHED` — первичный источник не даёт заявленной собственной функции либо прямо отделяет её от партнёра.
- `HOLD` — данных недостаточно или записи конфликтуют; класс не меняется.
- `ROLE_ONLY` — вывод касается роли, а не смены родительского класса.
- `NOT_VERIFIABLE` / `NOT_RUN` — проверка не выполнена или вход недоступен.

Смена класса в этом паспорте не утверждается.

## 6. Заключения #14654 — ферменты и переносчики

### 6.1. Именованные контроли вне обязательной зависимости от состава A

**CHEMBL4105969 / FARSB / Q9NSD9 / компонент 17821 / таксон 9606.** Решение: `HOLD` на собственный катализ лигазы изолированной β-цепью. Влияние: роль и аннотация EC, не автоматический подкласс Ligase для одной цепи.

Основание: ChEMBL_37, запись CHEMBL4105969, `SINGLE PROTEIN`, Homo sapiens, компонент 17821, accession Q9NSD9, синоним EC `6.1.1.20`. UniProt Q9NSD9, reviewed, entry 216, sequence 3, EC 6.1.1.20 с evidence PubMed 20223217; функция описана для цитозольной phenylalanyl-tRNA synthetase; субъединицы FARSA+FARSB образуют гетеротетрамер. Expasy EC 6.1.1.20 задаёт реакцию `tRNA(Phe) + L-phenylalanine + ATP = L-phenylalanyl-tRNA(Phe) + AMP + diphosphate + H(+)`. UniProt Q9Y285 FARSA прямо называет α-субъединицу каталитической и несёт ту же реакцию EC 6.1.1.20. PMID 12962494: в комплексе нуклеотид 76 контактирует с α, нуклеотид 75 — с β; это контакт, не изолированный катализ β. PMID 20223217: структура комплекса hcPheRS с фенилаланином; снижение аминоацилирования показано для укороченных N-концевых вариантов комплекса.

Контраргумент: синоним EC на записи β-цепи и членство в комплексе не доказывают реакцию одной цепи. Оснований для Ligase у самой β-цепи недостаточно.

**CHEMBL5169188 / PARK7 / Q99497.** Решение: `HOLD` на устойчивый подкласс по одной реакции. Наблюдаемые аннотации разделены: шаперон/протеаза; дегликаза EC 3.5.1.124; глиоксалаза под вопросом.

Основание: ChEMBL CHEMBL5169188, компонент 20233, Q99497, EC-синонимы `3.1.2.-`, `3.5.1.-`, `3.5.1.124`. UniProt Q99497, entry 234, sequence 2: функция названа спорной; CAUTION фиксирует, что дегликазная активность оспорена как артефакт TRIS (PubMed 27903648) и как следствие глиоксалазной активности (PubMed 31653696), и одновременно указывает биохимические работы в пользу дегликазы. Expasy EC 3.5.1.124 включает PARK7_HUMAN, реакция — гидролиз гликированных остатков белка.

Контраргумент: неполный EC `3.1.2.-`/`3.5.1.-` и спор о субстрате не позволяют выбрать один подкласс. Применимость подкласса остаётся `HOLD`.

**CHEMBL1795141 / Ym1 / Chil3 / O35744 / таксон 10090.** Решение: `ESTABLISHED` для слабой гексозаминидазной аннотации и отсутствия хитиназной активности по записи UniProt; `HOLD` на перенос имени «хитиназа» в подкласс хитиназы.

Основание: ChEMBL CHEMBL1795141, Mus musculus, компонент 5628, O35744, EC `3.2.1.52`. UniProt O35744, entry 177, sequence 2: лектин; слабая гексозаминидазная активность; хитиназной активности нет. Expasy EC 3.2.1.52 — гидролиз концевых нередуцирующих остатков N-ацетилгексозамина, не гидролиз хитина как таковой.

Контраргумент: имя Ym1/chitinase-like не равно хитиназной реакции. Субстрат и сила реакции должны оставаться в аннотации роли.

**CHEMBL3708161 / Q6PAM0 / таксон 10090.** Решение: `NOT_ESTABLISHED` для переноса каталитической активности α-цепи на β2. Собственный EC отсутствует.

Основание: ChEMBL CHEMBL3708161, pref_name `5'-AMP-activated protein kinase subunit beta-2`, компонент 10314, Q6PAM0, EC `-`.

Контраргумент: имя комплекса AMPK не делает β2 каталитической субъединицей. Это отрицательный контроль переноса активности партнёра.

### 6.2. Шапероны: разные accession, разная полнота EC

| ID | Accession | Наблюдение первичного источника | Решение |
| --- | --- | --- | --- |
| CHEMBL1075323 | P14625 HSP90B1, 803 AA, EC `3.6.4.-` | UniProt: ATP-dependent ER chaperone; реакция ATP hydrolysis записана без полного EC | `ESTABLISHED` как отдельная форма эндоплазмина. Неполный EC не дополнять чужим номером |
| CHEMBL4303 | P08238 HSP90AB1, 724 AA, EC пуст в ChEMBL и UniProt | шаперон с функциональным циклом, связанным с ATPase; собственного номера EC в проверенных записях нет | `HOLD` на присвоение EC HSP90-alpha |
| CHEMBL3880 | P07900 HSP90AA1, 732 AA, EC `3.6.4.10` | UniProt: ATPase cycle essential for chaperone activity; реакция ATP hydrolysis | `ESTABLISHED` только для этой формы |

GtoPdb 2026.3.1: P14625 = target 2904, P07900 = 2905, P08238 = 2907, все `other_protein`, family 784. Общее семейство не уравнивает accession и EC.

Контраргумент: активность одного шаперона семейства не переносится на остальные формы.

### 6.3. Комплексы: катализ партнёра не переносится

| ID | Форма | Первичный факт | Решение |
| --- | --- | --- | --- |
| CHEMBL1615388 | SAE1 Q9UBE0 | UniProt: гетеродимер SAE1+UBA2; тиоэфир на каталитическом Cys UBA2/SAE2. У SAE1 EC нет | `NOT_ESTABLISHED` собственный катализ SAE1. `ROLE_ONLY` |
| CHEMBL2016431 | NAE1 Q13564 | UniProt: regulatory subunit димера UBA3-NAE1; каталитический Cys на UBA3. UBA3 Q8TBC4 несёт EC 6.2.1.64 | `NOT_ESTABLISHED` собственный катализ NAE1 |
| CHEMBL3308923 | PSMB3 P49720 | UniProt: non-catalytic component 20S core | `NOT_ESTABLISHED` протеазный катализ этой субъединицы |
| CHEMBL4879435 | PSMB4 P28070 | UniProt: non-catalytic component 20S core | `NOT_ESTABLISHED` протеазный катализ этой субъединицы |
| CHEMBL4105985 | PAN3 Q58A45 | UniProt: regulatory subunit; катализ у PAN2 | `NOT_ESTABLISHED` деаденилазный катализ PAN3 |
| CHEMBL5724781, CHEMBL6066175, CHEMBL6066178, CHEMBL6067065, CHEMBL5724758 | CPSF1/2/4/6/7 | UniProt описывает узнавание РНК и состав комплекса. CPSF3 Q9UKF6 несёт эндонуклеазную активность и EC `3.1.27.-` | для проверенных некаталитических субъединиц `NOT_ESTABLISHED` перенос эндонуклеазы CPSF3 |
| CHEMBL1641353, CHEMBL6066157 | POLR2A P24928, POLR2B P30876 | UniProt: catalytic core; EC 2.7.7.6 | `ESTABLISHED` каталитическая роль этих двух цепей в комплексе Pol II. Это не доказательство катализа изолированной цепи вне комплекса: `HOLD` на самостоятельную реакцию одной цепи |
| CHEMBL6066322, CHEMBL6066400, CHEMBL6195763, CHEMBL5725134, CHEMBL5725143, CHEMBL6067043 | общие и Pol I субъединицы без EC в ChEMBL | функция описана как компонент комплекса | `NOT_ESTABLISHED` перенос реакции RPB1/RPB2 |

GtoPdb 2026.3.1 содержит каталитические субъединицы протеасомы PSMB5/6/8/9 и не содержит строк PSMB3/PSMB4 в просмотренном CSV. Это согласуется с разделением каталитических и некаталитических β, но не заменяет прямую реакцию субъединицы.

### 6.4. Переносчики и смежные формы

| ID | Форма | Объект опыта / функция по первичному источнику | Решение |
| --- | --- | --- | --- |
| CHEMBL5725113 | SEC61A1 P61619 | UniProt: channel-forming core; gated pore ER | `ESTABLISHED` порообразующая роль комплекса с участием alpha. Прямой опыт «только эта цепь» в этой проверке не разбирался по рисункам: `HOLD` на изолированную проводимость одной цепи |
| CHEMBL6067175 | SEC61B P60468 | компонент комплекса; отдельной собственной поры запись не показывает | `ROLE_ONLY`, собственная пора `NOT_ESTABLISHED` |
| CHEMBL6067244 | SEC61G P60059 | компонент комплекса; функция канала дана by similarity | `HOLD` / `ROLE_ONLY` |
| CHEMBL4295772 | TMED10 P49755 | UniProt: cargo receptor COPI/COPII. PMID 32272059, DOI 10.1016/j.cell.2020.03.031: TMED10 назван белковым каналом входа leaderless cargo; in vitro транслокация в липосому; олигомеризация | `ESTABLISHED` для самой TMED10 в условиях этой работы: есть и рецептор груза, и заявленная транслокация. На паралоги p24 не переносить |
| CHEMBL6067273 | RFT1 Q96AA3 | PMID 18313027: дефицит человеческого RFT1, накопление DolPP-GlcNAc2Man5, комплементация в дрожжах и восстановление гликозилирования фибробластов. PMID 19701946: сходный фенотип CDG. PMID 38886340, DOI 10.1038/s41467-024-48999-3: очищенный Rft1 катализирует транслокацию M5GN2-PP-Dol; MeSH работы указывает Saccharomyces cerevisiae | человеческая генетическая связь с транслокацией `ESTABLISHED` как фенотип дефицита. Прямой reconstituted flippase 2024 года на человеческий Q96AA3 не переносить: `HOLD` на межвидовой перенос прямой каталитической реконструкции |
| CHEMBL6067076 | OXA1L Q15070 | UniProt: mitochondrial membrane insertase | `ESTABLISHED` как insertase этой формы, не как канальная пора |
| CHEMBL6067360 | TMEM14C Q9P0S9 | UniProt: required for normal heme biosynthesis; субстрат, мембрана и измеренный перенос в записи не названы | собственный транспорт `HOLD` |

### 6.5. SMARCA2/4 и EEF2

| ID | Accession | Факт | Решение |
| --- | --- | --- | --- |
| CHEMBL2362979 | P51531 SMARCA2 | UniProt EC `3.6.4.-`, ATPase chromatin remodeling; GtoPdb 2026.3.1 target 2739, family 867 `Non-enzymatic BRD containing proteins`, type `other_protein` | собственная ATPase аннотирована, но официальный тип GtoPdb не Enzyme. Класс не менять. `HOLD` на согласование Enzyme vs other_protein |
| CHEMBL3085620 | P51532 SMARCA4 | то же: EC `3.6.4.-`; GtoPdb target 2740, та же non-enzymatic family | `HOLD` по той же причине |
| CHEMBL1795108 | P13639 EEF2 | UniProt EC `3.6.5.-`, GTP-dependent translocation; GtoPdb target 2756, `other_protein`, Ribosomal factors | собственная GTPase аннотирована неполным EC. `HOLD` на полный номер EC и на смену официального типа |

Контраргумент: наличие EC у ChEMBL/UniProt не отменяет официальную ветвь GtoPdb и неполный номер.

## 7. Заключения #14655 — ионные каналы

Полный реестр из 83 строк: `NOT_VERIFIABLE`. Ниже — индивидуальные заключения по группам и контролям, названным в постановке. Официальные поля GtoPdb сохранены как снимок 2026.3.1, не как живая база 2026-12-20.

Общее правило этой проверки: метка `vgic` не означает обязательную потенциалзависимость. Подтверждённая иная активация не требует смены официального семейства.

### 7.1. Отрицательный контроль RyR

**CHEMBL3288 / компонент 5787 / P11716 / таксон 9986.** Решение: `ESTABLISHED` для полноразмерного кроличьего RyR1 как calcium-release channel. Ключ отдельный от RyR2.

Основание: ChEMBL CHEMBL3288, Oryctolagus cuniculus, pref_name Ryanodine receptor 1, компонент 5787, P11716. UniProt P11716, reviewed, 5037 AA, entry 203: cytosolic calcium-activated calcium channel; PMID 27662087 указан среди функциональных ссылок. PMID 27662087 описывает gating и ligand-dependent activation RyR1, не собачий фрагмент RyR2.

**CHEMBL4020 / компонент 2339 / Q8WN72 / таксон 9615 / 172 остатка.** Решение: собственная проводимость фрагмента `HOLD` / не установлена. Ключ отдельный.

Основание: ChEMBL CHEMBL4020, Canis lupus familiaris, компонент 2339, Q8WN72. UniProt Q8WN72, unreviewed TrEMBL, entry 83, sequence 1, Flags: Fragment, 172 AA, NON_TER на обоих концах, evidence at transcript level, функция в CC отсутствует. Последовательность фрагмента точно совпадает с unreviewed dog RYR2 A0A8I3MT21, 4967 AA, интервал 3100–3271. Reviewed dog RYR2 в UniProt 2026_04 поиском не найден. Сопоставление с человеческим Q92736 даёт 170/172 совпадений с позиции 3100, не тождество.

Контраргумент: GO `ryanodine-sensitive calcium-release channel activity` на фрагменте имеет источник BHF-UCL и не заменяет прямой опыт проводимости именно этой 172-остатковой конструкции. PMID 27662087 к фрагменту не относится. Полноразмерный dog RyR2 и кроличий RyR1 нельзя подставлять вместо фрагмента.

### 7.2. Вспомогательные субъединицы

Для каждой формы UniProt описывает регуляторную роль в комплексе с порообразующей alpha. Собственная пора: `NOT_ESTABLISHED`. Членство в канальном комплексе класс не меняет. `ROLE_ONLY`.

| ID | Accession | Роль по UniProt 2026_04 |
| --- | --- | --- |
| CHEMBL4872 | P15382 KCNE1, 9606 | ancillary regulatory subunit; модулирует gating |
| CHEMBL1075200 | Q28705 KCNE1, 9986 | та же генная роль, другой вид; перенос функции с человека не выполнялся |
| CHEMBL5241 | Q60409 KCNE1, 10141 | то же ограничение вида |
| CHEMBL2189164 | Q9NS61 KCNIP2 | regulatory subunit Kv4; не порообразующая alpha |
| CHEMBL5078 | Q16558 KCNMB1 | regulatory subunit KCNMA1 |
| CHEMBL4523376 | Q86W47 KCNMB4 | имя записи: calcium-activated potassium channel subunit beta-4; отдельный прямой опыт поры в этой проверке не найден, `HOLD` на самостоятельную проводимость |
| CHEMBL1919 | P54289 CACNA2D1 | alpha-2/delta; регулирует плотность тока и кинетику, пора у alpha-1 |
| CHEMBL3896 | Q9NY47 CACNA2D2 | та же вспомогательная роль по имени и семейству; отдельная запись функции здесь не разбиралась полностью: `HOLD` на детали, пора не приписана |
| CHEMBL3317336 | Q08289 CACNB2 | beta subunit; увеличивает ток комплекса, не является alpha-1 |
| CHEMBL3351206 | P54284 CACNB3 | имя beta-3; детальная функция в этой проверке не вычитывалась целиком: `HOLD` |
| CHEMBL5487 | Q07699 SCN1B | regulatory beta; UniProt также даёт adhesion role и отдельно указывает отсутствие regulatory function на SCN2A |
| CHEMBL5446 | O60939 SCN2B | regulatory beta, disulfide-linked to pore-forming alpha |

В снимке GtoPdb 2026.3.1 `targets_and_families.csv` строки HGNC KCNE1, KCNIP2, KCNMB1, CACNA2D1, CACNB2, SCN1B, SCN2B не найдены. Порообразующие CACNA1 при этом присутствуют как `vgic`. Отсутствие строки во вспомогательном списке не доказывает отсутствие белка в полной живой базе: живой GtoPdb недоступен, статус официальной ветви этих auxiliary форм = `NOT_VERIFIABLE` сверх локального снимка.

### 7.3. Семейство, механизм, форма

| ID | Форма | Семейство в снимке 2026.3.1 | Механизм по UniProt | Решение |
| --- | --- | --- | --- | --- |
| CHEMBL1250412 | TRPM7 Q96QT4 | target 499, `vgic`, family TRP; та же мишень также строка enzyme 471 ChaK | канал плюс kinase EC 2.7.11.1 | множественные роли `ESTABLISHED`. Обязательная потенциалзависимость из `vgic` не следует. Класс не менять этим паспортом |
| CHEMBL1628470 | TRPM6 Q9BX84 | target 498, та же двойная строка vgic/enzyme | канал плюс kinase | то же |
| CHEMBL1075183 | KCNK2 Q8HY88, Bos taurus 9913 | человеческий TREK1 = KCNK2 O95069, target 514, family K2P, type `vgic` | человеческая запись: leak и voltage-dependent modes; stimulus stretch, pH, lipids. Бычья форма отдельно не аннотирована здесь | для бычьей записи механизм человека не переносить: `HOLD`. Для человека `vgic` совместим с leak-mode |
| CHEMBL4907 | CNGA1 Q00194, 9913 | человеческий CNGA1 P29973, target 394, `vgic`, CNG | активация циклическим нуклеотидом ожидаема для семейства; бычья функция в этой проверке не вычитана из UniProt | `HOLD` на межвидовой перенос |
| CHEMBL2853 | ITPR3 Q8WN95, 9913 | человеческий ITPR3 Q14573, target 745, `lgic` | IP3-gated; не VGIC | официальная ветвь снимка — ligand-gated. Видовой перенос `HOLD` |
| CHEMBL3585 | SCN7A Q01118 | в снимке 2026.3.1 строки SCN7A нет | UniProt: sodium leak channel, osmosensor; прямо сказано, что в отличие от большинства sodium channels SCN7A не voltage-gated | `ESTABLISHED`: потенциалзависимость не выводить. Официальная живая ветвь `NOT_VERIFIABLE` |
| CHEMBL5772 | PKD1 P98161 | в снимке PKD1 нет; PKD2 записан как TRPP1, `vgic` | UniProt: гетеромерный канал PKD1+PKD2; для активности нужны обе цепи; тетрамер 1 PKD1 + 3 PKD2 | самостоятельная пора одной PKD1 `NOT_ESTABLISHED`. `ROLE_ONLY` компонента гетеромера |
| CLCN1 P35523, CLCN2 P51788 | каналы | targets 698 и 699, type `other_ic`, family ClC | UniProt: chloride channel | канал и обменник различаются. Эти accession в gold identity этой выборки не сопоставлялись с ChEMBL ID: `HOLD` на конкретный target_id |
| CLCN3 P51790 | обменник | target 702, тот же family ClC, type `other_ic` | UniProt: H(+)/Cl(-) exchange transporter | общее семейство ClC не делает запись каналом |

Отрицательный контроль вида: совпадение имени семейства у человека, коровы, кролика, собаки и морской свинки не переносит механизм.

Положительный контроль сохранения официальной метки: человеческий TREK1 остаётся в K2P/`vgic` при документированном leak-mode. Это семейное наблюдение, не вердикт по всем 83 ID.

## 8. Заключения #14656 — рецепторы и граница Other Protein Target

Точные списки 20 и 21: `NOT_VERIFIABLE`. Ниже — именованные случаи. Поля `iuphar_*` не изменялись.

### 8.1. PGRMC, TMEM97, SIGMAR1, TSPO

**PGRMC1 CHEMBL4105706 / O00264.** UniProt: компонент progesterone-binding complex, binds progesterone, heme chaperone. В снимке GtoPdb 2026.3.1 строки O00264/PGRMC1 нет. Решение: связывание лиганда `ESTABLISHED` по UniProt; официальный тип рецептора в доступном снимке `NOT_VERIFIABLE`; смена класса `HOLD`.

**PGRMC2 CHEMBL6066333 / O15173.** UniProt: heme chaperone; non-classical progesterone receptor помечен Probable/By similarity. Решение: самостоятельное рецепторное действие `HOLD`. Чужой accession PGRMC1 не использовать.

**TMEM97 CHEMBL4105907 / Q5BJF2, человек, 176 AA.** PMID 28559337: очищенный sigma-2 receptor идентифицирован как TMEM97; Asp29 и Asp56 нужны для узнавания лиганда. UniProt Q5BJF2 называет белок Sigma intracellular receptor 2. GtoPdb 2026.3.1: target 2553, family 785 Sigma receptors, type `other_protein`, Human SwissProt Q5BJF2. Решение: лиганд-связывающая идентичность sigma-2 `ESTABLISHED` для человеческой формы. Официальный тип снимка — `other_protein`, не Receptor. Слово receptor в имени не меняет класс. Бычья CHEMBL5465309 / Q3MHW7 — отдельный вид, человеческие ссылки на неё не переносить.

**SIGMAR1 CHEMBL287 / Q99720.** UniProt: intracellular sigma receptor, регуляция липидного транспорта и других рецепторов. GtoPdb target 2552, family Sigma receptors, type `other_protein`. Решение: официальный снимок не ставит GPCR/ядерный рецептор. Функция шаперона/регулятора `ROLE_ONLY`. CHEMBL4153 / Q60492, Cavia porcellus — другой таксон.

**TSPO, две человеческие записи.**

| ChEMBL | Компонент | Accession | UniProt | Связь с GtoPdb 2879 |
| --- | --- | --- | --- | --- |
| CHEMBL5742 | 4097 | P30536 | TSPO_HUMAN, reviewed, 169 AA, Translocator protein | в снимке 2026.3.1 у target 2879 Human SwissProt = P30536, HGNC 1158, type `other_protein` |
| CHEMBL5139 | 3443 | B1AH88 | TSPOB_HUMAN, reviewed, 102 AA, putative PBR-related protein; alternative product, isoform 2; CAUTION: dubious CDS; другая рамка считывания; homology support отсутствует | P30536 на этой записи нет |

Решение: CHEMBL5742 соответствует accession узла 2879. CHEMBL5139 этому узлу не соответствует. Общий HGNC 1158 тождества компонентов не доказывает. Подмена B1AH88 ↔ P30536 при том же таксоне 9606 не подтверждает назначение. Для CHEMBL5139 — `HOLD`. Функция TSPO по UniProt P30536 спорная: транспорт холестерина заявлен, необходимость для стероидогенеза не подтверждена. Это аннотация роли, не смена класса.

Бычий CHEMBL2419 / P30535 — другой таксон и другой accession.

### 8.2. CHEMBL3875

ChEMBL_37: Rattus norvegicus, tax 10116, pref_name `Thyrotropin-releasing hormone receptor 2`, компонент 2195, accession A6IZR3, gene symbol `Mlnr`. UniProt A6IZR3: unreviewed, 352 AA, gene `Mlnr`, synonym TRH-R2, функция TRH receptor с кодом ARBA, не экспериментальная. Reviewed rat Trhr = Q01717, 412 AA, отдельная запись. Reviewed rat Mlnr и reviewed rat Trhr2 поиском 2026-12-20 не найдены. Human MLNR O43193 — motilin receptor; human TRHR P34981 — TRH receptor. Это разные белки.

Решение: частичные совпадения Trhr2, Mlnr и их объединения нельзя принимать за одну связь. Идентичность CHEMBL3875 = `HOLD`.

### 8.3. Иммунные, адгезивные и сенсорные формы

| ID | Форма | Что связывает / что передаёт сигнал | Официальный снимок 2026.3.1 | Решение |
| --- | --- | --- | --- | --- |
| CHEMBL1744526 | CD36 P16671 | UniProt: receptor широкого круга лигандов; также fatty-acid transport reactions | target 3104, `other_protein`, CD molecules | связывание лиганда есть; класс Receptor снимком не задан. `HOLD` на смену класса |
| CHEMBL4630802 | AIM2 O14862 | сенсор цитозольной dsDNA, inflammasome | target 2923, `other_protein`, ALR family | сенсор, не классический поверхностный рецептор. `ROLE_ONLY` |
| CHEMBL4523377 | STING1 Q86WV6 | адаптер ответа на цитозольную ДНК / cyclic dinucleotide; UniProt также записывает H+ flux | target 2902, `other_protein` | адаптер. Смена класса `HOLD` |
| CHEMBL2034810 | CLEC7A Q9BXN2 | в этой проверке функция UniProt целиком не вычитывалась | target 2927 Dectin-1, `other_protein`, CLR | имя receptor в семействе не достаточно. `HOLD` |
| CHEMBL2176858 | CLEC4M Q9H2X3 | UniProt: probable pathogen-recognition receptor, endocytosis | в просмотре снимка отдельная строка не разбиралась | эндоцитоз отделить от сигнального рецептора. `HOLD` |
| CHEMBL3603730 | SIGLEC7 Q9Y286 | sialic-acid adhesion; сигнал через PTPN6 после phosphorylation | снимок отдельно не фиксировался | адгезия ≠ автоматический Receptor. `HOLD` |
| прочие CLEC/SIGLEC из gold identity | отдельные accession | каждый требует своей записи | не сводить по слову receptor | `HOLD` до поштучной сверки; полный список 20/21 отсутствует |

### 8.4. Корепрессоры, коактиватор, REEP5

| ID | Форма | UniProt | Решение |
| --- | --- | --- | --- |
| CHEMBL2406898 | NCOR1 O75376 | corepressor ядерных рецепторов; сам лиганд-рецептором не назван | самостоятельное рецепторное действие `NOT_ESTABLISHED`. Арбитраж роли |
| CHEMBL5949 | NCOR2 Q9Y618 | transcriptional corepressor | то же |
| CHEMBL6116 | PPARGC1A Q9UBK2 | coactivator, не рецептор PPARG | то же |
| CHEMBL4295797 | REEP5 Q00765 | организация sarcoplasmic reticulum; рецепторной функции в вычитанном фрагменте нет | `NOT_ESTABLISHED` как рецептор. Имя REEP само по себе статус не повышает |

Положительные контроли, которые можно опереть на первичный источник без списка 20: ядерный рецептор с прямым лигандом должен подтверждаться своей записью; внутриклеточный sigma-2/TMEM97 связывает лиганд и при этом в снимке остаётся `other_protein`. Отрицательные контроли: лиганд и адаптер не становятся рецептором из-за соседства в комплексе. Корецепторный контекст HSP90B1/LRP6 в записи эндоплазмина не делает эндоплазмин рецептором.

## 9. Случаи, где первичных данных недостаточно

1. Точные списки 83, 18+65, 20, 21, 15, 67, 158, 58 — `NOT_VERIFIABLE`.
2. Живой GtoPdb на 2026-12-20 — `NOT_VERIFIABLE` из-за login/API key. Использован только локальный снимок 2026.3.1 от 2026-10-12.
3. Собственный катализ изолированной FARSB — `HOLD`.
4. Устойчивая единственная реакция PARK7 — `HOLD`.
5. Прямая реконструкция flippase человеческого RFT1 — `HOLD`; есть фенотип дефицита.
6. Собственный транспорт TMEM14C — `HOLD`.
7. Проводимость фрагмента Q8WN72 — `HOLD`.
8. Тождество CHEMBL5139 и GtoPdb 2879 — `HOLD`.
9. Тождество CHEMBL3875 как Trhr2 либо Mlnr — `HOLD`.
10. Полные EC для HSP90B1 `3.6.4.-`, SMARCA2/4 `3.6.4.-`, EEF2 `3.6.5.-`, PARK7 `3.1.2.-`/`3.5.1.-` — номера неполные.
11. Официальная ветвь SCN7A, PKD1, auxiliary subunits и PGRMC в доступном снимке отсутствует — `NOT_VERIFIABLE`.
12. Поштучная сверка всех CLEC/SIGLEC и всех 93 remaining Ion Channel — не выполнялась как замена списка 83.
13. Прогоны отрицательных подстановок Hydrolase и тестов receptor_group — `NOT_RUN`.
14. Рисунки первичных статей, кроме доступных abstracts/curated comments, не разбирались покадрово.

## 10. Ограничения

- Рецензент — агент. Биологическая приёмка человеком не получена.
- Gold parquet `c7824ef961f9198da61275b3af00ec41ff20057d5ca411f614fc4b940b451d2d` в среде нет.
- Слепой протокол запретил читать протокол A и выводы серии; поэтому когортные критерии «все 83» и «20+21» не могут быть закрыты этим паспортом.
- Аннотация UniProt/ChEMBL — курируемый вторичный слой над первичными PMID. Где решающим был abstract, это указано. Полные тексты статей не все открывались.
- Межвидовой перенос не выполнялся.
- Production writes = 0. `target_subgroup` не назначался. Официальные поля IUPHAR не менялись.
- Файл `reports/evidence/target-gold-v13/tc-rf-218-duplicate-registry.json`, появившийся на main после исходного снимка, не читался и в заключения не входил. После слияния sha256 входных файлов из раздела 3 совпали с хешами исходного снимка.

## 11. Итог для приёмки issues

Ни один из трёх issues не достигает полного критерия «каждый ID когорты прослежен»: когортные списки не восстановлены. Именованные контроли получили отдельные заключения. Неопределённость сохранена явно. Этот PR ссылается на issues и не закрывает их.
