"""Independently join RF-116 with RF-108, RF-110 and the four RF-112 plans."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3] / "reports/evidence"
GROUPS = {
    "LABEL_BYPASS": 90,
    "RECONSTRUCTED_103": 103,
    "LABEL_DENIED": 883,
    "REDUCED_FIELDS": 6,
}


def _json(name):
    return json.loads((ROOT / name).read_bytes())


def _rows(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _index(rows, *columns):
    result = {tuple(r[k] for k in columns): r for r in rows}
    assert len(result) == len(rows) and all(all(key) for key in result)
    return result


def _digest(name):
    return hashlib.sha256(
        (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()


PLAN = _json("14794/input-manifest.json")
RUN = _json("14795/run.json")
ATTEMPTS = _json("14806/input-manifest.json")
SCOPE = {
    "LABEL_BYPASS": "L2C_DIAGNOSTIC",
    "RECONSTRUCTED_103": "SYNTHETIC_TECHNICAL_ONLY",
}
KEY = ("case_id", "target_id", "group")


def _decisions(panel):
    keyed = _index(panel, *KEY)
    previous = _index(
        [r for r in _rows("14802/verdicts.csv") if r["group"] in GROUPS], *KEY
    )
    assert previous.keys() == keyed.keys()
    assert Counter(r["group"] for r in panel) == GROUPS
    projections = _json("14792/projection.json")["audit"]
    reads = _json("14792/readback.json")
    historical = {
        r["target_id"] for r in ATTEMPTS["cases"] if r["cohort"] == "l2c_historical"
    }
    assert (
        projections.keys()
        == reads.keys()
        == set(PLAN["original_only"]["ids"])
        == historical
    )
    assert {i for _, i, g in keyed if g == "REDUCED_FIELDS"} == historical
    assert {i for _, i, g in keyed if g == "LABEL_DENIED"} == set(
        PLAN["legacy_negative_controls"]["ids"]
    )
    results = []
    for key, row in sorted(keyed.items()):
        case, identifier, group = key
        old = previous[key]
        assert old["l2d"] == "NOT_RUN"
        if group == "REDUCED_FIELDS":
            assert (
                old["decision"] == "VALID_ORIGINAL"
                and old["reason"] == "bound_projection_matches"
            )
            assert (
                row["control"]
                == projections[identifier]["reference"]["projection_sha256"]
            )
            assert (
                reads[identifier]["bound"] is True
                and reads[identifier]["compact"] is False
            )
            assert (
                row["control_result"] == "1110"
                and row["outcome"] == "COMPACT_REQUIRES_PIN"
            )
            assert not row["probe"] and not row["probe_result"]
        else:
            assert old["decision"] == "REJECTED_COPY"
            reason = (
                "synthetic_unbound_Hydrolase"
                if group == "RECONSTRUCTED_103"
                else "unsupported_label"
            )
            assert old["reason"] == (
                "evidence_removed" if row["mutation"] == "remove_support" else reason
            )
            assert (
                row["outcome"]
                == {
                    "unbound_label_only": "UNBOUND_LABEL",
                    "remove_support": "MISSING_SUPPORT",
                }[row["mutation"]]
            )
            assert row["control_result"] == "1111" and row["probe_result"] == "0000"
            assert row["mixed_result"] == row["unknown_result"] == "0000"
        assert row["rf112"] == ("NOT_RUN" if group in SCOPE else "")
        results.append(
            {
                "case_id": case,
                "target_id": identifier,
                "group": group,
                "original": "BOUND_ONLY" if group == "REDUCED_FIELDS" else "PRESERVED",
                "copy": "NOT_APPLICABLE" if group == "REDUCED_FIELDS" else "REJECTED",
                "reason": row["outcome"],
                "rf112": row["rf112"] or "OUTSIDE_193",
            }
        )
    return results


def _path_matrix(panel, paths, plans):
    cases = _index(PLAN["cases"], "scenario_id", "target_id")
    probes = _index([r for r in panel if r["group"] in SCOPE], "case_id", "target_id")
    assert cases.keys() == probes.keys() and len(cases) == 193
    routes = PLAN["paths"]
    assert len(set(routes)) == len(routes) == 8
    expected = {(case, target, route) for case, target in cases for route in routes}
    actual = _index(paths, "case_id", "target_id", "path")
    assert actual.keys() == expected
    attempts = {}
    for item in plans:
        name = {"workflow": "target", "composite": "composite"}[item["process"]]
        route = f"{name}_run_{item['ordinal']}_readback"
        assert item["execution"] == "NOT_RUN"
        assert item["attempt_id"] == f"rf112-v1-{item['process']}-{item['ordinal']}"
        attempts[route] = item["attempt_id"]
    assert set(routes[4:]) == attempts.keys() and len(plans) == 4
    counts = Counter()
    for (case, target, route), row in actual.items():
        probe = probes[case, target]
        source = cases[case, target]
        group = probe["group"]
        assert source["group"] == (
            "LABEL_BYPASS_90" if group == "LABEL_BYPASS" else group
        )
        assert source["input"] == (
            "accepted" if group == "LABEL_BYPASS" else "withheld"
        )
        assert source["parent_l2c"] == probe["parent"]
        assert row["scope"] == SCOPE[group]
        assert row["mutation"] == ("" if route in attempts else probe["mutation"])
        assert row["qualified"] == "False"
        if route in attempts:
            assert probe["rf112"] == "NOT_RUN"
            assert (
                row["result"] == "NOT_RUN_RF112"
                and not row["original"]
                and not row["copy"]
            )
        else:
            slot = routes.index(route)
            assert probe["control_result"][slot] == "1" and row["original"] == "True"
            assert probe["probe_result"][slot] == "0" and row["copy"] == "False"
            assert row["result"] == "REJECTED"
        counts[route, group] += 1
    return {
        route: {
            "attempt": attempts.get(route),
            "outcome": "NOT_RUN_RF112"
            if route in attempts
            else "ORIGINAL_OK_COPY_REJECTED",
            **{group: counts[route, group] for group in SCOPE},
        }
        for route in routes
    }


def _population(gold_rows, changed):
    population = _rows("14792/population.csv")
    assert (
        len(_index(population, "target_id"))
        == PLAN["versions"]["silver"]["rows"]
        == 10714
    )
    gold = _index(gold_rows, "target_id")
    assert gold.keys() == {
        (r["target_id"],) for r in population if r["layers"] == "Silver+Gold"
    }
    assert len(gold) == 9142 and all(r["result"] == "111" for r in gold_rows)
    ids = "".join(key + "\n" for (key,) in sorted(gold))
    assert (
        hashlib.sha256(ids.encode()).hexdigest()
        == PLAN["versions"]["gold"]["sorted_target_id_lf_sha256"]
    )
    candidates = _index(changed, "target_id")
    expected = {
        (key,): group
        for group, meta in PLAN["mass_test"]["groups"].items()
        for key in meta["ids"]
    }
    assert candidates.keys() == expected.keys() <= gold.keys()
    for key, row in candidates.items():
        assert (
            row["working"] == expected[key] and row["copy"] != gold[key]["projection"]
        )
        assert row["before"] == (
            "101" if expected[key] == "Other Protein Target" else "000"
        )
        assert row["after"] == "000" and row["reason"] == "unsupported_Hydrolase"
    return {
        "originals": len(gold),
        "copies": len(changed),
        "before_rejected": sum(r["before"] == "000" for r in changed),
        "after_rejected": sum(r["after"] == "000" for r in changed),
        "working_differs": sum(r["historical"] != r["working"] for r in changed),
    }


def _passport():
    files = {
        "14794/input-manifest.json",
        "14794/protocol.md",
        "14795/run.json",
        "14795/panel.csv",
        "14795/copies.csv",
        "14795/originals.csv",
        "14795/rf110.csv",
        "14792/population.csv",
        "14792/readback.json",
        "14792/projection.json",
        "14801/paths-193.csv",
        "14802/verdicts.csv",
        "14806/input-manifest.json",
        "14796/verdicts.csv",
    }
    assert PLAN["versions"] == RUN["versions"]
    assert (
        RUN["qualified"]
        is RUN["independent_reference"]
        is RUN["release_authorized"]
        is False
    )
    assert RUN["decision"] == "NO-GO" and RUN["production_writes"] == 0
    for path, digest in RUN["sha256"].items():
        if path.startswith("reports/evidence/"):
            assert _digest(path.removeprefix("reports/evidence/")) == digest
    mass = _population(_rows("14795/originals.csv"), _rows("14795/copies.csv"))
    assert mass == RUN["mass"]
    paths = _path_matrix(
        _rows("14795/panel.csv"), _rows("14801/paths-193.csv"), ATTEMPTS["plans"]
    )
    assert RUN["physical"]["completed"] == 0 and RUN["physical"]["checks"] == 772
    return {
        "issue": 14796,
        "parent": 14635,
        "protocol": PLAN["protocol"],
        "revision": PLAN["revision"],
        "versions": PLAN["versions"],
        "run_source_sha256": RUN["source_tree_sha256"],
        "decision": "NO-GO",
        "parent_ready": False,
        "write_authorized": False,
        "qualified_physical_readbacks": 0,
        "technical_groups": GROUPS,
        "mass": mass,
        "paths": paths,
        "blocked_by": RUN["blocked_by"],
        "sha256": {name: _digest(name) for name in sorted(files)},
    }


def test_full_reconciliation_and_no_release():
    assert _decisions(_rows("14795/panel.csv")) == _rows("14796/verdicts.csv")
    assert _passport() == _json("14796/passport.json")


@pytest.mark.parametrize(
    "column,value",
    [
        ("target_id", "alien"),
        ("scope", "qualified"),
        ("original", "False"),
        ("qualified", "True"),
        ("copy", "True"),
        ("path", "other"),
    ],
)
def test_changed_path_is_rejected(column, value):
    paths = _rows("14801/paths-193.csv")
    row = next(r for r in paths if r["result"] == "REJECTED")
    row[column] = value
    with pytest.raises(AssertionError):
        _path_matrix(_rows("14795/panel.csv"), paths, ATTEMPTS["plans"])


def test_duplicate_missing_and_unexecuted_paths_are_rejected():
    paths = _rows("14801/paths-193.csv")
    panel = _rows("14795/panel.csv")
    plans = ATTEMPTS["plans"]
    for bad in (
        paths[:-1],
        [*paths[:-1], paths[0]],
        [r for r in paths if r["scope"] == "L2C_DIAGNOSTIC"],
    ):
        with pytest.raises(AssertionError):
            _path_matrix(panel, bad, plans)
    with pytest.raises(AssertionError):
        _path_matrix(panel, paths, [*plans[:-1], dict(plans[-1], execution="PASS")])
    missing = next(r for r in paths if r["result"] == "NOT_RUN_RF112")
    missing["mutation"] = "remove_support"
    with pytest.raises(AssertionError):
        _path_matrix(panel, paths, plans)
    missing.update(mutation="", result="REJECTED")
    with pytest.raises(AssertionError):
        _path_matrix(panel, paths, plans)


@pytest.mark.parametrize(
    "group,field,value",
    [
        ("REDUCED_FIELDS", "control_result", "1111"),
        ("REDUCED_FIELDS", "control", "a" * 64),
        ("LABEL_DENIED", "probe_result", "0100"),
        ("LABEL_BYPASS", "outcome", "ACCEPTED"),
        ("RECONSTRUCTED_103", "rf112", "REJECTED"),
    ],
)
def test_each_control_has_the_correct_disposition(group, field, value):
    panel = _rows("14795/panel.csv")
    next(r for r in panel if r["group"] == group)[field] = value
    with pytest.raises(AssertionError):
        _decisions(panel)


def test_mass_hash_and_historical_drift_are_checked():
    gold = _rows("14795/originals.csv")
    changed = _rows("14795/copies.csv")
    with pytest.raises(AssertionError):
        _population(gold[1:], changed)
    for broken in (
        {"after": "001"},
        {"working": "unsupported"},
        {"target_id": changed[1]["target_id"]},
    ):
        with pytest.raises(AssertionError):
            _population(gold, [dict(changed[0], **broken), *changed[1:]])
