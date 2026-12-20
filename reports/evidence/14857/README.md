# TC-RF-216 · Связи наблюдений с узлами активации

В #14857 результатом служит `mapping.json` (SHA-256 с LF
`f566db17d4ef18884a711b5e441b75c6438e48dc7016c2db57899c27bf3a5da9`). В документе закреплены база, версии, хеши
входов и все 83 ключа инвентаря #14856. Проверка берёт сведения о роли
из #14838, сверяет вид, последовательность и оба ID, затем читает
утверждения по идентификатору решения и SHA-256 наблюдения. Хеш вычислен
по JSON в UTF-8 с сортировкой ключей без пробелов между элементами.

Для графа `TC-RF-216-local-gating-v1` однажды выделены десять локальных
идентификаторов по #14849. Корень объединяет ответы каналов в изученных
системах, под ним находятся ответ на разрежение в патч-пипетке и группа
химических стимулов. В группе никотиновых агонистов конкретные стимулы
вложены в общий узел. Метка узла описывает наблюдаемый ответ.
Связывание с белком, расположение сайта, селективность и достаточность
одной цепи из ответа не выводятся. Для чтения требуется пара версии
графа и ключа. При переименовании ключ сохраняется. Номера семейства
IUPHAR не используются для кодирования стимула.

## Границы сопоставления

- Восемь связей у семи объектов. У P22770 отдельные ссылки на два
  наблюдения в одном исследовании, без объединения стимулов. Для P54131
  оставлен только групповой узел. Свойства полной формы не передаются
  делеционному варианту. Для Q00194 указан гомомер в ооцитах.
- У шести объектов есть только контекст, у 70 нет применимого измерения.
  У всех 76 список связей пуст, причина приведена в `limit`. Нулевой
  результат означает нехватку оснований. Все ключи рассмотрены.
- Для каждого положительного результата область ограничена экспериментом.
  У всех 83 остаётся неподтверждённым соответствие изоформе мишени.
  По ADR-068 ось выключена. Утверждений в профиль, новых физических полей,
  изменений подклассов и независимых заключений нет. Узлы не добавляются
  в официальный граф 2026.3.1. Изменение версии требует новой сверки.

## Воспроизведение из корня репозитория

Использовать обычный Python с зависимостями проекта и включёнными проверками
`assert`. Сверяются граф семейства из шести частей, перечень ключей,
ограничения всех решений и два порядка входа. Пятнадцать изменений на копиях
охватывают подмену ключа, связи, оси, стимула, статьи, роли и формы.

