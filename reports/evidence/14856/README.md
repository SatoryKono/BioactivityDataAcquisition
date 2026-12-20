# TC-RF-216 · Инвентарь механизмов активации и условий наблюдения

Для #14856 сведены три результата RF-208 по всем 83 ключам.
`inventory.json` версии 1 имеет SHA-256
`73f47b202056137a6ccef42e03973ee861166a64b07a0fa6e83abd0f1e513aaa`
при LF. В нём закреплены хеши входов, ключи, область вывода, индивидуальные
причины и ссылки на 18 наблюдений. Новых объектов и нерассмотренных ID нет.

**Ось отключена.** В соответствии с ADR-068 ни одно утверждение об
открытии не записано в профиль. Несколько опытов на одну цель живут в
журнале наблюдений. Поле `gating_mechanism` отсутствует, официальная
иерархия и `effective_subclasses` сохранены. Никакой результат этого
прохода не увеличивает покрытие конкретных подклассов.

## Разбор 83 субъектов

- У семи субъектов приняты восемь ответов в пределах указанной системы.
  Сохраняются экспериментальная конструкция и измеренный эффект.
  Соответствие конкретной изоформе записи Gold требует отдельного
  подтверждения. Нет автоматического допуска на уровне мишени.
- У шести есть только контекст (десять наблюдений). У RyR1
  [совместное воздействие и две пробы по отдельности](https://pubmed.ncbi.nlm.nih.gov/27662087/)
  учитываются раздельно. Одновременное присутствие веществ не доказывает,
  что каждое из них обязательно. У [CLH-3](https://pubmed.ncbi.nlm.nih.gov/11231150/)
  логика двух воздействий не установлена. Для K2P нативный ток
  [при растяжении](https://pubmed.ncbi.nlm.nih.gov/16248991/) не выделяет
  одну конкретную сборку. Для человеческой ANO2 не разрешён выбор
  конструкции. У TRPV1 три кальциевых ответа остаются косвенными.
  У [NaX](https://pubmed.ncbi.nlm.nih.gov/35301303/) обычный ответ
  на напряжение не подтверждён в испытанной системе.
- У 70 нет применимого измерения. Подробности указаны в `limit` и по
  `decision_id` в журналах #14837 и #14838. Для Kir различаются
  выпрямление и торможение нуклеотидами, для BK не установлен вклад
  каждого стимула у конкретной формы, для IP3R связывание не измеряет
  открытие изолированной цепи. TRPM6/7 нельзя характеризовать только
  по киназной активности. Фрагменты и вспомогательные цепи не получили
  стимула партнёра.

## Перечень прямых ответов

| Условие | Исследованный объект и границы |
| --- | --- |
| Желчные кислоты | [Крысиный BLINaC](https://pubmed.ncbi.nlm.nih.gov/22735174/), ответ на желчные кислоты. Принадлежность к ASIC не устанавливает активацию протонами. |
| Агонист 5-HT3 | [Гомомер в HEK293](https://pubmed.ncbi.nlm.nih.gov/9463477/), область ограничена исследованной конструкцией морской свинки. |
| Внутриклеточный кальций | [Мышиная TMEM16B](https://pubmed.ncbi.nlm.nih.gov/19475416/), регистрировали хлоридный ток. Ион тока и активатор различаются. |
| cGMP | [Гомомер CNGA1](https://pubmed.ncbi.nlm.nih.gov/9675183/), отдельный от нативного гетеромера. |
| Ацетилхолин и никотин | [Гомомер α7 в ооцитах](https://pubmed.ncbi.nlm.nih.gov/1702646/), два отдельных ответа, без объединения стимулов. |
| Никотиновые агонисты | [Полноразмерная бычья α7](https://pubmed.ncbi.nlm.nih.gov/7620615/), дополнительный опыт из #14838. Вариант с делецией исключён. |
| Растяжение мембраны | [Человеческая TMEM63A](https://pubmed.ncbi.nlm.nih.gov/38189136/), ток при изменении давления в системе без Piezo1. |

`stimuli` хранит стимулы одного опыта, `logic` вид предъявления,
`readout` измеренный эффект. Модуляция партнёра, величина проводимости,
селективность и [структурное семейство](https://doi.org/10.1111/bph.16178)
не используются для заполнения механизма. Отрицательный контроль NaX
добавлен по источнику #14837. Остальные 16 исходных наблюдений сохранены.
Первичные работы указаны по PMID с DOI и хешами в двух исходных
`sources.csv`. Новые назначения, привязка узлов и выпуск схемы
не входят в инвентаризацию.

## Повторная сверка

Запустить из корня репозитория на Python с активными `assert`.
Порядок входов не влияет на результат. Изменённый ключ, подмена формы,
ошибка состава стимулов и перенос на партнёра должны обнаруживаться.

```python
import csv, hashlib, io, json
from collections import Counter
from pathlib import Path

root = Path("reports/evidence")
out = root / "14856"

def sha(b):
    return hashlib.sha256(b).hexdigest()

def digest(path):
    return sha(path.read_bytes().replace(b"\r\n", b"\n"))

def read(name):
    return list(csv.DictReader(io.StringIO((root / name).read_text(encoding="utf8"))))

def indexed(rows):
    by_key = {x["decision_id"]:x for x in rows}
    if len(by_key) != len(rows):
        raise ValueError("duplicate decision")
    return by_key

# Context codes describe reported experiments only.
systems = {
    "Q9BMK9": ("LOGIC_UNKNOWN","native_oocyte","splice form not resolved"),
    "P11716": ("STRUCTURAL","RyR1_assembly","co-exposure cannot establish necessity"),
    "Q9R0W5": ("RESPONSE","rat_BLINaC","bile acid response only"),
    "O70212": ("RESPONSE","5HT3_homomer","construct-specific agonist response"),
    "Q920B6": ("ASSOCIATION","native_myocyte","mixed endogenous currents possible"),
    "Q9NQ90": ("FORM_UNKNOWN","expression_system","human and mouse constructs"),
    "Q8CFW1": ("RESPONSE","mouse_TMEM16B","intracellular calcium in electrophysiology"),
    "Q00194": ("RESPONSE","CNGA1_homomer","exclude native CNGA1/CNGB1 complex"),
    "Q6R5A3": ("INDIRECT","VR1_CHO","calcium response does not isolate pore opening"),
    "P22770": ("RESPONSE","alpha7_homomer","two separate agonists"),
    "O94886": ("RESPONSE","human_TMEM63A","pressure clamp in Piezo1-deficient cells"),
    "P54131": ("RESPONSE","bovine_alpha7_homomer","full-length cDNA only, exclude deletion"),
    "Q01118": ("NEGATIVE","human_NaX","native response unresolved outside tested conditions"),
}

def extra(by_acc, accession, pmid, system, stimuli, logic, readout):
    return dict(decision_id=by_acc[accession], accession=accession, pmid=pmid,
                system=system, stimuli=stimuli, logic=logic, readout=readout)

def context(key, row, family, activation, role):
    accession = family["accession"]
    if row["accession"] != accession or family["flag"] == "Fragment":
        raise ValueError("subject mismatch")
    if role["role"].startswith("AUX") or activation["assessment"] == "PARTNER":
        raise ValueError("partner transfer")
    if row["pmid"] not in (activation["pmids"]+"|"+role["studies"]).split("|"):
        raise ValueError("unrelated paper")
    kind, assembly, boundary = systems[accession]
    if row["logic"] == "priming_only":
        kind = "NO_DILATION"
    if kind == "RESPONSE" and role["finding"] != "EXPERIMENT_ONLY":
        raise ValueError("unverified assembly")
    stimuli = sorted(row["stimuli"].split(","))
    evidence = dict(key=key, pmid=row["pmid"], system=row["system"],
                    assembly=assembly, stimuli=stimuli, logic=row["logic"],
                    readout=row["readout"], scope=kind, limitation=boundary)
    if not all(evidence.values()) or not all(stimuli) or len(set(stimuli)) != len(stimuli):
        raise ValueError("incomplete observation")
    if (len(stimuli)>1) != (row["logic"] in {"coapplied","logic_unresolved"}):
        raise ValueError("ambiguous stimulus grouping")
    return evidence

def inventory(families, activities, roles, experiments):
    f,a,r = map(indexed,(families,activities,roles))
    if not (f.keys() == a.keys() == r.keys() and len(f)==83):
        raise ValueError("cohort mismatch")
    by_acc = {v["accession"]:k for k,v in f.items()}
    if len(by_acc)!=83:
        raise ValueError("ambiguous accession")
    all_obs = list(experiments) + [
        extra(by_acc,"P54131","7620615","bovine alpha7 cDNA in Xenopus oocytes",
              "nicotinic_agonists","class_response","rapidly desensitizing cation currents"),
        extra(by_acc,"Q01118","35301303","human NaX in HEK293T cells and oocytes",
              "voltage_change","negative_control","no conventional voltage response")]
    subjects = []
    for k in sorted(f):
        for field in ("target_id","component_id","accession","taxonomy_id","entry_version","sequence_version"):
            if not (f[k][field] == a[k][field] == r[k][field]):
                raise ValueError("identity changed")
        if a[k]["sequence_sha256"] != r[k]["sequence_sha256"]:
            raise ValueError("sequence changed")
        events = [context(k,x,f[k],a[k],r[k]) for x in all_obs if x["decision_id"] == k]
        events.sort(key=lambda e:(e["pmid"],e["logic"],e["stimuli"]))
        if len(events)!=len({json.dumps(x,sort_keys=True) for x in events}):
            raise ValueError("duplicate observation")
        finding = ("RESPONSE_IN_SYSTEM" if any(e["scope"]=="RESPONSE" for e in events)
                   else "CONTEXT_ONLY" if events else "NO_APPLICABLE_MEASUREMENT")
        subjects.append(dict(decision_id=k,target_id=f[k]["target_id"],component_id=f[k]["component_id"],
                             taxon=f[k]["taxonomy_id"],accession=f[k]["accession"],role=r[k]["role"],
                             sequence_sha256=a[k]["sequence_sha256"],isoform_match="UNVERIFIED",
                             finding=finding,limit=a[k]["limit"] if not events else r[k]["reason"],observations=events))
    if sum(len(s["observations"]) for s in subjects)!=len(all_obs):
        raise ValueError("orphan observation")
    return subjects

args = [read(f) for f in ("14836/families.csv","14837/activation.csv","14838/roles.csv","14837/observations.csv")]
result = inventory(*args)
events = [e for x in result for e in x["observations"]]
document = json.loads((out/"inventory.json").read_bytes())
for k,value in document["source_sha256_lf"].items():
    assert digest(root/k)==value
assert document["axis_enabled"] is False and document["profile_writes"] == 0
assert document["unexamined"]==[] and document["independent_review"]=="NOT_RUN"
assert result == document["subjects"] == inventory(*(a[::-1] for a in args))
assert Counter(x["finding"] for x in result) == document["counts"] == {
    "RESPONSE_IN_SYSTEM":7,"CONTEXT_ONLY":6,"NO_APPLICABLE_MEASUREMENT":70}
assert Counter(e["scope"] for e in events) == document["observations"]
assert len(events)==18 and sum(e["scope"]=="RESPONSE" for e in events)==8
assert all("gating_mechanism" not in s and "effective_subclasses" not in s for s in result)
refs = {s["pmid"] for f in ("14837/sources.csv","14838/sources.csv") for s in read(f)}
assert all(e["pmid"] in refs for e in events)
lookup = {s["accession"]:s for s in result}
assert all(not s["observations"] for s in result if s["role"].startswith("AUX"))
assert not lookup["Q8WN72"]["observations"]
assert lookup["Q01118"]["observations"][0]["scope"] == "NEGATIVE"
assert len(lookup["P22770"]["observations"]) == 2
assert len([e for e in lookup["P11716"]["observations"] if e["logic"]=="coapplied"]) == 1

def reject(index, replacement):
    sample = args.copy()
    sample[index] = replacement
    try:
        observed = inventory(*sample)
    except ValueError:
        return
    assert observed != result

reject(0,args[0][1:])
reject(1,args[1]+[args[1][0]])
reject(2,[{**args[2][0],"sequence_sha256":"other"},*args[2][1:]])
reject(3,args[3][:-1])
reject(3,args[3]+[args[3][0]])
for accession in ("Q9NS61","Q8WN72"):
    reject(3,args[3]+[{**args[3][0],"decision_id":lookup[accession]["decision_id"],"accession":accession}])
for field,value in [("pmid","0"),("logic","single"),("stimuli","calcium"),("readout","")]:
    reject(3,[{**r,field:value} if r["logic"]=="coapplied" else r for r in args[3]])
print("83 decisions, 18 observations, order preserved, 11 corruptions detected")
```
