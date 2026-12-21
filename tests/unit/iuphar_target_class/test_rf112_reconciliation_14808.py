"""Reconcile RF-112 with historical sources without importing the 14807 checks."""

from __future__ import annotations

import csv
import json
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
EV = Path(__file__).resolve().parents[3] / "reports/evidence"
REPORT = EV / "14808"
PROBES = EV / "14807"
BLOCKED = "NOT_RUN_RF112"
REASON = "NO_RF008_OR_WRITER_ADMISSION"


def _read(path):
    return json.loads(path.read_bytes())


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as s:
        return list(csv.DictReader(s))


def _digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _index(data, *fields):
    result = {tuple(x[f] for f in fields): x for x in data}
    assert len(result) == len(data) and all(all(key) for key in result)
    return result


PLAN = _read(EV / "14806/input-manifest.json")
RUN = _read(PROBES / "run.json")
PASSPORT = _read(REPORT / "passport.json")


def _expected():
    result = {}
    for p in PLAN["plans"]:
        process = p["process"]
        order = p["ordinal"]
        attempt = p["attempt_id"]
        assert attempt == f"rf112-v1-{process}-{order}"
        layer = {"workflow": "target", "composite": "composite"}[process]
        result[f"{layer}_run_{order}_readback"] = attempt
    assert len(result) == len(PLAN["plans"]) == 4
    return result


def _matrix(data):
    routes = _expected()
    cases = _index(
        [r for r in _rows(EV / "14796/verdicts.csv") if r["rf112"] == "NOT_RUN"],
        "case_id",
        "target_id",
    )
    upstream = _index(
        [r for r in _rows(EV / "14801/paths-193.csv") if r["path"] in routes],
        "case_id",
        "target_id",
        "path",
    )
    assert len(cases) == 193 and len(upstream) == 772
    actual = _index(data, "scenario", "target_id", "path")
    assert set(actual) == set(upstream) == {(s, k, p) for s, k in cases for p in routes}
    output = []
    for (scenario, key), entry in sorted(cases.items()):
        group = entry["group"]
        cohort = {
            "LABEL_BYPASS": "LABEL_BYPASS_90",
            "RECONSTRUCTED_103": "RECONSTRUCTED_103",
        }[group]
        decision = {
            "scenario": scenario,
            "target_id": key,
            "cohort": cohort,
            "reason": REASON,
        }
        for path, attempt in routes.items():
            ref = upstream[scenario, key, path]
            r = actual[scenario, key, path]
            assert r["cohort"] == cohort and r["attempt"] == attempt
            assert r["reason"] == REASON and r["allowed"] == "False"
            assert (
                not ref["copy"] and not ref["original"] and ref["qualified"] == "False"
            )
            assert r["status"] == ref["result"] == BLOCKED
            decision[attempt] = r["status"]
        output.append(decision)
    assert Counter(r["cohort"] for r in output) == {
        "LABEL_BYPASS_90": 90,
        "RECONSTRUCTED_103": 103,
    }
    return output


def _check_admission(report):
    candidate = _read(EV / "14804/rf008-input.json")
    policy = EV.parents[1] / "configs/reference/iuphar/operational-admission.json"
    assert candidate["acceptance"] is None
    assert (
        report["candidate"] == candidate["profile_sha256"] != report["control_profile"]
    )
    assert report["policy"] == _digest(policy)
    assert report["control_profile"] == _read(policy)["profile_sha256"]
    assert report["control_status"] == "GO" and report["production"] == "NOT_ENABLED"
    assert report["plans"] == PLAN["plans"]
    attempts = report["isolated_qualification"]
    assert set(attempts) == set(_expected().values())
    for item in PLAN["plans"]:
        x = attempts[item["attempt_id"]]
        assert x["planned_process"] == item["process"]
        assert x["execution"] == "NOT_RUN" and x["writer_invoked"] is False
        assert x["attempt_empty"] is True
        assert len(x["checks"]) == 2
        assert {check["candidate"]["pipeline"] for check in x["checks"]} == {
            "chembl_target",
            "composite_target",
        }
        for check in x["checks"]:
            positive = check["control"]
            negative = check["candidate"]
            assert positive["pipeline"] == negative["pipeline"]
            assert positive["admitted"] is True and positive["error"] is None
            assert negative["admitted"] is False
            assert (
                negative["error"]
                == "Target qualification requires a verified IUPHAR profile receipt"
            )


