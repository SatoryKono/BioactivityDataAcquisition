# RF-208 · Роль компонента канала, проход 3

Сверка #14838 на 20.12.2026 UTC охватывает все 83 ключа #14836
и #14837. В `roles.csv` сохранены 34 вывода в области исследованного
объекта (`EXPERIMENT_ONLY`). У 49 ID назначение отложено с указанием
причины (`WITHHOLD`). Остатка без решения нет. Во всех строках
`transfer=HOLD`. Независимую приёмку эти заключения не заменяют.
Состав семейства, механизм активации, класс и профиль не изменялись.

## Предмет и предел вывода

По `decision_id` восстановить исходную форму, имя и путь из
`reports/evidence/14836/families.csv`, по тому же ключу сверить механизм
и последовательность в `reports/evidence/14837/activation.csv`.
Совпадение названия недостаточно. Требуются совпадение компонента,
accession, таксона, версии и SHA-256 последовательности.

В 60 записях UniProtKB 2026_04 найдены 62 раздела SUBUNIT, включая
по два у P21796 и O14791. В 23 записях раздел отсутствует. Сохранили
число разделов, все коды ECO и 113 разных ссылок на публикации в
`subunit_pmids`. Взаимодействие с посторонним белком само по себе
не определяет состав канала. Поле `studies` отсылает к 66 отобранным
работам из `sources.csv`. Указаны PMID, DOI и SHA-256 аннотации
Europe PMC MED (`resultType=core`, поле `abstractText`, UTF-8).
Пределы вывода отражают проверку доступных описаний опытов. При отсутствии
ссылки на применимый опыт решение ограничено сведениями конкретной записи
и причиной в `reason`. Отсутствие измерения не доказывает отсутствие функции.

| Результат | Число | Основание |
| --- | ---: | --- |
| AUXILIARY | 9 | Регуляция партнёра или участие в сборке в исследованной системе |
| AUX_CANDIDATE | 9 | Не разрешены различия вида, варианта или конструкции |
| MONOMER | 1 | Структура и функциональная проверка TMEM63A |
| HOMOMER | 3 | Функциональная сборка одной разновидности цепей |
| HETERO_COMPONENT | 5 | Участие в определённом гетеромере |
| MULTIPLE_ASSEMBLIES | 2 | Для разных систем сохранены раздельные составы |
| PORE_EVIDENCE | 4 | Структура поры или функциональная проверка её участка |
| CURRENT_ASSOCIATED | 10 | Показана связь с током, состав или самостоятельная проводимость остаются неопределёнными |
| FRAGMENT_UNKNOWN | 9 | Прямого опыта на фрагменте нет |
| UNRESOLVED | 31 | Источник не разрешает конкретное утверждение о данной форме |

## Парные проверки

