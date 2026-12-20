# RF-208 · Механизм активации, проход 2

Проверка #14837 от 20.12.2026. В `activation.csv` 83 решения с исходным
`decision_id` из #14836. Сохранены 18 предложений смены родителя, 64
предложения подкласса и отдельный разбор CHEMBL4129 (Grina). Для него
сведения о регуляции апоптоза не устанавливают ни пору, ни стимул.

**Результат.** У 11 ID приняты 16 наблюдений в пределах конкретного
опыта. Нет ни одного безусловного переноса механизма в профиль.
По всем 83 указан индивидуальный предел вывода (`limit`) и явный
`HOLD` на такой перенос. Незавершённых строк нет. Решения по роли,
регрессия и независимая приёмка выходят за пределы этого прохода.
Исходные пути, поля IUPHAR и классы не изменялись.

## Как читать результаты

| Основание | ID | Граница вывода |
| --- | ---: | --- |
| OBSERVED | 11 | В `observations.csv` указаны система, стимул, сочетание условий и измеряемая величина. Для переноса нужна точная привязка формы и состава. |
| PARTNER | 18 | Изменение кинетики или доставки партнёра не доказывает открытие самостоятельного канала. |
| ASSEMBLY | 15 | Требуется установить состав комплекса или непосредственно измеренную цепь. |
| MODULATION | 10 | Регуляция, фенотип, проводимость или селективность не устанавливают стимул. |
| NO_ASSAY | 10 | В проверенном срезе нет подходящего опыта на данной форме. |
| OTHER_FORM | 9 | Перенос с другого вида, паралога или неоднозначной формы отклонён. |
| FRAGMENT | 9 | Нет прямого опыта на самом фрагменте. |
| NEGATIVE_TEST | 1 | Отрицательный результат ограничен испытанными условиями. |

Идентичность включает цель, компонент, accession, таксон, версию записи
и последовательности, длину, признак фрагмента и SHA-256 последовательности.
Для каждой строки проверяется запись UniProtKB 2026_04 из семи партий
#14836. `function_pmids` перечисляет исходные ссылки из FUNCTION.
`pmids` содержит работы, использованные для вывода или контрпримера.
Пустая ячейка ограничивает вывод данными конкретной записи UniProtKB
и её признаками в `families.csv`. Она не означает, что во всей литературе
отсутствуют эксперименты. В `sources.csv` приведены 51 PMID, ссылки на
PubMed, DOI, год и отпечаток аннотации Europe PMC. В полном поисковом
наборе проверены метаданные 183 записей, аннотации доступны у 182.
Сверка проведена на уровне доступных описаний опытов. Подтверждение
точной последовательности каждой конструкции по полным текстам не заявляется.

## Предметные контроли

