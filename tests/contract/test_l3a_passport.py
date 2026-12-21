"""Reconcile the two RF-210 technical receipts without opening a release path."""

from __future__ import annotations

import json

import pytest

from tests.contract import test_l3a_qualification as qualification
from tests.contract import test_l3a_rollback as rollback

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

BASE = "bff04c17b34418af92acf31e9db494488d070332"
ROLLBACK_SHA = "19b1e73fa05be7a1e503ebc9f133d62a5987829a42c642549fa7879aff539ebd"
PASSPORT = qualification.ROOT / "14842/passport.json"


def _receipts():
    return rollback._source(), json.loads(
        qualification._verified(rollback.OUTPUT, ROLLBACK_SHA, lf=True)
    )


def _check_rehearsal(run):
    hashes = run["original_sha256"]
    if set(hashes) != set(rollback.PATHS) or len(run["checkpoints"]) != 3:
        raise ValueError("missing checkpoint or table")
    versions = dict.fromkeys(rollback.PATHS, 0)
    for count, point in zip((1, 3, 4), run["checkpoints"], strict=True):
        if point["writes_before_fault"] != count or point["before"] != versions:
            raise ValueError("unexpected fault boundary")
        for stage in ("interrupted", "restored"):
            for table in rollback.PATHS[:count]:
                versions[table] += 1
            if point[stage] != versions:
                raise ValueError("incomplete restore")
        if point["readback_sha256"] != hashes:
            raise ValueError("business hash mismatch")
    return hashes


def _passport(qualification_receipt, rehearsal):
    _, cases = qualification._cohort()
    expected = qualification._report(
        cases,
        qualification_receipt["coordinator_sha256"],
        qualification_receipt["fields_sha256"],
    )
    if qualification_receipt != expected or rehearsal != rollback._report(
        rehearsal["rollback"]
    ):
        raise ValueError("decision or receipt changed")
    hashes = _check_rehearsal(rehearsal["rollback"])
    return {
        "issue": 14842,
        "parent": 14657,
        "base": BASE,
        "version": "TC-RF-210-technical-v1",
        "outcome": "NO-GO",
        "receipts": {
            "14840": {
                "merge": "2a14d88d822677d4ad43f63b556c065ad47ca3bd",
                "sha256_lf": rollback.INPUT,
            },
            "14841": {"merge": BASE, "sha256_lf": ROLLBACK_SHA},
        },
        "profile": "historical 005",
        "inputs": expected["inputs"],
        "fields_sha256": expected["fields_sha256"],
        "case_results_sha256": expected["case_results_sha256"],
        "routes": expected["routes"],
        "reason": expected["reason"],
        "refused": expected["refused"],
        "unaccounted": expected["unaccounted"],
        "technical_rehearsal": {
            "result": "PASS",
            "tables": hashes,
            "rows_each": 29,
            "interrupted_after": [1, 3, 4],
        },
        "not_run": {
            "independent_scientific_review": "No released independent verdict for any of the 29 operations",
            "candidate_diff": "No qualified candidate or signed allowed transitions for Target and Composite",
            "RF-008": "No independent qualification receipt from #14626",
            "process_admission": "Missing accepted inputs and full runs from #14625 and #14627",
            "candidate_recovery": "No admitted candidate or complete configuration and four-table rollback",
        },
        "l2d": "NOT_ADMITTED",
        "operations": [],
        "applied": [],
        "qualification_runs": {"target": 0, "composite": 0},
        "release_sha256": None,
        "production_admitted": False,
        "handoff_to_14667": False,
    }


def test_technical_no_go():
    assert _passport(*_receipts()) == json.loads(PASSPORT.read_bytes())


@pytest.mark.parametrize(
    "change",
    [
        "grant",
        "case",
        "missing",
        "interrupted",
        "restored",
        "hash",
        "candidate",
        "operation",
        "run",
    ],
)
def test_reject_inconsistent_receipts(change):
    decision, rehearsal = _receipts()
    points = rehearsal["rollback"]["checkpoints"]
    if change == "grant":
        decision["production_admitted"] = True
    elif change == "case":
        rehearsal["case_results_sha256"] = "0" * 64
    elif change == "missing":
        points.pop()
    elif change in ("interrupted", "restored"):
        points[1][change][rollback.PATHS[2]] -= 1
    elif change == "hash":
        points[2]["readback_sha256"][rollback.PATHS[-1]] = "0" * 64
    elif change == "candidate":
        rehearsal["candidate_recovery"] = "PASS"
    elif change == "operation":
        decision["operations"].append("ANNOTATE_ACTIVITY")
    else:
        decision["qualification_runs"].append("rehearsal")
    with pytest.raises(ValueError):
        _passport(decision, rehearsal)
