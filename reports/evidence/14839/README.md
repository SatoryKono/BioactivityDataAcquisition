# RF-208. Реестр трёх осей для #14839

Сведены **83 из 83** исходных записей Ion Channel. Для 11 ID есть
наблюдения и по активации, и по роли в пределах опыта. Ещё для 23
описана роль в конкретной системе. По 49 функциональный вывод отложен
с указанием основания. Записей без решения нет. У всех 83 перенос
функции в профиль и изменение класса удержаны.

Файл `channels.csv` содержит одну строку на `decision_id` из #14836.
В `passport.json` записаны версии, SHA-256 входов и результата,
числа по каждой оси и состояние зависимостей. База проверки
`d171167656c317fbc581599fee356c9efa921e5b`. Измерения и внешние
заключения не создавались. Повторная техническая проверка проведена
на замороженных данных. Независимая научная приёмка не заявляется.

## Состав и основания

Проверены 254 ключа расшифровки A среди 9 142 в Gold v13 ChEMBL 37,
профиль `v37-offline-005`. Отбор по исходному классу дал те же 83 ID,
что и #14794, без добавления контрольных объектов. SHA-256 считается по
сортированным ID в UTF-8 с LF после каждого. По
[решению о составе A](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14629#issuecomment-7890569303)
подписанного протокола не будет. Удержания #14794 сохраняются.

Для объединения по ключу сверены цель, компонент, accession, таксон,
версия записи и версия последовательности. Дополнительно проверены
длина и флаг формы из #14836 и #14837, хеш последовательности из #14837
и #14838. Пустой флаг означает отсутствие пометки в UniProtKB.
При несовпадении идентичности объединение отклоняется.

| Ось | Поддержка и предел уверенности |
| --- | --- |
| [Семейство #14836](https://github.com/SatoryKono/BioactivityDataAcquisition/commit/920ef04066c00b41010f4dd08d51d0babb2d2cd5) | `official_verdict` сохраняет обе конфликтующие ветви 471 и 78 для четырёх TRPM. Три сопоставления неоднозначны, у 76 нет точной связи. Независимо от этого `kb_verdict` принимает 55 утверждений UniProtKB о семействе. Остальные 28 удержаны по форме, происхождению либо отсутствию явного утверждения. |
| [Активация #14837](https://github.com/SatoryKono/BioactivityDataAcquisition/commit/25859823ec060e1cb71ea5d4d5586951848fe361) | `activation_basis` и `activation_limit` задают основание и ограничение. В `observations` сохранены все 16 контекстов у 11 ID, включая контрольные наблюдения. В каждом указаны PMID, система, стимулы, характер их сочетания и измеряемый эффект. У 72 контекстов для передачи нет. |
| [Роль #14838](https://github.com/SatoryKono/BioactivityDataAcquisition/commit/1c1557ffad174e8189f4e5b5b20d01ae92f81651) | `role`, `finding` и `role_reason` дают 34 вывода только в пределах опыта и 49 воздержаний. В последних 31 неразрешённый случай, девять кандидатов на вспомогательную роль и девять фрагментов. |

`functional_scope` объединяет эти ограничения без числовой оценки
вероятности. `BOTH_CONTEXTS` допускает разные опыты и конструкции по двум
осям. Из него нельзя заключить, что оба явления наблюдались на одном объекте.
`ROLE_CONTEXT` сохраняет только контекст роли. `WITHHOLD_FUNCTION`
фиксирует воздержание и сохраняет первичные сведения, в том числе
отрицательные результаты. Для каждого ID `source` ведёт на UniProtKB,
`study_urls` содержит ссылки на исследования по обеим осям. Пустой список
означает отсутствие выбранной работы в этих срезах. Из 51 и 66 публикаций
44 общие, их DOI, год, URL и хеш аннотации совпали. Всего 73 уникальных PMID.
Сверены архивные данные источников. Полные тексты всех 73 работ заново
не оценивались.

## Передача по ключу решения

| Поле `review_route` | Объём | Что доступно для сопоставления |
| --- | ---: | --- |
| TC-RF-205, #14652 | 18 | Предложения смены родителя. Девять вспомогательных ролей в исследованной системе, девять кандидатов с удержанием. |
| TC-RF-206, #14653 | 64 | Предложения подкласса при сохранении родителя. У 25 есть контекст роли, включая все 11 с наблюдениями активации. У 39 роль удержана. |
| TC-RF-208, #14655 | 1 | CHEMBL4129 остаётся `review_required`. Сведений для вывода о стимуле и поре нет. |

Таблица пригодна для сверки по `decision_id`, `target_id`, `a_row` и
компоненту. Новых решений для изменения данных по #14652 или #14653 нет.
Для словаря TC-RF-216 (#14663) отбор `rf216=CONTEXT_ONLY` даёт 11 строк
и 16 контекстов. Сохранять их раздельно вместе с ограничениями и
источниками. Для остальных 72 действует `WITHHOLD`. Безусловно переносимых
механизмов ноль. Ось профиля остаётся выключенной. Результат не выпускает
`component_role_ref`, не меняет подгруппы, официальные поля или данные Gold.

## Предметные контроли

- CHEMBL5132. Метка VGIC в A сохранена вместе с тремя раздельными
  [ответами VR1](https://pubmed.ncbi.nlm.nih.gov/12243775/). У CHEMBL3585
  [результат для изменённого NaX](https://pubmed.ncbi.nlm.nih.gov/35301303/)
  не перенесён на нативную форму. Ни одна исходная метка VGIC сама
  по себе не дала решения о потенциалзависимости.
- CHEMBL4872. [Модуляция KCNQ1 белком KCNE1](https://pubmed.ncbi.nlm.nih.gov/33095155/)
  не подтверждает самостоятельную пору KCNE1. Аналогично у CHEMBL5772
  сохранена роль в [сборке PKD1 и PKD2](https://pubmed.ncbi.nlm.nih.gov/30093605/).
  Для CHEMBL4907 сохранены разные составы CNGA1. У CHEMBL2268011
  зарегистрирована связь с током, у фрагмента CHEMBL1075236 вопрос
  о канале и обменнике остаётся открытым.
- CHEMBL3288, компонент 5787, P11716, таксон 9986. В [структурном
  исследовании RyR1 кролика](https://www.rcsb.org/structure/5TAZ)
  совместная экспозиция и два отдельных контроля не объединены в
  обязательное условие открытия. У CHEMBL4020, компонент 2339, Q8WN72,
  таксон 9615, 172 остатка совпали с позициями 3100–3271 контрольной
  записи RyR2 собаки A0A8I3MT21 длиной 4 967 остатков. Контроль не входит
  в когорту. [Измерение сердечного канала собаки](https://pubmed.ncbi.nlm.nih.gov/7506128/)
  не доказывает собственную проводимость выделенного фрагмента.
  Его проводимость и способ активации неизвестны.

## Граница приёмки

**#14655 остаётся открытой.** Выполнена интеграция #14839.
Все 83 оригинала прошли сверку с тремя осями. Отклонены 353 искажения
на копиях, из них 12 при объединении и 341 при проверке результата.
Среди последних по 83 подмены подкласса, разрешения роли, механизма
и записи в профиль. Дополнительно проверены перестановка входов, пропуск
и дублирование наблюдения, смешение форм и утрата пути.

Для отдельной диагностики #14635 на копиях физических строк Gold меняли
только `effective_subclasses` на `["Hydrolase"]`.

| Проверка | Приняты оригиналы | Ложные допуски |
| --- | ---: | ---: |
| Сверка с закреплёнными полями реестра | 83/83 | 0/83 |
| Штатное `valid_effective_subclasses(row)` без `accepted` | 83/83 | 83/83 |

Критерий родителя о нуле ложных допусков штатного чтения не выполнен.
Реестр фиксирует исходное состояние. Его нельзя использовать как
независимый `accepted`. Полная квалификация RF-116, Composite, проверка
перед записью, ETL и выпуск здесь не запускались.

## Повторная проверка

В корне репозитория с активированным окружением проекта выполните команды
PowerShell ниже без оптимизации Python. Без переменных архива проверки
воспроизводят сверку файлов Git. Для чтения исходников задайте
`RF208_SOURCES` как корень с архивами из манифеста #14836,
`RF208_DOG` как путь к TSV контрольного RyR2 с хешем из #14837.
Блоки #14836–#14838 сверяют расшифровку, Delta, первичные записи UniProtKB
и контрольный TSV. Последний блок повторяет сборку в памяти и при наличии
архива измеряет также штатное чтение. Если версия валидатора изменилась,
сравнивайте с базой паспорта. Сохранённое число ложных допусков относится
только к этой версии. Хеши файлов Git вычислены после приведения CRLF к LF.

```powershell
$env:PYTHONPATH = "src"
foreach ($id in 14836,14837,14838,14839) {
    $doc = Get-Content -Raw -Encoding utf8 "reports/evidence/$id/README.md"
    $check = [regex]::Match($doc, '(?ms)^```python\r?\n(.*?)^```').Groups[1].Value
    if (-not $check) { throw "Missing verification for $id" }
    $check | python -B -
    if ($LASTEXITCODE -ne 0) { throw "Failed verification for $id" }
}
```

```python
import csv, hashlib, io, json, os
from collections import Counter, defaultdict
from pathlib import Path

if not __debug__:
    raise RuntimeError("Run without -O")
root = Path("reports/evidence")
out = root / "14839"

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def file_hash(path):
    return sha(path.read_bytes().replace(b"\r\n", b"\n"))

def read(p):
    with (root/p).open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))

def meta(issue):
    return json.loads((root/str(issue)/"manifest.json").read_bytes())

def index(items, key="decision_id"):
    result = {r[key]:r for r in items}
    assert len(result) == len(items)
    return result

def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",",":"))

def pick(row, names):
    return {k:row[k] for k in names.split()}

def papers(value):
    return set(value.split("|")) if value else set()

family = read("14836/families.csv")
activation = read("14837/activation.csv")
observations = read("14837/observations.csv")
roles = read("14838/roles.csv")
ap = index(read("14837/sources.csv"),"pmid")
rp = index(read("14838/sources.csv"),"pmid")
assert len(ap) == 51 and len(rp) == 66 and len(ap.keys() & rp.keys()) == 44
assert all(ap[k] == rp[k] for k in ap.keys() & rp.keys())
assert set().union(*(papers(x["pmids"]) for x in activation)) == ap.keys()
assert set().union(*(papers(x["studies"]) for x in roles)) == rp.keys()
references = ap | rp
assert all(v["url"] == "https://pubmed.ncbi.nlm.nih.gov/"+k+"/" for k,v in references.items())
fm, am, rm = map(meta, (14836,14837,14838))
assert fm["inputs"]["gold"] == am["delta"] == rm["delta"]
assert fm["inputs"]["uniprot"] == am["uniprot"] == rm["uniprot"]
assert fm["cohort_ids_sha256"] == am["cohort"] == rm["cohort"]
assert not fm["inputs"]["appendix"]["allow_qualification"]
assert am["independent_review"] == rm["independent_review"] == "NOT_RUN"
assert not (fm["human_review"] or am["profile_writes"] or rm["profile_writes"])

def integrate(fs, acts, rs, obs):
    F, A, R = map(index, (fs,acts,rs))
    assert len(F) == 83 and F.keys() == A.keys() == R.keys()
    assert len(index(fs,"target_id")) == 83
    assert sha("".join(k+"\n" for k in sorted(index(fs,"target_id"))).encode()) == am["cohort"]
    contexts = defaultdict(list)
    assert len(obs) == len(set(map(encode,obs))) == 16
    for v in obs:
        did = v["decision_id"]
        assert did in A and v["accession"] == A[did]["accession"]
        assert v["pmid"] in papers(A[did]["pmids"])
        contexts[did].append(pick(v,"pmid system stimuli logic readout"))
    assert len(contexts) == 11
    result = []
    for did in sorted(F):
        f,a,r = F[did],A[did],R[did]
        identity = "decision_id target_id component_id accession taxonomy_id entry_version sequence_version"
        assert pick(f,identity) == pick(a,identity) == pick(r,identity)
        assert pick(f,"gene flag length") == pick(a,"gene flag length")
        assert a["sequence_sha256"] == r["sequence_sha256"] and did == "RF208-F1-"+f["target_id"]
        assert a["profile_write"] == r["profile_write"] == "0"
        assert a["mechanism_decision"] == r["transfer"] == "HOLD"
        assert a["limit"] and r["reason"] and f["effective_subclasses"] == "[]"
        assert (f["flag"] == "Fragment") == (a["assessment"] == "FRAGMENT") == (r["role"] == "FRAGMENT_UNKNOWN")
        assert (f["route"] == "parent") == (a["assessment"] == "PARTNER") == (r["role"] in {"AUXILIARY","AUX_CANDIDATE"})
        observed = a["assessment"] == "OBSERVED"
        assert observed == bool(contexts[did])
        supported = r["finding"] == "EXPERIMENT_ONLY"
        assert r["finding"] == ("WITHHOLD" if r["role"] in {"AUX_CANDIDATE","FRAGMENT_UNKNOWN","UNRESOLVED"} else "EXPERIMENT_ONLY")
        assert not supported or r["studies"]
        scope = {(True,True):"BOTH_CONTEXTS", (True,False):"ACTIVATION_CONTEXT",
                 (False,True):"ROLE_CONTEXT", (False,False):"WITHHOLD_FUNCTION"}[observed,supported]
        receiver = {"parent":"TC-RF-205","subclass":"TC-RF-206","review_required":"TC-RF-208"}[f["route"]]
        citations = sorted(papers(a["pmids"]) | papers(r["studies"]))
        result.append({
            **pick(f,identity+" gene organism gold_name length flag"), "sequence_sha256":a["sequence_sha256"],
            **pick(f,"a_row route proposed_parent original_subclass"), "review_route":receiver,
            "effective_class":"Ion Channel", **pick(f,"gold_status effective_source effective_subclasses"),
            **pick(f,"official_verdict iuphar_match_status iuphar_annotation_status iuphar_target_id"),
            **pick(f,"iuphar_family_ids iuphar_family_paths conflict_codes match_hints"),
            **pick(f,"kb_verdict uniprot_family interpro_family source"),
            "activation_basis":a["assessment"], "activation_limit":a["limit"], "activation_pmids":a["pmids"],
            "observations":encode(sorted(contexts[did],key=encode)), "activation_transfer":a["mechanism_decision"],
            **pick(r,"role finding"), "role_reason":r["reason"], "role_pmids":r["studies"], "role_transfer":r["transfer"],
            "study_urls":"|".join(references[p]["url"] for p in citations),
            "functional_scope":scope, "rf216":"CONTEXT_ONLY" if observed else "WITHHOLD",
            "class_change":"HOLD", "profile_write":"0"
        })
    return result

expected = integrate(family,activation,roles,observations)
assert expected == integrate(family[::-1],activation[::-1],roles[::-1],observations[::-1])

def validate(rows):
    assert index(rows) == index(expected)
    return index(rows,"target_id")

rejections = Counter()

def reject(fn, *args):
    try:
        fn(*args)
    except AssertionError:
        rejections[fn.__name__] += 1
        return
    raise AssertionError("Substitution not detected")

def controls(rows):
    by = validate(rows)
    assert by == validate(rows[::-1])
    def case(num):
        return by["CHEMBL"+num]
    def mutate(items, num, **fields):
        return [dict(x,**fields) if x["target_id"] == "CHEMBL"+num else x for x in items]
    assert Counter(x["review_route"] for x in rows) == {"TC-RF-205":18,"TC-RF-206":64,"TC-RF-208":1}
    assert case("4129")["route"] == "review_required"
    assert {x["target_id"] for x in rows if x["iuphar_target_id"]} == {
        "CHEMBL1250412","CHEMBL1628470","CHEMBL3714706","CHEMBL3721309"}
    for x in rows:
        if x["iuphar_target_id"]:
            assert json.loads(x["iuphar_family_ids"]) == ["471","78"]
            assert len(json.loads(x["iuphar_family_paths"])) == 2 and x["iuphar_annotation_status"] == "conflicting"
        assert x["activation_transfer"] == x["role_transfer"] == x["class_change"] == "HOLD"
        assert not int(x["profile_write"])
    assert case("3585")["activation_basis"] == "NEGATIVE_TEST"
    assert case("4872")["role"] == "AUXILIARY" and case("4872")["observations"] == "[]"
    assert case("5772")["role"] == "HETERO_COMPONENT" and case("6066437")["role"] == "MONOMER"
    assert case("1075236")["role"] == "FRAGMENT_UNKNOWN" and case("2268011")["role"] == "CURRENT_ASSOCIATED"
    def obs(num):
        return json.loads(case(num)["observations"])
    assert case("4907")["role"] == "MULTIPLE_ASSEMBLIES" and obs("4907")[0]["stimuli"] == "cGMP"
    assert case("5132")["original_subclass"] == "VGIC"
    assert {(v["stimuli"],v["logic"]) for v in obs("5132")} == {(s,"separate") for s in ("heat","low_pH","capsaicin")}
    assert Counter(v["logic"] for v in obs("3288")) == {"coapplied":1,"priming_only":2}
    assert (case("3288")["accession"],case("3288")["component_id"],case("3288")["taxonomy_id"]) == ("P11716","5787","9986")
    assert (case("4020")["accession"],case("4020")["component_id"],case("4020")["taxonomy_id"]) == ("Q8WN72","2339","9615")
    assert case("4020")["functional_scope"] == "WITHHOLD_FUNCTION" and not obs("4020")
    assert "27662087" not in case("4020")["study_urls"]
    reject(validate,rows[:-1])
    reject(validate,rows[1:]+[rows[1]])
    reject(integrate,family,activation,roles,observations[:-1])
    reject(integrate,family,activation,roles,observations[1:]+[observations[1]])
    for field in "component_id accession taxonomy_id entry_version sequence_version sequence_sha256 flag length".split():
        reject(integrate,family,mutate(activation,"4020",**{field:"invalid"}),roles,observations)
    reject(integrate,family,activation,mutate(roles,"4020",role=case("3288")["role"]),observations)
    reject(integrate,family,activation,mutate(roles,"4872",role="PORE_EVIDENCE"),observations)
    reject(validate,mutate(rows,"1250412",iuphar_family_paths="[]"))
    reject(validate,mutate(rows,"5132",observations=encode(obs("5132")[:1])))
    reject(validate,mutate(rows,"5772",role="MONOMER"))
    reject(validate,mutate(rows,"4020",study_urls=case("3288")["study_urls"]))
    reject(validate,mutate(rows,"3288",observations=encode([dict(v,logic="single") for v in obs("3288")])))
    reject(validate,mutate(rows,"4872",observations=case("5132")["observations"]))
    reject(validate,mutate(rows,"4129",review_route="TC-RF-206"))
    for field,value in {"effective_subclasses":'["Hydrolase"]',"role_transfer":"ALLOW",
                        "activation_transfer":"voltage","profile_write":"1"}.items():
        for row in rows:
            reject(validate,mutate(rows,row["target_id"][6:],**{field:value}))
    return {k:dict(Counter(x[k] for x in rows)) for k in
            ("review_route","official_verdict","kb_verdict","activation_basis","role","finding","functional_scope","rf216")}

def replay_gold(registry):
    from deltalake import DeltaTable
    from bioetl.domain.normalization.target_effective_subclass import valid_effective_subclasses
    spec = am["delta"]
    path = Path(os.environ["RF208_SOURCES"])/spec["path"]
    table = DeltaTable(str(path),version=13)
    assert table.metadata().id == spec["table_id"] and table.version() == spec["version"]
    assert [sha(Path(p).read_bytes()) for p in table.file_uris()] == spec["part_sha256"]
    assert sha((path/"_delta_log/00000000000000000013.json").read_bytes()) == spec["log_sha256"]
    source = table.to_pyarrow_table(filters=[("target_id","in",list(registry))]).to_pylist()
    assert index(source,"target_id").keys() == registry.keys()
    def matches(row):
        saved = registry[row["target_id"]]
        fields = ("effective_class effective_subclasses iuphar_family_ids iuphar_family_paths "
                  "iuphar_annotation_status iuphar_match_status iuphar_target_id effective_source conflict_codes")
        return (all((row[k] or "") == saved[k] for k in fields.split())
                and row["target_class_profile_sha256"] == spec["profile_sha256"]
                and row["decision_status"] == saved["gold_status"]
                and row["taxonomy_id"] == int(saved["taxonomy_id"])
                and row["primary_component_id"] == int(saved["component_id"])
                and json.loads(row["component_accessions"]) == [saved["accession"]])
    altered = [dict(g,effective_subclasses='["Hydrolase"]') for g in source]
    assert all(map(matches,source)) and not any(map(matches,altered))
    return {"registry_originals":sum(map(matches,source)), "registry_false_accepts":sum(map(matches,altered)),
            "plain_originals":sum(map(valid_effective_subclasses,source)),
            "plain_false_accepts":sum(map(valid_effective_subclasses,altered))}

assert file_hash(out/"passport.json") == "3e417c3fd21d84c2c90d2b77b6038c90b7d22463b34bdaba865545aebcb9c1c7"
passport = json.loads((out/"passport.json").read_bytes())
for name,digest in passport["source_sha256_lf"].items():
    assert file_hash(Path(name)) == digest, name
assert passport["delta"] == am["delta"] and passport["additional_control"] == am["control"]
assert passport["appendix"] == fm["inputs"]["appendix"]
assert passport["cohort_ids_sha256"] == am["cohort"]
assert file_hash(out/"channels.csv") == passport["channels_csv_sha256_lf"]
rows = read("14839/channels.csv")
assert rows == expected
assert controls(rows) == passport["integration"]["counts"]
assert rejections == passport["controls"]["rejected"] and sum(rejections.values()) == 353
print("Integration passed",len(rows),"rows",len(observations),"observations",len(references),"papers",dict(rejections))
if os.environ.get("RF208_SOURCES"):
    actual = replay_gold(index(rows,"target_id"))
    print("Diagnostic only",actual)
    assert actual == passport["rf116"]["diagnostic"], "RF-116 behaviour changed. Recheck the pinned revision."
else:
    print("Gold diagnostic skipped")
```
