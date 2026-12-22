"""Compile immutable cascade lookup data from Gold v13 and the pinned GO release."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from functools import cache
from pathlib import Path

from tests.unit.iuphar_target_class import _subclass_cascade_15051 as release


def _graph(path, terms, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("GO release mismatch")
    nodes = {}
    titles = {}
    for block in raw.decode().split("\n[Term]\n")[1:]:
        name = block.splitlines()[0].removeprefix("id: ")
        nodes[name] = re.findall(r"^is_a: (GO:\d+)", block, re.M)
        for alias in re.findall(r"^alt_id: (GO:\d+)", block, re.M):
            nodes[alias] = [name]
        if "namespace: molecular_function" in block:
            title = re.search(r"^name: (.*)$", block, re.M)
            if title:
                titles[name] = title[1].strip().casefold()

    @cache
    def ancestors(key):
        return ({key} & terms).union(*(ancestors(t) for t in nodes.get(key, ())))

    return {
        k: [titles.get(k), sorted(ancestors(k))] for k in sorted(nodes) if ancestors(k)
    }


def _donors(features, gaps, admission):
    votes = {}
    records = {}
    for key in sorted(features.keys() - gaps.keys()):
        row = features[key]
        parent = row["effective_class"]
        (label,) = release.as_list(row["effective_subclasses"])
        votes.setdefault(parent, {})[key] = label
        genes = release.tokens(row, "GENE_SYMBOL") if row["taxonomy_id"] == 9606 else []
        records[key] = [parent, label, release.tokens(row, "UNIPROT"), genes]
    assert len(records) == 5525
    for key, item in gaps.items():
        if item["parent"] == "Other Protein Target" and 1 <= int(item["step"]) <= 6:
            votes.setdefault(item["parent"], {})[key] = item["subclass"]
    for parent, spec in admission["donor_modes"].items():
        ballots = votes[parent]
        data = "".join(f"{k}\t{ballots[k]}\n" for k in sorted(ballots)).encode()
        assert hashlib.sha256(data).hexdigest() == spec["donors_sha256"]
        counts = Counter(ballots.values())
        assert len(ballots) == spec["n"]
        assert min(counts, key=lambda k: (-counts[k], k)) == spec["label"]
        assert counts[spec["label"]] == spec["votes"]
    return records


def compile_cascade(parquet, obo):
    package = Path("reports/evidence/15051")
    admission = release.read(
        Path("configs/reference/iuphar/candidate-v4/admission-v1.json")
    )
    manifest = release.read(package / "passport.json")
    for name in ("assignments.csv", "rules.json"):
        data = (package / name).read_bytes().replace(b"\r\n", b"\n")
        assert release.digest(data) == (
            manifest["output_sha256"][name]
            if name == "assignments.csv"
            else manifest["repo_sha256"]["15051/rules.json"]
        )
    rules = release.read(package / "rules.json")
    gaps = {r["target_id"]: r for r in release.rows(package / "assignments.csv")}
    records = _donors(release.profile(parquet), gaps, admission)
    terms = {k for k, _ in rules["go"]} | {"GO:0016247"}
    go = _graph(obo, terms, manifest["source"]["go_sha256"])
    return {
        "version": "rf006-1.0.0",
        "rules": rules,
        "ec": release.read(release.EC)["rules"]["groups"],
        "donors": records,
        "go": go,
        "go_sha256": manifest["source"]["go_sha256"],
        "gold_sha256": manifest["gold"]["file_sha256"],
    }


if __name__ == "__main__":
    document = compile_cascade(Path(sys.argv[1]), Path(sys.argv[2]))
    with Path(sys.argv[3]).open("xb") as stream:
        for section, values in sorted(document.items()):
            for key, value in (
                sorted(values.items()) if isinstance(values, dict) else [("", values)]
            ):
                stream.write(
                    (
                        json.dumps(
                            [section, key, value],
                            separators=(",", ":"),
                            ensure_ascii=False,
                        )
                        + "\n"
                    ).encode()
                )
    print(release.digest(Path(sys.argv[3]).read_bytes()))