```python
import csv, hashlib, json
from pathlib import Path
from jsonschema import Draft202012Validator

root = Path("reports/evidence")
out = root/"14857"
def digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
def load(name):
    return json.loads((root/name).read_bytes())
def fingerprint(record):
    raw = json.dumps(record, sort_keys=True, separators=(",",":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()

inventory = load("14856/inventory.json")
roles = {r["decision_id"]:r for r in csv.DictReader(
    (root/"14838/roles.csv").read_text(encoding="utf-8").splitlines())}
schema = Draft202012Validator(load("14849/node-id.schema.json"))
paths = ("14856/inventory.json","14849/node-id.schema.json","14850/manifest.json",
         "14851/passport.json","14838/roles.csv","14836/families.csv")
hashes = {p:digest(root/p) for p in paths}
for path, expected in inventory["source_sha256_lf"].items():
    assert expected == digest(root/path)
graph = "TC-RF-216-local-gating-v1"

manifest, proof = load("14850/manifest.json"), load("14851/passport.json")
assert hashes["14850/manifest.json"] == proof["assignment_manifest_sha256"]
assert manifest["canonical_csv_sha256"] == proof["canonical_csv_sha256"]
reserved = set()
for batch in manifest["packets"]:
    p = root/"14850"/batch["file"]
    assert digest(p) == batch["sha256"]
    reserved.update(r["stable_id"] for r in csv.DictReader(p.read_text(encoding="utf-8").splitlines()) if r["stable_id"])
assert len(reserved)==881
def index(values, key):
    rows = {x[key]:x for x in values}
    if len(rows)!=len(values):
        raise ValueError("duplicate "+key)
    return rows

def build(vocab, subjects):
    by_id = index(vocab, "stable_id")
    terms = index(vocab, "code")
    if reserved.intersection(by_id) or len(terms)!=10:
        raise ValueError("node set")
    for key, node in by_id.items():
        if not schema.is_valid(key) or not key.startswith("bioetl.local:") or node["axis"]!="gating":
            raise ValueError("foreign node")
        visited = set()
        while key is not None:
            if key in visited or key not in by_id:
                raise ValueError("broken lineage")
            visited.add(key)
            key = by_id[key]["parent"]
        if terms["response"]["stable_id"] not in visited:
            raise ValueError("wrong root")

    subjects = index(subjects, "decision_id")
    if set(subjects)!=set(roles):
        raise ValueError("subject set")
    rows = []
    for key, s in sorted(subjects.items()):
        role = roles[key]
        if (s["taxon"]!=role["taxonomy_id"] or any(s[f]!=role[f] for f in
                ("target_id","component_id","accession","role","sequence_sha256"))):
            raise ValueError("component mismatch")
        links = []
        for event in s["observations"]:
            if event["scope"]!="RESPONSE":
                continue
            if (event["key"]!=key or event["pmid"] not in role["studies"].split("|")
                    or role["finding"]!="EXPERIMENT_ONLY" or len(event["stimuli"])!=1
                    or event["logic"] not in {"single","separate","class_response"}):
                raise ValueError("scope")
            node = terms.get(event["stimuli"][0])
            if not node or node["kind"]!="response":
                raise ValueError("no mapping")
            links.append(dict(stable_id=node["stable_id"], evidence_sha256=fingerprint(event),
                              pmid=event["pmid"], system=event["system"], assembly=event["assembly"],
                              limitation=event["limitation"], logic=event["logic"], readout=event["readout"]))
        if bool(links)!=(s["finding"]=="RESPONSE_IN_SYSTEM"):
            raise ValueError("scope changed")
        index(links,"evidence_sha256")
        links.sort(key=lambda x:x["evidence_sha256"])
        row = {k:s[k] for k in ("decision_id","target_id","component_id","accession","taxon",
                                 "role","sequence_sha256","isoform_match","limit")}
        rows.append(dict(**row, result="EXPERIMENT_ONLY" if links else s["finding"], links=links))
    return rows

from copy import deepcopy
doc = load("14857/mapping.json")
assert doc["source_sha256_lf"]==hashes
assert doc["graph_version"]==graph and doc["family_graph"]==manifest["release"]=="2026.3.1"
assert doc["axis_enabled"] is False and doc["profile_writes"]==0 and doc["unexamined"]==[]
assert doc["independent_review"]=="NOT_RUN"
vocab, cases = doc["nodes"], inventory["subjects"]
rows = build(vocab,cases)
assert rows==doc["decisions"]==build(vocab[::-1], [
    {**s,"observations":s["observations"][::-1]} for s in cases[::-1]])
ok = {r["accession"]:r for r in rows if r["links"]}
assert len(rows)==83 and len(ok)==7
assert sum(len(r["links"]) for r in rows)==8
assert len({v["stable_id"] for r in rows for v in r["links"]})==8
assert all(s["isoform_match"]=="UNVERIFIED" and s["limit"] for s in rows)
assert {r["result"] for r in rows}=={"EXPERIMENT_ONLY","CONTEXT_ONLY","NO_APPLICABLE_MEASUREMENT"}
assert sum(r["result"]=="CONTEXT_ONLY" for r in rows)==6
assert len(ok["P22770"]["links"])==2 and len(ok["P54131"]["links"])==1
assert all(not r["links"] for r in rows if r["role"].startswith("AUX"))
assert not {"Q01118","Q9NQ90","P11716","Q6R5A3","Q920B6","Q9BMK9"}.intersection(ok)
assert not any({"gating_mechanism","effective_subclasses"}.intersection(r) for r in rows)

def check_failure(nodes, subjects):
    try:
        changed = build(nodes, subjects)
    except ValueError:
        return
    assert changed!=rows

check_failure(vocab+[vocab[0]],cases)
check_failure(vocab[:-1],cases)
for k,v in [("stable_id","gtopdb.family:592"),("parent","missing"),
            ("parent",vocab[1]["stable_id"]),("axis","family")]:
    check_failure([vocab[0],{**vocab[1],k:v},*vocab[2:]],cases)
check_failure(vocab,cases[1:])
check_failure(vocab,cases+[cases[0]])
for k,v in [("taxon","9606"),("component_id","0"),("role","AUXILIARY")]:
    check_failure(vocab,[{**s,k:v} if s["accession"]=="P22770" else s for s in cases])
for k,v in [("pmid","0"),("logic","coapplied"),("stimuli",["VGIC"]),("assembly","native")]:
    copy = deepcopy(cases)
    next(s for s in copy if s["accession"]=="Q00194")["observations"][0][k] = v
    check_failure(vocab,copy)
print("83 subjects, 8 links on 7 subjects, 76 withheld, 15 mutations detected")
```
