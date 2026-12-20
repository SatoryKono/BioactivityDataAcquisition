# TC-RF-217 · Паспорт регрессии исследовательского профиля

Для #14861 воспроизведены все шесть решений #14859 и #14860.
Контрольная база `d07b13456c72f9d279c7c43d833ef56e3ecb0b71`. Файл `regression.json` содержит версии
и SHA-256, результаты по каждому ID, ограничения, порядок запусков
и хеши карт отклонённых подмен. Выход ограничен историческим чтением
RF-101. Нерассмотренных ID в этом срезе нет.

## Повтор

1. Использовать зафиксированные в #14830 Silver v24 и Gold v13 ChEMBL 37.
   Собрать V37 по `configs/reference/iuphar/v37-offline-005/README.md`.
   В тот же каталог скопировать шаблоны профилей
   `configs/reference/iuphar/v37-offline-l2{a,b,c}/profile-offline.template.json`
   под именами `l2a.json`, `l2b.json`, `l2c.json`. Исходные файлы
   и `profile-offline.json` сохранить. Нужны версии из
   `reports/evidence/target-gold-v13/rf004c-regression.json`.
2. Передать пути к таблицам через `RF217_SILVER` и `RF217_GOLD`,
   путь к каталогу сборки через `RF217_PROFILES`. Выполнить блок ниже
   из корня с зависимостями проекта, `PYTHONPATH=src` и включёнными
   проверками `assert`. Входные таблицы читаются без записи.
3. Сверить также контракт адресации, отрицательные контроли и чтение
   профиля командой
   `python -m pytest -q tests/contract/test_taxonomy_profile_binding.py tests/unit/iuphar_target_class/test_taxonomy_profile.py`.
   Для физического чтения в тесте указать ту же Gold через
   `BIOETL_RF217_GOLD`.

## Результаты

- Отбор по шести ключам из 10 714 Silver и 9 142 Gold. На базе 005
  совпали все 16 общих полей с контрольными проекциями Gold. Для точной
  адресации ссылок на доказательства используется `chembl.target:<ID>`.
  Профиль воспроизводит отказ при подмене любого из 23 полей каждой
  строки, пропущенных подмен нет из 138.
- L2A воспроизводит одну историческую метку фермента, L2B пять меток
  семейства, L2C все шесть. Проверены также второй запуск L2C и возврат
  на 005. В каждом запуске одиночная классификация и пакет в двух порядках
  дали одинаковые 32 поля по ключу, официальные поля сохранены.
  Все 36 исходных результатов прошли `verify_candidate_decision`.
  Поочерёдное добавление неподтверждённой роли, дополнительной метки
  и подмена причины в копии дали 108 отказов. Классификация однажды
  рассчитанной записи не меняется после этих проверок.
- Проверка загрузчика с обязательным допуском отвергает и исторический
  кандидат L2C, и попытку использовать документ привязки как выпуск.
  Для четырёх решений сохраняется RF102_PARENT_HOLD, для двух
  NO_L2D_REAUTHORIZATION. Роль не подтверждена. Ось активации отключена.
  Изменений рабочих данных нет.

Паспорт относится к исследовательской версии. Он не даёт приёмки
адаптеру L2D и маршруту записи Composite. Для завершения #14664
требуются результаты #14661, #14662, #14617 и #14624.
Сравнение V37 проверяет техническую воспроизводимость. Оно не заменяет
независимую научную оценку.

## Исполняемая сверка