- [KChIP2 и Kv4.2](https://pubmed.ncbi.nlm.nih.gov/14980201/) образуют
  сборку 4 к 4. Проводящий участок Kv4.2 нельзя приписывать KChIP2.
  Для [KCNE1](https://pubmed.ncbi.nlm.nih.gov/33095155/),
  [KCNMB4](https://pubmed.ncbi.nlm.nih.gov/10804197/),
  [α2δ2](https://pubmed.ncbi.nlm.nih.gov/15111129/),
  [CaV β3](https://pubmed.ncbi.nlm.nih.gov/8119293/) и
  [натриевой β1](https://pubmed.ncbi.nlm.nih.gov/1375395/)
  проверяли эффект на канал с партнёром. Все 18 предложений смены
  родителя разобраны без смены класса.
- [Человеческая TMEM63A](https://pubmed.ncbi.nlm.nih.gov/38217391/)
  и [измерение механочувствительности](https://pubmed.ncbi.nlm.nih.gov/37543036/)
  поддерживают мономерную сборку. У [PKD1 с PKD2](https://pubmed.ncbi.nlm.nih.gov/30093605/)
  структура укороченного комплекса 1 к 3 не доказывает автономную
  проводимость PKD1.
- У [CNGA1](https://pubmed.ncbi.nlm.nih.gov/9675183/) сохраняется
  рекомбинантный гомомер вместе с [нативной сборкой](https://pubmed.ncbi.nlm.nih.gov/34969975/)
  CNGA1/CNGB1. Для TRPM6 зафиксированы различия результатов
  [совместной экспрессии с TRPM7](https://pubmed.ncbi.nlm.nih.gov/14976260/)
  и [проверки гомомера](https://pubmed.ncbi.nlm.nih.gov/16636202/).
- Для P54131 дополнительная [работа о бычьей α7](https://pubmed.ncbi.nlm.nih.gov/7620615/)
  поддерживает функциональный гомомер для полноразмерной конструкции.
  Вариант с делецией не дал такого результата. Это отдельное основание
  по составу, без переноса опыта с куриной α7 из #14837.
- У [RyR1 кролика](https://pubmed.ncbi.nlm.nih.gov/27662087/) и
  [RyR2 мыши](https://pubmed.ncbi.nlm.nih.gov/10473538/) проверены разные
  основания для вывода о поре. Ни один опыт не относится к 172 остаткам
  собачьего Q8WN72. Сверка границ 3100–3271 в #14837 не даёт фрагменту
  проводимости полного канала.

## Повторная проверка

Выполнить из корня с активными `assert`. Для дополнительного чтения
семи файлов UniProtKB задать `RF208_SOURCES` равным корню локального
архива проекта. Манифест закрепляет версии и хеши исходных файлов.
У файлов Git для SHA-256 используется LF.

```python
import csv, hashlib, io, json, os
from collections import Counter
from pathlib import Path

out = Path("reports/evidence/14838")
meta = json.loads((out / "manifest.json").read_bytes())
family = out.parent / "14836"
activation = out.parent / "14837"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def read(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))

for root, field in [(Path("."),"sources_sha256_lf"),(out,"files_sha256_lf")]:
    for name, expected in meta[field].items():
        assert sha((root / name).read_bytes().replace(b"\r\n",b"\n")) == expected
families = {r["decision_id"]:r for r in read(family / "families.csv")}
mechanisms = {r["decision_id"]:r for r in read(activation / "activation.csv")}
assert len(families) == 83 and families.keys() == mechanisms.keys()
assert meta["cohort"] == json.loads((family/"manifest.json").read_bytes())["cohort_ids_sha256"]
assert meta["independent_review"] == "NOT_RUN" and meta["profile_writes"] == 0
assert not meta["unexamined"]
sources = read(out / "sources.csv")
pmids = {row["pmid"] for row in sources}
assert len(pmids) == len(sources) == 66
keys = "target_id component_id accession taxonomy_id entry_version sequence_version".split()

def check(rows):
    decisions = {r["decision_id"]:r for r in rows}
    assert len(rows) == len(decisions) and decisions.keys() == families.keys()
    assert Counter(x["role"] for x in rows) == meta["roles"]
    assert Counter(x["finding"] for x in rows) == meta["findings"]
    assert {j for x in rows for j in x["studies"].split("|") if j} == pmids
    for k,row in decisions.items():
        f, a = families[k], mechanisms[k]
        assert all(row[n] == f[n] == a[n] for n in keys)
        assert row["sequence_sha256"] == a["sequence_sha256"]
        assert row["reason"] and row["transfer"] == "HOLD" and row["profile_write"] == "0"
        assert (f["flag"] == "Fragment") == (row["role"] == "FRAGMENT_UNKNOWN")
        assert (f["route"] == "parent") == (row["role"] in {"AUXILIARY","AUX_CANDIDATE"})
        if row["role"] in {"UNRESOLVED","AUX_CANDIDATE","FRAGMENT_UNKNOWN"}:
            assert row["finding"] == "WITHHOLD"
        else:
            assert row["finding"] == "EXPERIMENT_ONLY" and row["studies"]
    by_acc = {v["accession"]:v for v in rows}
    for k, role in [("P11716","PORE_EVIDENCE"),("Q8WN72","FRAGMENT_UNKNOWN"),
                    ("Q00194","MULTIPLE_ASSEMBLIES"),("Q9NS61","AUXILIARY"),
                    ("P98161","HETERO_COMPONENT"),("O94886","MONOMER")]:
        assert by_acc[k]["role"] == role
    assert "27662087" not in by_acc["Q8WN72"]["studies"].split("|")
    return sorted(tuple(sorted(row.items())) for row in rows)

rows = read(out / "roles.csv")
assert check(rows) == check(rows[::-1])
def reject(changed):
    try:
        check(changed)
    except AssertionError:
        return
    raise ValueError("undetected substitution")

reject(rows[:-1])
reject(rows[1:] + [rows[1]])
for field in keys + ["sequence_sha256"]:
    reject([{**row,field:"wrong"} if row["accession"] == "P11716" else row for row in rows])
for left,right in [("Q8WN72","P11716"),("Q9NS61","Q00194"),("P98161","O94886")]:
    swap = {r["accession"]:r["role"] for r in rows}
    swap[left],swap[right] = swap[right],swap[left]
    reject([{**r,"role":swap[r["accession"]]} for r in rows])
reject([{**row,"profile_write":"1"} if row["accession"] == "P54131" else row for row in rows])
print("83 identities, 66 studies, 13 negative controls passed")

if os.environ.get("RF208_SOURCES"):
    records = {}
    kb = meta["uniprot"]
    for name, expected in kb["sha256"].items():
        data = (Path(os.environ["RF208_SOURCES"]) / kb["path"] / name).read_bytes()
        assert sha(data) == expected
        records.update((v["primaryAccession"],v) for v in json.loads(data)["results"])
    all_ids = set()
    for row in rows:
        entry = records[row["accession"]]
        assert sha(entry["sequence"]["value"].encode()) == row["sequence_sha256"]
        sub = [c for c in entry.get("comments",[]) if c["commentType"] == "SUBUNIT"]
        assert len(sub) == int(row["subunit_count"])
        evidence = [e for c in sub for t in c["texts"] for e in t.get("evidences",[])]
        ids = {e["id"] for e in evidence if e.get("source") == "PubMed"}
        all_ids.update(ids)
        assert "|".join(sorted(ids)) == row["subunit_pmids"]
        assert "|".join(sorted({e["evidenceCode"] for e in evidence})) == row["eco"]
    assert len(all_ids) == meta["subunit_pmids"] == 113
    assert sum(int(r["subunit_count"]) for r in rows) == meta["subunit_comments"] == 62
    assert sum(int(r["subunit_count"]) > 0 for r in rows) == meta["subunit_records"] == 60
    print("UniProtKB SUBUNIT verified")
```
