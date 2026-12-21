"""RF-108 technical results must not confer a new EC or Composite admission."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3] / "reports/evidence"
DATA = ROOT / "14792"
PLAN = json.loads((ROOT / "14791/input-manifest.json").read_bytes())
RUN = json.loads((DATA / "run.json").read_bytes())
CASES = {r["target_id"]: r for r in PLAN["cases"]}
REDUCED = {k for k, x in CASES.items() if x["protocol"] == "B"}
RECOVERED = {k for k, x in CASES.items() if x["stratum"] == "EC_STRICT"}


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _index(rows, *fields):
    index = {tuple(x[f] for f in fields): x for x in rows}
    assert len(index) == len(rows)
    return index


def _digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def test_result_is_bound_to_protocol_and_denies_release():
    assert RUN["issue"] == 14792 and RUN["parent"] == 14618
    assert RUN["versions"] == PLAN["versions"] and RUN["decision"] == "NO-GO"
    assert all(
        RUN[k] is False
        for k in (
            "qualified",
            "release_authorized",
            "scientific_acceptance",
            "write_authorized",
        )
    )
    assert RUN["projection"]["physical_rf112"] == "NOT_RUN"
    assert RUN["original_probe"] == {
        "expected_mutations": 60,
        "confirmed": 0,
        "reason": "ORIGINAL_SERIES_NOT_RECOVERED",
    }
    assert RUN["original_probe"]["reason"] in RUN["blockers"]
    assert set(RUN["input_sha256"]) == {
        "14791/input-manifest.json",
        "14791/protocol.md",
        "14801/targets.csv",
        "14801/scenarios.csv",
    }
    assert set(RUN["output_sha256"]) == {
        "historical.csv",
        "cases.csv",
        "population.csv",
        "projection.json",
        "readback.json",
        "ec.csv",
    }
    for folder, files in ((ROOT, RUN["input_sha256"]), (DATA, RUN["output_sha256"])):
        for name, expected in files.items():
            assert _digest(folder / name) == expected, name


def test_population_keeps_both_layers_and_all_named_exceptions():
    targets = _index(_rows(ROOT / "14801/targets.csv"), "target_id")
    population = _index(_rows(DATA / "population.csv"), "target_id")
    assert len(population) == 10714 and population.keys() == targets.keys()
    assert sum(x["gold"] == "True" for x in targets.values()) == 9142
    assert len(CASES) == 32 and len(REDUCED) == 6 and len(RECOVERED) == 9
    assert (
        len(RECOVERED & {k for (k,), x in targets.items() if x["gold"] == "True"}) == 3
    )
    for (key,), x in population.items():
        ref = targets[key,]
        assert x["layers"] == ("Silver+Gold" if ref["gold"] == "True" else "Silver")
        assert x["ordinary_and_strict"] == x["compact_005"] == "PASS"
        assert x["compact_l2c"] == (
            "REJECTED_MISSING_FIELDS" if key in REDUCED else "PASS"
        )
        assert x["delta"] == ("EC_IDENTITY_ONLY" if key in RECOVERED else "PRESERVED")
        assert (key in RECOVERED) == (ref["recovered"] == "True")
        assert (key in REDUCED) == (ref["external_pin"] == "True")
        assert len(bytes.fromhex(x["rows_sha256"])) == 32


def _check_cases(rows):
    results = _index(rows, "target_id", "layer", "profile")
    expected = {
        (k, layer, profile)
        for k, c in CASES.items()
        for layer in ("silver", "gold")
        if layer == "silver" or c["gold_v13"]
        for profile in ("base", "l2c")
    }
    assert results.keys() == expected and len(results) == 108
    for (key, _, profile), row in results.items():
        c = CASES[key]
        assert row["case_id"] == c["case"] and row["protocol"] == c["protocol"]
        assert row["reason"] == c["historical"]
        assert row["strict"] == row["plain"] == "True"
        assert (row["prior"] != row["candidate"]) == (key in RECOVERED)
        assert row["changed"] == str(key in RECOVERED)
        assert row["compact"] == str(not (key in REDUCED and profile == "l2c"))
        if key in REDUCED:
            assert row["outcome"] == (
                "EXTERNAL_PIN_REQUIRED" if profile == "l2c" else "PRESERVED"
            )
            assert row["prior_strict"] == "outside control"
        else:
            assert row["accession"] == c["accession"] and row["component_id"] == str(
                c["component_id"]
            )
            assert row["outcome"] == (
                "RESTORED_IDENTITY" if key in RECOVERED else "KEEP_UNASSIGNED"
            )
            assert row["prior_strict"] == (
                "refused invalid candidate target decision before write"
                if key in RECOVERED
                else "accepted"
            )


def test_protocol_catches_changed_binding_duplicate_and_false_compact_success():
    rows = _rows(DATA / "cases.csv")
    _check_cases(rows)
    with pytest.raises(AssertionError):
        _check_cases([*rows[:-1], rows[0]])
    for group, field, value in (
        (RECOVERED, "accession", ""),
        (RECOVERED, "component_id", "wrong"),
        (REDUCED, "compact", "True"),
        (set(CASES) - RECOVERED - REDUCED, "outcome", "ASSIGNED"),
    ):
        copy = deepcopy(rows)
        row = next(x for x in copy if x["target_id"] in group and x["profile"] == "l2c")
        row[field] = value
        with pytest.raises(AssertionError):
            _check_cases(copy)


def test_archived_unhashed_ec_can_only_be_historical():
    archive = _index(_rows(DATA / "historical.csv"), "target_id")
    assert len(archive) == 4219
    assert Counter(x["status"] for x in archive.values()) == {
        "single_group": 3961,
        "multiple_groups": 181,
        "conflicting_activity_name": 75,
        "insufficient_evidence": 2,
    }
    assert {k for (k,) in archive if k in RECOVERED} == {
        "CHEMBL3879864",
        "CHEMBL4523281",
        "CHEMBL6066961",
    }
    for row in archive.values():
        assert row["historical"] == "True" and row["as_new"] == "False"
        assert row["reason"] == "NEW_REQUIRES_SOURCE_HASH"
        assert len(bytes.fromhex(row["document_sha256"])) == 32


def test_supplemental_series_is_separate_from_missing_original():
    rows = _index(_rows(DATA / "ec.csv"), "schema", "case")
    other = _index(_rows(ROOT / "14801/ec-negatives.csv"), "schema", "case")
    assert len(rows) == 84 and rows.keys() == other.keys()
    assert sum(x["structural"] == "ACCEPTED" for x in rows.values()) == 60
    assert len({name for name, _ in rows}) == 6
    for (schema, case), row in rows.items():
        assert row["bound"] == other[schema, case]["bound"] == str(case == "control")
        assert row["structural"] in {"ACCEPTED", "REJECTED"}
        assert (
            row["observation_sha256"]
            == rows[next(iter(rows))[0], case]["observation_sha256"]
        )
    assert RUN["supplemental"] == {
        "synthetic_schema_envelope": True,
        "controls": 6,
        "mutations": 78,
        "structural_false_admissions": 54,
        "bound_false_admissions": 0,
    }


def _check_readback(readback):
    pin = json.loads((DATA / "projection.json").read_bytes())
    assert set(pin["audit"]) == set(readback) == REDUCED
    supplement = set(
        pin["detail_fields"] + pin["source_fields"] + ["target_id", "reference"]
    )
    expected = {("projection", k) for k in pin["composite_fields"]} | {
        ("supplement", k) for k in supplement
    }
    assert len(expected) == 48
    for key, row in readback.items():
        assert pin["audit"][key]["reference"]["target_id"] == key
        assert pin["audit"][key]["reference"]["profile"] == RUN["profiles"]["l2c"]
        assert row["bound"] is True and row["missing_source"] is False
        assert row["compact"] is row["plus14"] is False
        assert row["wrong_key_rejections"] == 5
        events = _index(row["events"], "table", "field")
        assert events.keys() == expected
        assert all(
            x["bound_delete"] is x["bound_replace"] is False and x["origin"]
            for x in events.values()
        )
        assert row["minimum"] == sorted(
            f
            for (layer, f), x in events.items()
            if layer == "supplement" and x["native_required"]
        )
        assert len(row["minimum"]) == (11 if key == "CHEMBL4105913" else 16)


def test_compact_readback_must_reject_missing_reference_and_invalid_copies():
    records = json.loads((DATA / "readback.json").read_bytes())
    _check_readback(records)
    first = next(iter(records))
    for field in ("bound_delete", "bound_replace"):
        copy = deepcopy(records)
        next(x for x in copy[first]["events"] if x["field"] == "reference")[field] = (
            True
        )
        with pytest.raises(AssertionError):
            _check_readback(copy)
