"""Independent technical recount for #14793. Use original, hash-pinned RF-108 files."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence"
HERE = EVIDENCE / "14793"
RUN = EVIDENCE / "14792"


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def fingerprint(data):
    return digest(
        json.dumps(
            data,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    )


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def index(records, *names):
    result = {tuple(x[k] for k in names): x for x in records}
    assert len(result) == len(records)
    return result


def projections(archive):
    population = index(rows(RUN / "population.csv"), "target_id")
    cases = index(rows(RUN / "cases.csv"), "target_id", "profile", "layer")
    groups = defaultdict(list)
    table = rows(archive / "regression.csv")
    assert len(table) == 39712
    for record in table:
        groups[record["target_id"],].append(record)
    assert groups.keys() == population.keys() and len(groups) == 10714
    matched = 0
    for key, group in groups.items():
        assert fingerprint({"projections": group}) == population[key]["rows_sha256"], (
            key
        )
        for projection in group:
            case = cases.get((*key, projection["profile"], projection["layer"]))
            if case:
                assert all(case[field] == value for field, value in projection.items())
                matched += 1
    assert matched == len(cases) == 108
    return fingerprint({k[0]: v["rows_sha256"] for k, v in population.items()})


def check_observations(archive):
    original = index(rows(archive / "historical-recheck.csv"), "target_id")
    current = index(rows(RUN / "historical.csv"), "target_id")
    assert original.keys() == current.keys() and len(original) == 4219
    for key, row in original.items():
        assert row["reason"] == "" and row["as_new"] == "False"
        assert current[key] == {**row, "reason": "NEW_REQUIRES_SOURCE_HASH"}
    results = read(archive / "bound-controls.json")["results"]
    bound = index(rows(RUN / "ec.csv"), "schema", "case")
    computed = index(results, "schema", "case")
    assert computed.keys() == bound.keys() and len(computed) == 84
    for key, item in computed.items():
        assert fingerprint(item["observation"]) == bound[key]["observation_sha256"]
        assert item["result"] == bound[key]["structural"]
        assert str(item["bound"]) == bound[key]["bound"] == str(key[1] == "control")
    return Counter(r["status"] for r in current.values())


def main(archive):
    run = read(RUN / "run.json")
    for name, pin in run["local_sha256"].items():
        assert digest((archive.parent / name).read_bytes()) == pin, name
    assert read(archive / "projection-pin-v2.json") == read(RUN / "projection.json")
    assert read(archive / "readback.json") == read(RUN / "readback.json")
    assert projections(archive) == read(HERE / "passport.json")["population_sha256"]
    assert check_observations(archive) == {
        "single_group": 3961,
        "multiple_groups": 181,
        "conflicting_activity_name": 75,
        "insufficient_evidence": 2,
    }


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    main(Path(sys.argv[1]))
