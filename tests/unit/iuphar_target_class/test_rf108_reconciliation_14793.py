"""Independent, input-bound technical passport for RF-108. No release authority."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from tests.unit.iuphar_target_class import _rf108_archive

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3] / "reports/evidence"
DATA = ROOT / "14793"
RUN = ROOT / "14792"
PASSPORT = json.loads((DATA / "passport.json").read_bytes())
PLAN = json.loads((ROOT / "14791/input-manifest.json").read_bytes())


def _sha(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _check_boundary(p):
    run = json.loads((RUN / "run.json").read_bytes())
    assert p["issue"] == 14793 and p["parent"] == 14618
    assert p["decision"] == run["decision"] == "NO-GO"
    assert p["profiles"] == run["profiles"]
    assert p["versions"] == PLAN["versions"] == run["versions"]
    assert p["blockers"] == run["blockers"]
    assert all(
        p[k] is run[k] is False
        for k in (
            "qualified",
            "scientific_acceptance",
            "write_authorized",
            "release_authorized",
        )
    )
    assert p["confirmed_original_mutations"] == run["original_probe"]["confirmed"] == 0
    assert (
        p["unknown_original_mutations"]
        == run["original_probe"]["expected_mutations"]
        == 60
    )
    assert set(p["inputs"]) == {
        *(f"14792/{name}" for name in run["output_sha256"]),
        "14792/README.md",
        "14792/run.json",
        "14791/protocol.md",
        "14791/input-manifest.json",
        "14801/ec-negatives.csv",
    }
    for name, value in p["inputs"].items():
        assert _sha(ROOT / name) == value, name
    assert _sha(DATA / "decisions.csv") == p["decisions_sha256"]


def _check_cases(records):
    planned = {c["target_id"]: c for c in PLAN["cases"]}
    assert len(planned) == len(records) == 32
    assert set(planned) == {r["target_id"] for r in records}
    observed = _rows(RUN / "cases.csv")
    assert len(observed) == 108
    for row in records:
        k = row["target_id"]
        case = planned[k]
        assert row["disposition"] == "NO-GO"
        assert row["stratum"] == case["stratum"]
        layers = ["silver", "gold"] if case["gold_v13"] else ["silver"]
        assert row["silver_profiles"] == "2"
        assert row["gold_profiles"] == ("2" if case["gold_v13"] else "0")
        actual = [o for o in observed if o["target_id"] == k]
        assert {(o["layer"], o["profile"]) for o in actual} == {
            (layer, profile) for layer in layers for profile in ("base", "l2c")
        }
        assert len(actual) == int(row["accepted_observations"]) == 2 * len(layers)
        assert all(o["strict"] == o["plain"] == "True" for o in actual)
        outcomes = Counter(o["outcome"] for o in actual)
        if case["stratum"] == "REDUCED_FIELDS":
            assert outcomes == {"PRESERVED": 2, "EXTERNAL_PIN_REQUIRED": 2}
            assert row["reason"] == "EXTERNAL_PIN_REQUIRED"
        elif case["stratum"] == "EC_STRICT":
            assert outcomes == {"RESTORED_IDENTITY": len(actual)}
            assert row["reason"] == "RESTORED_IN_EXPERIMENT_ONLY"
        else:
            assert outcomes == {"KEEP_UNASSIGNED": len(actual)}
            assert row["reason"] == "KEEP_UNASSIGNED"


def test_named_decisions_and_input_pins():
    _check_boundary(PASSPORT)
    _check_cases(_rows(DATA / "decisions.csv"))
    population = _rows(RUN / "population.csv")
    mapping = {r["target_id"]: r["rows_sha256"] for r in population}
    assert len(mapping) == len(population) == 10714
    raw = json.dumps(mapping, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(raw).hexdigest() == PASSPORT["population_sha256"]
    assert (
        sum(4 if r["layers"] == "Silver+Gold" else 2 for r in population)
        == PASSPORT["n_originals"]
        == 39712
    )


def test_compare_original_and_experimental_source_checks():
    def by_case(path):
        records = _rows(path)
        keyed = {(r["schema"], r["case"]): r for r in records}
        assert len(keyed) == len(records) == 84
        return keyed

    earlier = by_case(RUN / "ec.csv")
    later = by_case(ROOT / "14801/ec-negatives.csv")
    assert earlier.keys() == later.keys()
    delta = Counter()
    for key, a in earlier.items():
        b = later[key]
        assert a["bound"] == b["bound"] == str(key[1] == "control")
        if key[1] != "control":
            delta[a["structural"], b["structural"]] += 1
    assert delta == {
        ("ACCEPTED", "ACCEPTED"): 24,
        ("ACCEPTED", "REJECTED"): 30,
        ("REJECTED", "REJECTED"): 24,
    }
    assert PASSPORT["technical_comparison"]["structural_false_admissions"] == 24


@pytest.mark.parametrize(
    "key,value",
    [
        ("decision", "GO"),
        ("unknown_original_mutations", 0),
        ("scientific_acceptance", True),
        ("write_authorized", True),
        ("release_authorized", True),
        ("blockers", []),
        ("inputs", {}),
    ],
)
def test_no_promotion_or_missing_evidence(key, value):
    with pytest.raises(AssertionError):
        _check_boundary({**PASSPORT, key: value})


@pytest.mark.parametrize(
    "field",
    ["target_id", "gold_profiles", "reason", "disposition", "accepted_observations"],
)
def test_row_corruption_is_rejected(field):
    records = _rows(DATA / "decisions.csv")
    original = deepcopy(records)
    records[0][field] = "0" if field == "accepted_observations" else "changed"
    with pytest.raises(AssertionError):
        _check_cases(records)
    _check_cases(original)


def test_archive_rejects_repeated_keys_and_missing_rows(tmp_path):
    with pytest.raises(AssertionError):
        _rf108_archive.index([{"target_id": "A"}, {"target_id": "A"}], "target_id")
    (tmp_path / "regression.csv").write_text(
        "target_id,profile,layer\n", encoding="utf-8"
    )
    with pytest.raises(AssertionError):
        _rf108_archive.projections(tmp_path)