```python
import hashlib, json, os
from pathlib import Path
from dataclasses import replace
from deltalake import DeltaTable
import pyarrow.dataset as ds
from iuphar_target_class.taxonomy_profile import load_historical_profile, replay_gold
from bioetl.domain.entities.target_classification_boundary import TargetClassificationInput
from bioetl.infrastructure.adapters.iuphar import IupharTargetClassificationAdapter,load_profile
root=Path("reports/evidence")
data=root/'14860'
def read(p):
 return json.loads(p.read_bytes())
def sha(p):
 return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(v):
 return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
contract=read(root/'target-gold-v13/rf004c-regression.json')
profiles=Path(os.environ['RF217_PROFILES'])
silver=Path(os.environ['RF217_SILVER'])
gold=Path(os.environ['RF217_GOLD'])
profile=load_historical_profile(Path.cwd())
controls=read(data/'controls.json')
receipt=read(data/'receipt.json')
ids=[r["target_id"] for r in controls]
args=dict(run_id='rf217-regression',run_started_at='2026-12-20T21:03:00+00:00')
assert sha(profiles/'snapshot.json')==contract['snapshot_sha256']
assert receipt==replay_gold(Path.cwd(),gold)
pin=read(root/'14830/manifest.json')['inputs']['silver']
S=DeltaTable(str(silver),version=24)
assert S.metadata().id==pin["delta_id"] and S.version()==pin["version"]
assert [sha(Path(f)) for f in S.file_uris()]==[pin["file_sha256"]]
rows=S.to_pyarrow_dataset().to_table(columns=contract['input_fields'],filter=ds.field('target_id').isin(ids)).to_pylist()
inputs={r['target_id']:TargetClassificationInput("chembl.target:"+r['target_id'],r) for r in rows}
assert sorted(inputs)==ids and len(inputs)==len(rows)==6

def reject(call,*params,**kwargs):
    try:
        call(*params,**kwargs)
    except ValueError as error:
        return str(error)
    raise AssertionError("unexpected acceptance")

def batch(adapter, sequence):
    result=adapter.classify_batch(tuple(inputs[t] for t in sequence), **args)
    by_id={v.input_row_id:v for v in result.results}
    assert len(by_id)==len(result.results)==len(ids)
    return {t:by_id[inputs[t].input_row_id] for t in ids}

cases={}
for row in controls:
    tid=row["target_id"]
    axis,=[key[0] for key in profile.entries if key[1]==tid]
    entry=profile.resolve(row,axis)
    assert entry["l2d"]=="DENIED" and entry["component_role"]["value"]=="unknown"
    assert entry["previous_labels"]==json.loads(row["effective_subclasses"])
    cases[tid]=dict(axis=axis,decision_id=entry["decision_id"],l2d=entry["l2d"],
                    reason=entry["reason"],label=entry["local_label"],projections={})

assert profile.replay(controls)==profile.replay(controls[::-1])
def check_mutations():
    rejected=[]
    for r in controls:
        for col,value in r.items():
            bad=False if col=="_is_current" else -1 if col=="taxonomy_id" else "[]"
            if bad==value or col=="target_components":
                bad="{}" if col=="target_components" else '["changed"]'
            reject(profile.replay,[{**v,col:bad} if v is r else v for v in controls])
            rejected.append((r["target_id"],col))
    return rejected

mutations=check_mutations()
assert len(set(mutations))==6*23
sources={}
rejected=[]
def rebuild(name):
    version=contract["profiles"][name]
    tag=version["profile"]
    source=profiles/("profile-offline.json" if tag=="base" else tag+".json")
    fingerprint=version["sha256"]
    assert sha(source)==fingerprint
    loaded=load_profile(source,fingerprint,require_acceptance=False)
    return IupharTargetClassificationAdapter(loaded,table_contract="3.7.0")

def replay(name):
    version=contract["profiles"][name]
    tag=version["profile"]
    adapter=rebuild(name)
    sources[tag]=adapter.profile_sha256
    assert adapter.profile_sha256==version["sha256"]
    original=batch(adapter,ids)
    reverse=batch(adapter,ids[::-1])
    for row in controls:
        k=row["target_id"]
        obj=original[k]
        projection=dict(obj.projection)
        item=inputs[k]
        direct=adapter.classify_record(item.business_data,input_row_id=item.input_row_id,**args)
        assert len(projection)==32 and projection==direct.projection==reverse[k].projection
        adapter.verify_candidate_decision(item,obj,**args)
        if tag=="base":
            shared=set(row)&set(projection)
            assert len(shared)==16 and all(row[f]==projection[f] for f in shared)
        case=cases[k]
        changed=(tag=="l2c" or tag=="l2a" and case["axis"]=="catalysis"
                 or tag=="l2b" and case["axis"]=="family")
        labels=json.loads(projection["effective_subclasses"])
        assert labels==([case["label"]] if changed else json.loads(row["effective_subclasses"]))
        assert row["effective_class"]==projection["effective_class"]
        assert all(projection[f]==row[f] for f in row if f.startswith("iuphar_"))
        evidence=json.loads(projection["target_subclass_evidence"])
        assert "reason" in evidence and evidence["reason"]!="changed"
        evidence["reason"]="changed"
        modified=json.dumps(evidence,sort_keys=True,separators=(",",":"),ensure_ascii=False)
        for field,value in (("component_role_ref","unverified"),
                            ("effective_subclasses",json.dumps(labels+["second"])),
                            ("target_subclass_evidence",modified)):
            bad=replace(obj,projection={**projection,field:value})
            reject(adapter.verify_candidate_decision,item,bad,**args)
            rejected.append((tag,k,field))
        assert obj.projection==projection
        case["projections"][tag]=digest(projection)
    return {k:digest(dict(v.projection)) for k,v in original.items()}

base=replay("previous")
replay("enzyme")
replay("family")
joint=replay("joint1")
assert replay("joint1")==joint and replay("previous")==base
assert len(rejected)==108
denial=reject(load_profile,profiles/"l2c.json",sources["l2c"],require_acceptance=True)
assert "unadmitted" in denial
binding=root/"14859/profile-binding.json"
assert "schema" in reject(load_profile,binding,sha(binding),require_acceptance=True)
paths=("14859/profile-binding.json","14860/controls.json","14860/receipt.json",
       "14830/manifest.json","target-gold-v13/rf004c-regression.json")
result=dict(issue=14861,version="TC-RF-217-regression-v1",profiles=sources,
            snapshot_sha256=contract["snapshot_sha256"],research_sha256=profile.research_sha256,
            source_sha256={f:sha(root/f) for f in paths},
            gold_sha256=receipt["gold_sha256"],silver_sha256=pin["file_sha256"],
            cases=cases,mutations_sha256=digest(mutations),rejected_fields=len(mutations),
            rejected_candidate_mutations=len(rejected),run_sequence=["base","l2a","l2b","l2c","l2c","base"],
            mutated_projections_sha256=digest(rejected),release_authorized=False,qualification="NOT_RUN",writes=0,unexamined=[])

assert result==read(root/"14861/regression.json")
print("6 historical decisions, 138 field mutations and 108 decision mutations rejected")
```
