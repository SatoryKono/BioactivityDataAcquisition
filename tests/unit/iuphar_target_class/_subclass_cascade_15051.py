"""Rebuild the offline #15051 ledger from the pinned Gold, GO and RF-112 snapshots."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "reports/evidence"
GAP = ROOT / "target-gold-v13/rf005c-remaining.csv"
GO = ROOT / "target-gold-v13/go-mf-mapping-14882.json"
EC = ROOT / "14885/ec-mapping.json"
GOLD = ROOT / "14830/manifest.json"
PACKAGE = ROOT / "15051"
RULES = PACKAGE / "rules.json"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_hash(keys):
    return digest("".join(f"{k}\n" for k in sorted(keys)).encode())


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read(path):
    return json.loads(path.read_bytes())


def as_list(value):
    if not value or value == "unknown":
        return []
    data = json.loads(value)
    return data if isinstance(data, list) else [data]


def profile(path):
    import pyarrow.parquet as pq

    pin = read(GOLD)["inputs"]["gold"]
    if digest(path.read_bytes()) != pin["file_sha256"]:
        raise ValueError("Gold v13 file mismatch")
    data = pq.read_table(
        path,
        columns=[
            "target_id",
            "effective_class",
            "effective_subclasses",
            "pref_name",
            "taxonomy_id",
            "target_component_synonyms",
            "target_ec_numbers",
            "component_descriptions",
        ],
    ).to_pylist()
    by_id = {r["target_id"]: r for r in data}
    if len(data) != len(by_id) or key_hash(by_id) != pin["sorted_ids_lf"]:
        raise ValueError("Gold v13 key mismatch")
    return by_id


def proteins(cache, keys):
    selected = {
        r["target_id"]: r["selected"]
        for r in rows(cache / "composite-coverage.csv")
        if r["target_id"] in keys
    }
    records, pins = {}, {}
    for src in rows(cache / "public-sources.csv"):
        name = src["file"]
        if not re.fullmatch(
            r"raw/uniprot/mapping/[\w-]+/results-\d+\.json\.meta", name
        ):
            continue
        data = gzip.decompress((cache / name).with_suffix(".gz").read_bytes())
        if digest(data) != src["response_sha256"] or src["version"] != "2026_04":
            raise ValueError(name)
        pins[name] = digest(data)
        for hit in json.loads(data)["results"]:
            k, entry = hit["from"], hit["to"]
            if k not in keys or entry["primaryAccession"] != selected[k]:
                continue
            if k in records:
                raise ValueError("Repeated accession for " + k)
            records[k] = entry
    if len(records) != 3595 or set(selected) != keys:
        raise ValueError("Incomplete RF-112 mapping")
    pins["composite-coverage.csv"] = digest(
        (cache / "composite-coverage.csv").read_bytes().replace(b"\r\n", b"\n")
    )
    return records, pins


def hierarchy(obo):
    data = gzip.decompress(obo.read_bytes())
    if digest(data) != read(GO)["inputs"]["go-basic.obo"]["sha256"]:
        raise ValueError("GO release mismatch")
    graph = {}
    for block in data.decode().split("\n[Term]\n")[1:]:
        key = block.splitlines()[0].removeprefix("id: ")
        graph[key] = re.findall(r"^is_a: (GO:\d+)", block, re.M)
        for alt in re.findall(r"^alt_id: (GO:\d+)", block, re.M):
            graph[alt] = [key]

    @cache
    def ancestors(term):
        return {term}.union(*(ancestors(parent) for parent in graph.get(term, ())))

    return ancestors


def tokens(row, kind):
    fields = [
        s["component_synonym"]
        for s in as_list(row["target_component_synonyms"])
        if s["syn_type"] == kind
    ]
    if kind == "UNIPROT":
        fields = [row["pref_name"], *as_list(row["component_descriptions"]), *fields]
    return sorted(
        {
            s.strip().casefold()
            for s in fields
            if s and s.strip().casefold() not in {"", "unknown", "none", "null"}
        }
    )


def donors(data, base):
    names, genes = defaultdict(set), defaultdict(set)
    for k in base:
        for word in tokens(data[k], "UNIPROT"):
            names[word].add(k)
        if data[k]["taxonomy_id"] == 9606:
            for gene in tokens(data[k], "GENE_SYMBOL"):
                genes[gene].add(k)
    return names, genes


def transfer(row, kind, index, base):
    matches = [
        (word, k) for word in tokens(row, kind) for k in sorted(index.get(word, ()))
    ]
    if not matches:
        return None
    # A single vote per donor even when several names coincide.
    counts = Counter(base[k] for k in {k for _, k in matches})
    label = min(counts, key=lambda item: (-counts[item], item))
    word, donor = min(pair for pair in matches if base[pair[1]] == label)
    return label, donor + "|" + word


def ec_numbers(obj):
    if isinstance(obj, list):
        for item in obj:
            yield from ec_numbers(item)
    elif isinstance(obj, dict):
        for ec in obj.get("ecNumbers", []):
            yield ec["value"]
        for item in obj.values():
            yield from ec_numbers(item)


def ec_hit(row, entry, groups):
    codes = set((row["target_ec_numbers"] or "").split("|"))
    codes.update(ec_numbers(entry.get("proteinDescription", {})))
    for note in entry.get("comments", []):
        if note["commentType"] == "CATALYTIC ACTIVITY":
            codes.add(note.get("reaction", {}).get("ecNumber", ""))
    hits = sorted(
        c for c in codes if c and re.fullmatch(r"[1-7](?:\.(?:[0-9]+|n[0-9]+|-)){3}", c)
    )
    if not hits:
        return None
    label = groups[hits[0][0]]
    if len({c[0] for c in hits}) > 1:
        label = "Multifunctional"
    elif any(c.startswith("2.7.") for c in hits):
        label = "Kinase"
    return label, "|".join(hits)


def go_hit(entry, ancestors, rules):
    terms = []
    for ref in entry.get("uniProtKBCrossReferences", []):
        if ref["database"] != "GO":
            continue
        props = {x["key"]: x["value"] for x in ref["properties"]}
        if props["GoTerm"].startswith("F:"):
            terms.append((ref["id"], props["GoTerm"], props.get("GoEvidenceType", "")))
    matches = {}
    # R-VG in #14882 distinguishes a channel from a channel regulator.
    regulator = any("GO:0016247" in ancestors(t) for t, _, _ in terms)
    for term, title, eco in sorted(terms):
        for root, label in rules:
            if regulator and root == "GO:0022832":
                continue
            if root in ancestors(term) and not (root == term == "GO:0003723"):
                matches.setdefault(label, f"{term}|{root}|{eco}")
        if re.search(r"histone H\w+K\d+me[123] reader activity", title, re.I):
            matches.setdefault("Methyllysine reader proteins", f"{term}|histone|{eco}")
    enzymes = [
        label
        for root, label in rules
        if root
        in {
            "GO:0016491",
            "GO:0016740",
            "GO:0016787",
            "GO:0016829",
            "GO:0016853",
            "GO:0016874",
        }
        and label in matches
    ]
    for _, label in [*rules, ("", "Methyllysine reader proteins")]:
        if label in matches:
            if label in enzymes and len(enzymes) > 1:
                return "Multifunctional", ";".join(matches[x] for x in enzymes)
            return label, matches[label]
    return None


def family_hit(entry, rules):
    statements = [
        line["value"].casefold()
        for note in entry.get("comments", [])
        if note["commentType"] == "SIMILARITY"
        for line in note.get("texts", [])
    ]
    for pattern, label in rules["family"]:
        if any(pattern in item for item in statements):
            return label, "family|" + pattern
    keywords = {x["name"] for x in entry.get("keywords", [])}
    for term, label in rules["keyword"]:
        if term in keywords:
            return label, "keyword|" + term
    return None


def domain_hit(entry, rules):
    terms = {
        r["id"]
        for r in entry.get("uniProtKBCrossReferences", [])
        if r["database"] in {"InterPro", "Pfam"}
    }
    return next(
        ((label, term) for term, label in rules["domain"] if term in terms), None
    )


def modes(data, base, direct):
    pools = defaultdict(Counter)
    for k, label in base.items():
        pools[data[k]["effective_class"]][label] += 1
    known = set(pools)
    for k, (_, label, _) in direct.items():
        parent = data[k]["effective_class"]
        if parent and parent not in known:
            pools[parent][label] += 1
    result = {}
    for parent, counts in pools.items():
        winner = min(counts, key=lambda x: (-counts[x], x))
        result[parent] = {
            "pool": "gold" if parent in known else "steps_1_6",
            "label": winner,
            "votes": counts[winner],
            "n": sum(counts.values()),
        }
    return result


def cascade(data, gap, entries, ancestors, rules, groups):
    base = {
        k: as_list(r["effective_subclasses"])[0]
        for k, r in data.items()
        if k not in gap
    }
    names, genes = donors(data, base)
    direct = {}
    raw = Counter()
    matches = {}
    for k in sorted(gap):
        row = data[k]
        entry = entries.get(k, {})
        hits = (
            transfer(row, "UNIPROT", names, base),
            ec_hit(row, entry, groups),
            go_hit(entry, ancestors, rules["go"]),
            family_hit(entry, rules),
            transfer(row, "GENE_SYMBOL", genes, base),
            domain_hit(entry, rules),
        )
        matches[k] = "".join(str(i) for i, hit in enumerate(hits, 1) if hit)
        for step, hit in enumerate(hits, 1):
            if hit:
                raw[step] += 1
                direct.setdefault(k, (step, *hit))
    modal = modes(data, base, direct)
    result = []
    for k in sorted(gap):
        parent = data[k]["effective_class"]
        if k in direct:
            step, label, reason = direct[k]
        elif parent in modal:
            choice = modal[parent]
            step, label, reason = 7, choice["label"], choice["pool"]
        else:
            step, label, reason = 0, "", "NO_PARENT_MODE"
        result.append(
            [
                k,
                parent or "NULL",
                label,
                step,
                reason,
                entries.get(k, {}).get("primaryAccession", ""),
                matches[k],
            ]
        )
    return result, modal, dict(raw)


def dump(path, columns, records):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(records)


def build(parquet, cache, obo, dest):
    data = profile(parquet)
    gap = {r["target_id"]: r for r in rows(GAP)}
    if (
        key_hash(gap)
        != read(ROOT / "14900/classification.json")["remainder"]["ids_sha256"]
    ):
        raise ValueError("RF-005c membership changed")
    if any(
        len(as_list(data[k]["effective_subclasses"])) != 1
        for k in data.keys() - gap.keys()
    ):
        raise ValueError("Expected one label per baseline donor")
    entries, pins = proteins(cache, gap.keys())
    results, modal, raw = cascade(
        data, gap, entries, hierarchy(obo), read(RULES), read(EC)["rules"]["groups"]
    )
    gain = {k: label for k, _, label, step, *_ in results if step}
    before = {k: as_list(row["effective_subclasses"]) for k, row in data.items()}
    base = set(data) - set(gap)
    if len(base) != 5525 or len(gap) != 3617 or len(gain) < 3000:
        raise ValueError("Unexpected population or insufficient assignments")
    dest.mkdir(exist_ok=True, parents=True)
    dump(
        dest / "assignments.csv",
        (
            "target_id",
            "parent",
            "subclass",
            "step",
            "basis",
            "uniprot",
            "matched_steps",
        ),
        results,
    )
    dump(
        dest / "regression.csv",
        ("target_id", "before", "after", "status"),
        (
            (
                k,
                "|".join(before[k]),
                gain.get(k, "|".join(before[k])),
                "ADDED" if k in gain else "PRESERVED" if k in base else "UNASSIGNED",
            )
            for k in sorted(data)
        ),
    )
    counts = Counter(row[3] for row in results)
    total = len(base) + len(gain)
    passport = {
        "issue": 15051,
        "scope": "heuristic_cascade_only",
        "gold": read(GOLD)["inputs"]["gold"],
        "source": {
            "chembl": 37,
            "uniprot": "2026_04",
            "uniprot_rows": len(entries),
            "go": read(GO)["inputs"]["go-basic.obo"]["version"],
            "go_sha256": read(GO)["inputs"]["go-basic.obo"]["sha256"],
            "rf112_sha256": pins,
        },
        "repo_sha256": {
            str(p.relative_to(ROOT).as_posix()): digest(
                p.read_bytes().replace(b"\r\n", b"\n")
            )
            for p in (GAP, GO, EC, GOLD, RULES, ROOT / "14900/classification.json")
        },
        "baseline_ids_sha256": key_hash(base),
        "gap_ids_sha256": key_hash(gap),
        "added_ids_sha256": key_hash(gain),
        "donor_modes": modal,
        "step_counts": {i: counts[i] for i in range(1, 8)},
        "hits_before_priority": raw,
        "baseline": len(base),
        "residual": len(gap),
        "added": len(gain),
        "unassigned": counts[0],
        "step_1_to_6": len(gain) - counts[7],
        "before_fallback": total - counts[7],
        "coverage_numerator": total,
        "denominator": len(data),
        "coverage_percent": round(100 * total / len(data), 4),
        "delta_to_8228": total - 8228,
        "scientific_accuracy": "NOT_ASSESSED",
        "production_writes": 0,
        "rf112_qualification": False,
        "release_authorized": False,
        "output_sha256": {
            n: digest((dest / n).read_bytes())
            for n in ("assignments.csv", "regression.csv")
        },
    }
    (dest / "passport.json").write_text(
        json.dumps(passport, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(counts, modal, raw, total, passport["coverage_percent"])


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
