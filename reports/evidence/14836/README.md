# RF-208. Сверка семейств каналов, редакция 1

Для #14836 проверены 83 записи. По четырём сохраняются обе официальные
ветви GtoPdb, по 79 нет основания присвоить официальное семейство.
На оси UniProtKB подтверждены 55 записей метаданных о семействе.
Эти два результата относятся к одним и тем же 83 компонентам.

В `families.csv` одна строка на `target_id`. Ключ `decision_id` связывает
результат с компонентом, таксоном, accession и версией записи.
В `manifest.json` указаны база, версии, пути, SHA-256 и счётчики. Данные
Gold, классы, подклассы и предложения A не изменялись. Независимой научной
приёмки не было. В #14655 остаются механизм (#14837), роль (#14838)
и регрессия (#14839).

## Состав и происхождение

[Решение владельца по A](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14629#issuecomment-7890569303)
разрешает техническую сверку состава по расшифровке. Подписи не будет.
Проверены все 254 ключа среди 9 142 в ChEMBL 37, Delta Gold v13,
профиль `v37-offline-005`. Выбор по исходному `effective_class=Ion Channel`
совпал по каждому ID с `ids-Ion-Channel.csv` и с `RECONSTRUCTED_103`
по `parent_l2c` в #14794. Отбор по `parent_operational` потерял бы 15 ID.
Все 83 в #14794 остаются `withheld`, квалификация RF-116 имеет статус
`NOT_RUN`. Хеш списка считается по сортированным ID в UTF-8 с LF после каждого.

| Маршрут A | Число | Обе ветви GtoPdb | Неоднозначно | Без точной связи | Приняты метаданные UniProtKB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Предложен переход в Other Protein Target | 18 | 0 | 0 | 18 | 15 |
| Класс сохранён, предложен подкласс | 64 | 4 | 3 | 57 | 39 |
| Класс сохранён, нужна проверка CHEMBL4129 | 1 | 0 | 0 | 1 | 1 |

Поля `a_row`, `route`, `original_subclass` и `proposed_parent` передают
происхождение предложения. У 18 предложений смены родителя два удержания
по TrEMBL (CHEMBL2363080 и CHEMBL3985) и одно по отсутствию явного
семейства (CHEMBL2363079). В A встречаются 54 VGIC, 17 LGIC и 12 OtherIC.
Из этих меток нельзя получить официальный путь или способ активации.
У всех 83 в Gold пусты `iuphar_class`, `iuphar_subclasses`
и `effective_subclasses`. Статусы Gold `resolved` (76) и
`requires_review` (7) сохранены отдельно.

## Официальное семейство

Сверены [выгрузка IUPHAR/BPS Guide to PHARMACOLOGY](https://www.guidetopharmacology.org/DATA/targets_and_families.csv)
2026.3.1 от 12.10.2026, `targets.json` и `_IUPHAR_family.csv`.
У каждой строки проверена точная пара таксон и accession. У выгрузки есть
отдельные столбцы SwissProt для человека, мыши и крысы. В `provider_records`
номер `sourceRecord` начинается с 1 после комментария и заголовка.
В путях Gold сохраняются числовые узлы. Служебная строка `0690-2`
между 690 и 698 учитывается при обходе и пропускается в числовом пути.

- `PRESERVE_BOTH` у CHEMBL1628470 (498, TRPM6) и CHEMBL1250412,
  CHEMBL3714706, CHEMBL3721309 (499, TRPM7). Сохранены
  `690/698/678/450/471` (ChaK, тип `enzyme` в исходной выгрузке)
  и `689/696/78` (TRP, `vgic`). У 471 в локальной иерархии значение
  `Type_name` указывает на ионный канал. Оно не заменяет исходный тип.
  Статус `conflicting` сохранён. [Исследование TRP-PLIK](https://pubmed.ncbi.nlm.nih.gov/11161216/)
  даёт контекст для двух функций TRPM7. Ветви подтверждены самой выгрузкой.
- `HOLD_AMBIGUOUS` у CHEMBL2365, CHEMBL4745 и CHEMBL5772.
  `match_hints` хранит числовые кандидаты из ссылок Gold. У мышиного
  CHEMBL4745 accession E9Q401, у цели 748 в колонке мыши Q9ERN6.
  Обратная ссылка 748 не разрешает это расхождение.
- `HOLD_NO_MATCH` у 76 строк со статусом `source_unavailable`.
  Пустой список означает отсутствие точной связи в проверенном релизе.
  Наличие семейства в другой базе или совпадение имени не заменяет связь.

## Сведения UniProtKB

Для всех 83 перечитаны первичные записи UniProtKB 2026_04 из семи
сохранённых партий. Ссылки `source` ведут на актуальные карточки.
Версию определяют архив, `entry_version` и `sequence_version`.
Проверены поля `SIMILARITY`, коды ECO и выбранные в RF-003b ссылки InterPro.
Названия InterPro извлечены из тех же записей. Исключённые в RF-003b
устаревшие номера не возвращаются. `gene` взят из RF-003b, пустое имя
не достраивалось. Пустой `flag` означает отсутствие флага в записи.
Длина относится к записи UniProtKB. Она не определяет исследованную конструкцию.

| Статус по убыванию приоритета | Число | Основание |
| --- | ---: | --- |
| `HOLD_FRAGMENT` | 9 | Фрагмент. Аннотацию целого белка на него не переносим |
| `HOLD_XREF_ONLY` | 5 | Есть семейная ссылка InterPro, нет явного `SIMILARITY` |
| `HOLD_UNREVIEWED` | 14 | Явное семейство есть только в записи TrEMBL |
| `ACCEPT_KB_METADATA` | 55 | В Swiss-Prot есть явное утверждение о семействе без флага фрагмента |

У 74 есть `SIMILARITY`, у 82 есть выбранная семейная ссылка InterPro.
У CHEMBL3808271 отсутствуют оба сигнала, запись помечена фрагментом.
Эти признаки характеризуют конкретные записи. Они не присваивают пору,
проводимость, роль, механизм, новый класс или подкласс. Например, у
CHEMBL4872 зафиксировано семейство KCNE, а у CHEMBL2268011 присутствует
ссылка ClC. Из этого не следует самостоятельная проводимость либо выбор
между каналом и обменником.

CHEMBL3288, компонент 5787, таксон 9986, P11716, 5 037 остатков,
имеет запись о семействе RyR1 кролика. [Структура 5TAZ и работа PMID 27662087](https://www.rcsb.org/structure/5TAZ)
относятся к этому белку. CHEMBL4020, компонент 2339, таксон 9615,
Q8WN72 соответствует фрагменту RyR2 собаки длиной 172 остатка.
IPR015925 объединяет Ryanodine/IP3 receptor. [Работа о RyR2](https://pubmed.ncbi.nlm.nih.gov/11274202/)
различает измерения канала и изучение связывания на белковых конструкциях.
Прямого измерения проводимости именно Q8WN72 здесь не установлено.
Границы конструкции, сопоставление с полноразмерным RyR2 собаки
и собственная проводимость фрагмента остаются открытыми в #14655.

Источники данных приводятся с указанием авторства
[UniProt Consortium](https://www.uniprot.org/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/))
и [IUPHAR/BPS](https://www.guidetopharmacology.org/)
([ODbL](https://opendatacommons.org/licenses/odbl/1-0/),
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)).

## Повторение проверки

Обе проверки прошли на 83 оригиналах. Во всех 83 копиях для каждого
поля отклонена отдельная замена таксона, компонента, accession, семейства
UniProtKB, официального решения и списка подклассов. Отклонены 79 добавлений
семейства 78 без связи, по четыре утраты пути и записи поставщика,
назначение 748 по обратной ссылке, перенос RyR1 на Q8WN72 и повышение
статуса фрагмента. Списки из 93 ID RF-005c, с дубликатом и с подменой
одного ID при сохранении размера не совпадают с контрольным хешем.

**Известная проблема #14635.** При замене `effective_subclasses` на
`["Hydrolase"]` в копиях всех 83 строк отдельная проверка реестра
отвергла подмены. При диагностике `valid_effective_subclasses(row)`
без независимого `accepted` приняла 83 оригинала и все 83 подмены.
Ноль ложных допусков для #14655 не достигнут. Пути Composite, проверка
перед записью, ETL и квалификация релиза здесь не выполнялись.

В корне репозитория с указанными в манифесте версиями файлов запустите
блок Python ниже без `-O`. Первая часть проверяет только файлы из Git.
Для повторного чтения физических входов задайте `RF208_SOURCES` как
корень с архивом по относительным путям `manifest.json`. Без этой
переменной повторное чтение явно пропускается. Для отдельного измерения
#14635 включите также `RF208_DIAGNOSTIC=1` и `PYTHONPATH=src`.
Команды PowerShell для активного окружения проекта берут код из этого файла.

```powershell
$doc = Get-Content -Raw -Encoding utf8 reports/evidence/14836/README.md
$check = [regex]::Match($doc, '(?ms)^```python\r?\n(.*?)^```').Groups[1].Value
if (-not $check) { throw 'Missing verification block' }
$check | python -B -
```

```python
import csv, json, os
from collections import Counter
from pathlib import Path
from hashlib import sha256
if not __debug__:
    raise RuntimeError('Run without -O')
e = Path("reports/evidence")
out = e / "14836"
old = e / "target-gold-v13"
gt = Path("configs/reference/iuphar/2026.3.1")
def digest(file):
    return sha256(file.read_bytes()).hexdigest()
def rows(file):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))
def doc(file):
    return json.loads(file.read_bytes())
def keyhash(keys):
    return sha256("".join(k + "\n" for k in sorted(keys)).encode()).hexdigest()
p = e / "14794/input-manifest.json"
src = doc(old / "rf003b-review.json")["sources"]
gold = doc(old / "rf211-compatibility.json")["delta"]
pins = doc(p)["appendix_A"]
assert digest(out/"manifest.json") == "a86eba582656fc4d567384bd4f488468e4dfc0b38d056cf6ae31b6e72838c79c"
manifest = doc(out/"manifest.json")
for name,sha in manifest["repo_sha256"].items():
    assert digest(Path(name)) == sha, name
assert digest(out/"families.csv") == manifest["families_csv_sha256"]
assert not pins["allow_qualification"] and pins["status"] == "LABELS_AND_KEYS_CHECKED_NOT_SIGNED"

def index(items):
    result = {r["target_id"]: r for r in items}
    assert len(result) == len(items)
    return result

cases = [r for r in doc(p)["cases"] if r["group"] == "RECONSTRUCTED_103"
         and r["parent_l2c"] == "Ion Channel"]
keys = sorted(index(cases))
assert len(keys) == 83 and keyhash(keys) == manifest["cohort_ids_sha256"]
assert all(r["input"] == "withheld" for r in cases)
assert sum(r["parent_operational"] == "Receptor" for r in cases) == 15
other = sorted(r["target_id"] for r in rows(old/"rf005c-remaining.csv") if r["parent"] == "Ion Channel")
assert len(set(other)) == 93 and set(keys) < set(other)
prior = index([r for r in rows(old/"rf003b-review.csv") if r["target_id"] in keys])
gt_raw = gt/"sources/acquisition/raw/targets_and_families.csv"
with gt_raw.open(encoding="utf-8-sig") as stream:
    assert "2026.3.1" in next(stream)
    raw = list(csv.DictReader(stream))
targets = doc(gt/"targets.json")
tree = {r["family_id"]:r for r in rows(gt/"sources/reviewed/_IUPHAR_family.csv")}
def lineage(fid):
    node, path, seen = fid.zfill(4), [], set()
    while node:
        assert node not in seen
        seen.add(node)
        if node.isdigit():
            path.insert(0, str(int(node)))
        node = tree[node]["parent_family_id"]
    return dict(family_id=fid, root_to_leaf=path)
def provider(taxon, uid):
    spec = {"9606":"Human", "10090":"Mouse", "10116":"Rat"}.get(taxon)
    hits = [(n,r) for n,r in enumerate(raw,1) if spec and uid in r[spec+" SwissProt"].split("|")]
    found = [r for r in targets if r["taxonId"] == taxon and uid in r["uniprotIds"]]
    if not hits:
        assert not found
        return "", [], [], []
    target, = found
    assert {r["Target id"] for n,r in hits} == {target["targetId"]}
    evidence = [dict(familyId=r["Family id"], familyName=r["Family name"],
                     familyType=r["Type"], sourceRecord=n) for n,r in hits]
    families = sorted({r["Family id"] for n,r in hits})
    assert target["familyRows"] == evidence and target["familyIds"] == families == ["471","78"]
    assert target["source_sha256"] == src["gtopdb"]["raw_sha256"]
    return target["targetId"], families, [lineage(f) for f in families], evidence

def kb_verdict(flag, entry, family):
    if flag == "Fragment":
        return "HOLD_FRAGMENT"
    if not family:
        return "HOLD_XREF_ONLY"
    if entry == "UniProtKB unreviewed (TrEMBL)":
        return "HOLD_UNREVIEWED"
    assert entry == "UniProtKB reviewed (Swiss-Prot)"
    return "ACCEPT_KB_METADATA"

def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",",":"))

def portable(r):
    k, uid, tax = r["target_id"], r["accession"], r["taxonomy_id"]
    t = prior[k]
    for name in ("accession","component_id","taxonomy_id","organism","gold_name","gold_status",
                 "entry_type","entry_version","sequence_version","gene","uniprot_family","interpro_family"):
        assert t[name] == r[name], (k,name)
    assert t["identity_status"] == "matched" and t["kb_taxon"] == tax
    assert t["target_class"] == "Ion Channel" and t["gold_l2"] == "[]"
    official, fids, paths, evidence = provider(tax,uid)
    assert official == r["iuphar_target_id"] == t["gtopdb_direct"]
    assert compact(fids) == r["iuphar_family_ids"] and compact(paths) == r["iuphar_family_paths"]
    assert compact(evidence) == r["provider_records"]
    expected = {"matched":"PRESERVE_BOTH", "ambiguous":"HOLD_AMBIGUOUS",
                "source_unavailable":"HOLD_NO_MATCH"}[r["iuphar_match_status"]]
    assert bool(official) == (expected == "PRESERVE_BOTH")
    assert r["official_verdict"] == expected
    assert r["kb_verdict"] == kb_verdict(r["flag"], r["entry_type"], r["uniprot_family"])
    assert r["source"] == src["uniprot_url"].format(accession=uid)
    assert r["decision_id"] == "RF208-F1-" + k
    assert r["effective_subclasses"] == "[]"
    assert r["flag"] in {"", "Precursor", "Fragment"}
    assert r["proposed_parent"] == ("Other Protein Target" if r["route"] == "parent" else "Ion Channel")
    assert r["iuphar_annotation_status"] == ("conflicting" if official else "")
    assert r["match_hints"] == {"CHEMBL2365":"749","CHEMBL4745":"748","CHEMBL5772":"1489|2382"}.get(k,official)

def checks(items):
    records = index(items)
    assert sorted(records) == keys
    for r in items:
        portable(r)
    assert Counter(r["route"] for r in items) == {"parent":18,"subclass":64,"review_required":1}
    assert records["CHEMBL4129"]["route"] == "review_required"
    assert Counter(r["original_subclass"] for r in items) == {"VGIC":54,"LGIC":17,"OtherIC":12}
    assert len({r["accession"] for r in items}) == 83
    def reject(r, **change):
        try:
            portable(dict(r,**change))
        except AssertionError:
            return
        raise AssertionError((r["target_id"],change))
    for r in items:
        reject(r,taxonomy_id="0")
        reject(r,accession="missing")
        reject(r,component_id="0")
        reject(r,effective_subclasses='["Hydrolase"]')
        reject(r,uniprot_family=r["uniprot_family"]+"?")
        reject(r,official_verdict="PRESERVE_BOTH" if not r["iuphar_target_id"] else "HOLD_NO_MATCH")
        if r["iuphar_target_id"]:
            reject(r,iuphar_family_paths=compact(json.loads(r["iuphar_family_paths"])[:1]))
            reject(r,provider_records=compact(json.loads(r["provider_records"])[:1]))
        else:
            reject(r,iuphar_family_ids='["78"]')
    reject(records["CHEMBL4745"],iuphar_target_id="748")
    f,whole = records["CHEMBL4020"],records["CHEMBL3288"]
    assert (f["flag"], f["length"], f["accession"]) == ("Fragment","172","Q8WN72")
    assert (whole["length"], whole["accession"]) == ("5037","P11716")
    reject(f,uniprot_family=whole["uniprot_family"],kb_verdict=whole["kb_verdict"])
    reject(f,kb_verdict="ACCEPT_KB_METADATA")
    for bad in (other, keys[:-1]+[keys[0]], keys[:-1]+[next(k for k in other if k not in keys)]):
        assert keyhash(bad) != manifest["cohort_ids_sha256"]
    return {n:dict(Counter(r[n] for r in items)) for n in
            ("route","official_verdict","kb_verdict","flag","original_subclass","gold_status","effective_source")}

def physical():
    from deltalake import DeltaTable
    local = Path(os.environ["RF208_SOURCES"])
    sources = manifest["inputs"]
    a = local / sources["appendix"]["path"]
    d = local / sources["gold"]["path"]
    for name,sha in sources["appendix"]["sha256"].items():
        assert digest(a/name) == sha == pins["sha256"][name]
    ap = index(rows(a/"A-transcription-normalized.csv"))
    assert len(ap) == 254 and keyhash(ap) == sources["appendix"]["ids_sha256"]
    assert sorted(index(rows(a/"ids-Ion-Channel.csv"))) == keys
    dt = DeltaTable(str(d),version=13)
    assert dt.metadata().id == gold["id"] and dt.version() == 13
    assert [digest(Path(f)) for f in dt.file_uris()] == gold["inputs"]["full"]["part_sha256"]
    assert digest(d/"_delta_log/00000000000000000013.json") == gold["inputs"]["full"]["log_sha256"]
    all_rows = index(dt.to_pyarrow_table(columns=["target_id","effective_class"]).to_pylist())
    assert len(all_rows) == 9142 and keyhash(all_rows) == gold["ids_sha256"]
    assert sorted(k for k in ap if all_rows[k]["effective_class"] == "Ion Channel") == keys
    data = index(dt.to_pyarrow_table(filters=[("target_id","in",keys)]).to_pylist())
    if os.environ.get("RF208_DIAGNOSTIC") == "1":
        from bioetl.domain.normalization.target_effective_subclass import valid_effective_subclasses
        before = sum(valid_effective_subclasses(g) for g in data.values())
        after = sum(valid_effective_subclasses(dict(g,effective_subclasses='["Hydrolase"]'))
                    for g in data.values())
        print("Diagnostic only, plain reader accepted originals / mutations",before,after)
    kb = {}
    for batch,sha in src["uniprot_sha256"].items():
        file = local/sources["uniprot"]["path"]/batch
        assert digest(file) == sha
        for u in doc(file)["results"]:
            assert u["primaryAccession"] not in kb
            kb[u["primaryAccession"]] = batch,u
    for k in keys:
        g, h, t = data[k], ap[k], prior[k]
        assert g["entity_id"] == "chembl:" + k and g["target_type"] == "SINGLE PROTEIN"
        assert g["target_class_profile_sha256"] == gold["profile_sha256"]
        assert g["effective_class"] == h["parent"] == "Ion Channel"
        assert not g["species_group_flag"] and g["taxonomy_id"] == int(t["taxonomy_id"])
        assert json.loads(g["component_ids"]) == [g["primary_component_id"]] == [int(t["component_id"])]
        assert json.loads(g["component_types"]) == ["PROTEIN"]
        assert json.loads(g["component_relationships"]) == ["SINGLE PROTEIN"]
        uid, = json.loads(g["component_accessions"])
        batch,u = kb[uid]
        assert u["organism"]["taxonId"] == g["taxonomy_id"]
        assert not any(g[n] for n in ("iuphar_class","iuphar_family_name","iuphar_family_id",
                                      "iuphar_type_raw","iuphar_type_name","iuphar_type_index"))
        assert g["iuphar_subclasses"] == g["effective_subclasses"] == "[]"
        assert g["effective_subclass_projection_version"] == "1.1.0"
        texts = [v for c in u.get("comments",[]) if c["commentType"] == "SIMILARITY" for v in c["texts"]]
        family = " | ".join(sorted(v["value"] for v in texts))
        eco = sorted({e["evidenceCode"] for v in texts for e in v.get("evidences",[])})
        ipr = {x["id"]:x["properties"][0]["value"] for x in u.get("uniProtKBCrossReferences",[])
               if x["database"] == "InterPro"}
        names = [ipr[i] for i in t["interpro_family"].split("|") if i]
        flag = u["proteinDescription"].get("flag","")
        refs = json.loads(g["classification_evidence_refs"])["match_evidence_ids"]
        hints = sorted({x.split("/")[2] for x in refs if "/match/" in x and x.split("/")[2].isdigit()})
        status = g["iuphar_match_status"]
        verdict = {"matched":"PRESERVE_BOTH","ambiguous":"HOLD_AMBIGUOUS",
                   "source_unavailable":"HOLD_NO_MATCH"}[status]
        raw_fields = {n:(g[n] or "") for n in ("iuphar_match_status","iuphar_annotation_status",
            "iuphar_source_completeness","iuphar_target_id","iuphar_family_ids","iuphar_family_paths",
            "conflict_codes","effective_source","effective_subclasses")}
        yield dict(decision_id="RF208-F1-"+k, target_id=k, component_id=t["component_id"], accession=uid,
            taxonomy_id=t["taxonomy_id"], organism=g["organism"], gold_name=g["pref_name"],
            gold_status=g["decision_status"], gene=t["gene"], a_row=h["source_row"], route=h["route"],
            original_subclass=h["original_subclass"], proposed_parent=h["proposed_parent"],
            official_verdict=verdict, **raw_fields, match_hints="|".join(hints),
            provider_records=compact(provider(t["taxonomy_id"],uid)[3]),
            kb_verdict=kb_verdict(flag,u["entryType"],family), entry_type=u["entryType"],
            entry_version=str(u["entryAudit"]["entryVersion"]), sequence_version=str(u["entryAudit"]["sequenceVersion"]),
            flag=flag, length=str(u["sequence"]["length"]), uniprot_family=family,
            evidence_codes="|".join(eco), interpro_family=t["interpro_family"], interpro_names="|".join(names),
            batch=batch, source=src["uniprot_url"].format(accession=uid))

items = rows(out/"families.csv")
assert checks(items) == manifest["counts"]
print("Repository checks passed", len(items))
if os.environ.get("RF208_SOURCES"):
    assert list(physical()) == items
    print("Source replay passed", len(items))
else:
    print("Source replay skipped")
```