- В [руководстве IUPHAR/BPS](https://doi.org/10.1111/bph.16178) семейство
  задаёт контекст. Из VGIC или LGIC в этом проходе не выводится стимул.
  У [NaX человека](https://pubmed.ncbi.nlm.nih.gov/35301303/) не показана
  обычная активация напряжением. Открытие модифицированной конструкции
  не переносится на нативный SCN7A.
- Для K2P [растяжение кардиомиоцитов крысы](https://pubmed.ncbi.nlm.nih.gov/16248991/)
  сохранено у Q920B6 в области нативного опыта. Перенос на бычий KCNK2
  и мышиный KCNK10 отклонён. У Kir различены
  [регуляция ROMK внутриклеточным pH](https://pubmed.ncbi.nlm.nih.gov/10998042/)
  и [торможение Kir6.2 нуклеотидами](https://pubmed.ncbi.nlm.nih.gov/31909710/).
  Выпрямление тока само по себе не задаёт механизм открытия.
- Для CNG различены [активация гомомера cGMP](https://pubmed.ncbi.nlm.nih.gov/9675183/)
  и [нативная стехиометрия 3 к 1](https://pubmed.ncbi.nlm.nih.gov/21878911/).
  Для [BK нематоды](https://pubmed.ncbi.nlm.nih.gov/21148004/) сохранена
  неопределённость сочетания стимулов. Чувствительность комплекса
  не перенесена на β-субъединицы.
- В [опытах с TRPV1 морской свинки](https://pubmed.ncbi.nlm.nih.gov/12243775/)
  разделены капсаицин, тепло и закисление. Результат измерения кальция
  ограничен системой CHO. Три отдельных воздействия не превращаются
  в требование их одновременного действия. У TRPM6/7 не подменяем
  открытие канала киназной активностью. У [CLH-3](https://pubmed.ncbi.nlm.nih.gov/11231150/)
  сохранено наблюдение хлоридного тока в ооците. Не утверждается
  универсальный механизм обмена или совместная необходимость стимулов.
- Для ITPR3 крупного рогатого скота
  [связывание IP3](https://pubmed.ncbi.nlm.nih.gov/10911403/) не устанавливает
  открытие именно этой формы. У [PKD1](https://pubmed.ncbi.nlm.nih.gov/27214281/)
  ответ на WNT зависел от TRPP2. У [TMEM63A](https://pubmed.ncbi.nlm.nih.gov/38189136/)
  давление и ток проверены в системе с выключенным Piezo1.

### Проверка границ RyR

**CHEMBL3288** — 5787, P11716, 9986, 5037 остатков. Для
[RyR1 кролика](https://pubmed.ncbi.nlm.nih.gov/27662087/) совместная
экспозиция кальция, ATP и кофеина дала открытые и закрытые состояния.
По отдельности ATP и кальций вызывали перестройку без расширения поры.
В таблице это одно совместное наблюдение и два контроля. Обязательность
именно такой комбинации из опыта не следует.

**CHEMBL4020** — 2339, Q8WN72, 9615, 172 остатка,
[частичная запись AF440217](https://www.ncbi.nlm.nih.gov/nuccore/AF440217).
В дополнительной [последовательности RyR2 собаки](https://www.uniprot.org/uniprotkb/A0A8I3MT21/entry)
длиной 4967 остатков найдено единственное точное совпадение, позиции
**3100–3271** включительно, нумерация с единицы. Это выравнивание
последовательностей. [Опыт с сердечным каналом собаки](https://pubmed.ncbi.nlm.nih.gov/8847630/)
проводился на каналах саркоплазматического ретикулума в липидной
мембране. Нет основания считать объектом опыта изолированный фрагмент
или утверждать совпадение нативного образца с современной записью.
Проводимость и механизм фрагмента неизвестны. Контроль не расширяет 83 ID.

## Воспроизведение

Выполнить блок из корня репозитория с включёнными `assert`.
Для чтения исходников задать `RF208_SOURCES` равным корню локального
архива проекта и `RF208_DOG` равным пути к TSV UniProtKB. В
`manifest.json` указаны запрос, поля и хеш ответа
`https://rest.uniprot.org/uniprotkb/search` с format=tsv и size=50.
Для сверки ссылок брать поле `abstractText` из Europe PMC REST search
с `SRC:MED AND EXT_ID:<pmid>`, `resultType=core`, `format=json`.
Хеши текстов и последовательностей рассчитаны в UTF-8 без добавления LF,
репозиторных файлов с нормализацией CRLF в LF. Изменение внешней
записи требует сверки с датированным снимком.

```python
import csv, hashlib, io, json, os
from collections import Counter
from pathlib import Path

out = Path("reports/evidence/14837")
family = out.parent / "14836"
meta = json.loads((out / "manifest.json").read_bytes())
base = json.loads((family / "manifest.json").read_bytes())

def sha(b):
    return hashlib.sha256(b).hexdigest()

def read(p):
    return list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8-sig"))))

for folder, key in [(Path("."), "source_files_sha256_lf"), (out, "files_sha256_lf")]:
    for name, expected in meta[key].items():
        assert sha((folder / name).read_bytes().replace(b"\r\n", b"\n")) == expected
assert meta["delta"] == base["inputs"]["gold"]
assert meta["uniprot"] == base["inputs"]["uniprot"]
source = read(family / "families.csv")
identity = {r["decision_id"]: r for r in source}
assert len(identity) == len(source) == 83
assert Counter(r["route"] for r in source) == {"parent":18, "subclass":64, "review_required":1}
assert sha("".join(k + "\n" for k in sorted(r["target_id"] for r in source)).encode()) == meta["cohort"]
fields = "target_id component_id accession taxonomy_id gene flag length entry_version sequence_version".split()
studies = read(out / "sources.csv")
cited = {r["pmid"] for r in studies}
assert len(cited) == len(studies) == meta["papers"]["cited"] == 51
assert all(r["doi"] and r["url"] == "https://pubmed.ncbi.nlm.nih.gov/" + r["pmid"] + "/" for r in studies)
assert meta["independent_review"] == "NOT_RUN" and not meta["profile_writes"]
assert meta["unexamined"] == []

def verify(rows, obs):
    lookup = {r["decision_id"]: r for r in rows}
    assert lookup.keys() == identity.keys() and len(rows) == len(lookup)
    assert Counter(r["assessment"] for r in rows) == meta["counts"]
    for key, row in lookup.items():
        origin = identity[key]
        assert all(row[k] == origin[k] for k in fields)
        assert row["limit"] and row["mechanism_decision"] == "HOLD" and row["profile_write"] == "0"
        assert (row["assessment"] == "FRAGMENT") == (origin["flag"] == "Fragment")
        assert (row["assessment"] == "PARTNER") == (origin["route"] == "parent")
    assert {j for r in rows for j in r["pmids"].split("|") if j} == cited
    assert {r["decision_id"] for r in obs} == {k for k,v in lookup.items() if v["assessment"] == "OBSERVED"}
    assert len(obs) == meta["observations"] == 16
    for item in obs:
        row = lookup[item["decision_id"]]
        assert item["accession"] == row["accession"] and item["pmid"] in row["pmids"].split("|")
        assert item["system"] and item["readout"] and item["stimuli"]
        if item["logic"] in {"single","separate","priming_only"}:
            assert "," not in item["stimuli"]
    joint = [r for r in obs if r["logic"] == "coapplied"]
    assert len(joint) == 1 and joint[0]["accession"] == "P11716"
    assert set(joint[0]["stimuli"].split(",")) == {"calcium","ATP","caffeine"}
    assert {r["stimuli"] for r in obs if r["accession"] == "Q6R5A3"} == {"heat","capsaicin","low_pH"}
    return sorted(tuple(sorted(r.items())) for r in rows + obs)

rows, obs = read(out / "activation.csv"), read(out / "observations.csv")
assert verify(rows, obs) == verify(rows[::-1], obs[::-1])
def reject(changed, observations):
    try:
        verify(changed, observations)
    except AssertionError:
        return
    raise ValueError("accepted corrupted input")

reject(rows[1:] + [rows[1]], obs)
for field, value in [("accession","P11716"), ("taxonomy_id","9986"), ("component_id","5787"),
                     ("flag",""), ("mechanism_decision","voltage"), ("profile_write","1")]:
    reject([{**r,field:value} if r["accession"] == "Q8WN72" else r for r in rows], obs)
for bad in ["Q8WN72", "Q86W47", "Q01118"]:
    key = next(r["decision_id"] for r in rows if r["accession"] == bad)
    reject(rows, [{**obs[0],"accession":bad,"decision_id":key}, *obs[1:]])
reject(rows, [{**r,"stimuli":"capsaicin,heat"} if r["accession"] == "Q6R5A3" else r for r in obs])
reject(rows, [{**r,"logic":"single"} if r["logic"] == "coapplied" else r for r in obs])
print("83 keys, 16 observations, 51 references, 12 mutations rejected")

if os.environ.get("RF208_SOURCES"):
    records = {}
    kb = meta["uniprot"]
    for filename, digest in kb["sha256"].items():
        b = (Path(os.environ["RF208_SOURCES"]) / kb["path"] / filename).read_bytes()
        assert sha(b) == digest
        records.update((v["primaryAccession"], v) for v in json.loads(b)["results"])
    for row in rows:
        v = records[row["accession"]]
        assert str(v["organism"]["taxonId"]) == row["taxonomy_id"]
        assert str(v["entryAudit"]["entryVersion"]) == row["entry_version"]
        assert str(v["entryAudit"]["sequenceVersion"]) == row["sequence_version"]
        assert sha(v["sequence"]["value"].encode()) == row["sequence_sha256"]
        pmids = {e["id"] for c in v.get("comments", []) if c["commentType"] == "FUNCTION"
                 for text in c.get("texts", []) for e in text.get("evidences", []) if e.get("source") == "PubMed"}
        assert "|".join(sorted(pmids)) == row["function_pmids"]
    ref = meta["control"]
    tsv = Path(os.environ["RF208_DOG"])
    assert sha(tsv.read_bytes()) == ref["tsv_sha256"]
    matches = [v for v in csv.DictReader(io.StringIO(tsv.read_text()), delimiter="\t")
               if v["Entry"] == ref["accession"] and v["Organism (ID)"] == "9615"]
    dog, = matches
    assert dog["Entry version"] == ref["entry_version"]
    seq = dog["Sequence"]
    frag = records[ref["fragment"]]["sequence"]["value"]
    assert len(seq) == 4967 and sha(seq.encode()) == ref["sequence_sha256"]
    assert len(frag) == 172 and seq.count(frag) == 1
    assert seq[ref["start_inclusive"]-1:ref["end_inclusive"]] == frag
    print("UniProtKB source and fragment checks passed")
```