def test_no_readback_or_promotion():
    assert _matrix(_rows(PROBES / "readbacks.csv")) == _rows(REPORT / "decisions.csv")
    _check_admission(RUN["admission"])
    assert PASSPORT["paths"] == _expected()
    assert (
        RUN["workflow_invocations"]
        == RUN["composite_invocations"]
        == RUN["readbacks_completed"]
        == 0
    )
    assert RUN["delta_versions"] == [] and RUN["production_authorized"] is False
    assert PASSPORT["decision"] == RUN["decision"] == "BLOCKED"
    assert PASSPORT["parent_ready"] is PASSPORT["release_authorized"] is False
    assert PASSPORT["selected_tables"] == []
    assert PASSPORT["physical_checks"] == {"completed": 0, "not_run": 772}
    assert PASSPORT["external_check"]["no_receipts_control"] == {
        "mode": "observation",
        "status": "unavailable",
        "scope": "target_baseline",
        "reason": "source_missing",
        "schema_version": "bioetl_target_classification_changes_v1",
        "baseline_promoted": False,
    }


def test_source_boundaries_and_coverage():
    sources = PASSPORT["sha256"]
    assert set(sources) == {
        *RUN["inputs"],
        "14792/population.csv",
        "14814/readback.csv",
        "14807/run.json",
        "14808/decisions.csv",
        *("14807/" + k for k in RUN["sha256"]),
    }
    assert all(_digest(EV / name) == value for name, value in sources.items())
    rows = _index(_rows(PROBES / "targets.csv"), "target_id")
    historical = _index(_rows(EV / "14814/readback.csv"), "target_id")
    ec = _index(_rows(EV / "14792/population.csv"), "target_id")
    registry = _index(_rows(EV / "14804/decisions.csv"), "target_id")
    assert set(rows) == set(historical) and len(rows) == 11055
    assert set(registry) == {k for k, r in rows.items() if r["registry"] == "1"}
    assert len(registry) == 979 and all(
        r["l2d_admission"] == "DENIED" for r in registry.values()
    )
    assert {
        k for k, r in rows.items() if r["history"] != "quarantine:INVALID_DATA"
    } == set(ec)
    gold = {k for k, r in ec.items() if r["layers"] == "Silver+Gold"}
    assert len(ec) == 10714 and len(gold) == 9142
    assert (
        gold
        == {k for k, r in historical.items() if r["target_stage"] == "gold"}
        == {k for k, r in rows.items() if r["history"] == "GOLD"}
    )
    check = PASSPORT["external_check"]
    assert check["targets"] == len(rows) and check["source_responses"] == 245
    assert check["composite_batches"] == len(_rows(PROBES / "batches.csv")) == 197
    assert check["planned"] == len(_expected())
    for layer in ("silver", "gold"):
        ref = PLAN["versions"][layer]
        assert check["archives"][layer] == {
            "delta_id": ref["delta_id"],
            "version": ref["version"],
            "count": ref["rows"],
        }
    requests = _read(PROBES / "requests.json")
    assert len(requests) == 5
    assert check["coverage"] == {
        name: {result: len(keys) for result, keys in groups.items() if keys}
        for name, groups in requests.items()
    }
    assert all(r["decision"] == "NO_RECEIPT" for r in rows.values())


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "other"),
        ("scenario", "other"),
        ("path", "shadow"),
        ("attempt", "other"),
        ("status", "PASS"),
        ("reason", ""),
        ("allowed", "True"),
        ("cohort", "other"),
    ],
)
def test_reject_invented_readback(field, value):
    data = _rows(PROBES / "readbacks.csv")
    data[0][field] = value
    with pytest.raises(AssertionError):
        _matrix(data)


def test_reject_missing_and_replaced_case():
    data = _rows(PROBES / "readbacks.csv")
    for altered in (data[1:], [*data[1:], data[1]]):
        with pytest.raises(AssertionError):
            _matrix(altered)


@pytest.mark.parametrize(
    "field,value",
    [
        ("writer_invoked", True),
        ("attempt_empty", False),
        ("execution", "PASS"),
        ("checks", []),
    ],
)
def test_reject_misreported_attempt(field, value):
    report = deepcopy(RUN["admission"])
    report["isolated_qualification"][PLAN["plans"][0]["attempt_id"]][field] = value
    with pytest.raises(AssertionError):
        _check_admission(report)
