"""Reconcile RF-109 decisions from pre-candidate evidence without the L2D builder."""

from __future__ import annotations

import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest
from tests.unit.iuphar_target_class.l2d_review_inputs import reviewed_l2d_input

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3]
_DATA = _ROOT / "reports/evidence"
_CONFIG = _ROOT / "configs/reference/iuphar"
_SOURCE = _DATA / "target-gold-v13"
_RUN = _DATA / "14804"
_OUT = _DATA / "14805"
_FLAGS = "ea412675049d2344bfe2490a8cdeb4905a3a83c39d641f5d47acb78601717532"  # pragma: allowlist secret


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _by_id(rows: list[dict[str, str]], size: int) -> dict[str, dict[str, str]]:
    indexed = {r["target_id"]: r for r in rows}
    if len(rows) != size or len(indexed) != size or "" in indexed:
        raise ValueError("incomplete or duplicate cohort")
    return indexed


def _reason(
    parent: str, form: str | None, expected_hash: str, flagged: bool, historic: bool
) -> str:
    if parent == "HOLD":
        return "RF102_PARENT_HOLD"
    if form is not None:
        raw = json.dumps([form], ensure_ascii=False).encode()
        if sha256(raw).hexdigest() != expected_hash:
            return "RF107_FORM_MISMATCH"
    if flagged:
        return "RF102_FLAGS"
    if historic:
        return "NO_L2D_REAUTHORIZATION"
    return "RF115_NOT_FROZEN"


def _expected() -> dict[str, dict[str, str]]:
    facts = _by_id(_rows(_DATA / "14782/decisions-979.csv"), 979)
    parents = _by_id(_rows(_SOURCE / "rf005a-independent.csv"), 685)
    forms = _by_id(_rows(_CONFIG / "rf107-transporter-ion-channel-decisions.csv"), 25)
    prior = _by_id(_rows(_DATA / "14812/eligibility.csv"), 979)
    replay = _by_id(_rows(_DATA / "14813/readback.csv"), 979)
    historical = json.loads((_DATA / "14812/summary.json").read_bytes())["l2c_replay"][
        "positive"
    ]
    flags = [
        f"{key}\t{flag}\n"
        for key in sorted(prior)
        for flag in prior[key]["rf102_flags"].split("|")
        if flag
    ]
    assert len(flags) == 792 and sha256("".join(flags).encode()).hexdigest() == _FLAGS
    assert facts.keys() == prior.keys() == replay.keys()
    assert {k for k, f in facts.items() if f["in_l2c"] == "1"} == historical.keys()
    assert (
        json.loads((_SOURCE / "rf115-inputs.json").read_bytes())["freeze"] == "BLOCKED"
    )
    result = {}
    for key, fact in facts.items():
        status = _reason(
            parents.get(key, {}).get("verdict", "OUTSIDE_685"),
            forms.get(key, {}).get("form"),
            fact["form_sha256"],
            bool(prior[key]["rf102_flags"]),
            key in historical,
        )
        assert (
            prior[key]["bound_decision_sha256"] == replay[key]["bound_decision_sha256"]
        )
        result[key] = {
            "target_id": key,
            "packet": "historic" if key in historical else fact["parent"],
            "decision_id": f"RF101:1.0.0:{key}",
            "reason": status,
            "l2d_admission": "DENIED",
            "activation": "EXCLUDED",
            "historical_l2c": historical.get(key, ""),
            "bound_decision_sha256": prior[key]["bound_decision_sha256"],
            "prior_sha256": replay[key]["prior_sha256"],
            "replay_sha256": replay[key]["replay_sha256"],
        }
    return result


def _differences(row: dict[str, str], expected: dict[str, str]) -> set[str]:
    return {k for k in row.keys() | expected.keys() if row.get(k) != expected.get(k)}


def test_recount_every_decision_and_reject_single_field_changes() -> None:
    expected = _expected()
    observed = _by_id(_rows(_RUN / "decisions.csv"), 979)
    ledger = _by_id(_rows(_OUT / "reconciliation.csv"), 979)
    cases = json.loads((_DATA / "14803/input-manifest.json").read_bytes())["cases"]
    assert len(cases) == 979
    assert (
        {r["target_id"] for r in cases}
        == expected.keys()
        == observed.keys()
        == ledger.keys()
    )
    attempts = 0
    for key, control in expected.items():
        row = observed[key]
        assert not _differences(row, control), key
        for field in control:
            mutant = {**row, field: row[field] + "x"}
            assert _differences(mutant, control) == {field}
            attempts += 1
        assert ledger[key] == {
            "target_id": key,
            "packet": control["packet"],
            "expected": control["reason"],
            "observed": row["reason"],
            "activation": row["activation"],
            "mutations_detected": str(len(control)),
        }
    assert attempts == 9790
    summary = json.loads((_RUN / "summary.json").read_bytes())
    passport = json.loads((_OUT / "passport.json").read_bytes())
    reasons = Counter(r["reason"] for r in expected.values())
    assert reasons == summary["counts"]["primary_reasons"] == passport["reasons"]
    assert (
        Counter(r["packet"] for r in expected.values()) == summary["counts"]["packets"]
    )
    assert passport["detected"] == attempts
    assert passport["accepted"] == passport["remaining_ids"] == 0
    assert passport["excluded"] == len(observed)


def test_unchanged_coverage_cannot_hide_a_swapped_decision() -> None:
    rows = _rows(_RUN / "decisions.csv")
    with pytest.raises(ValueError, match="cohort"):
        _by_id(rows[:-1] + rows[:1], 979)
    other = next(r for r in rows if r["reason"] != rows[0]["reason"])
    expected = _expected()
    for original, swapped in ((rows[0], other), (other, rows[0])):
        changed = {**original, "reason": swapped["reason"]}
        assert _differences(changed, expected[original["target_id"]]) == {"reason"}


def test_research_reconciliation_does_not_issue_a_release() -> None:
    passport = json.loads((_OUT / "passport.json").read_bytes())
    assert passport["issue"] == 14805 and passport["parent"] == 14624
    assert passport["inputs"].keys() == {
        "reports/evidence/14803/protocol.md",
        "reports/evidence/14803/input-manifest.json",
        "reports/evidence/14804/decisions.csv",
        "reports/evidence/14804/summary.json",
        "reports/evidence/14804/rf008-input.json",
        "reports/evidence/14812/eligibility.csv",
        "reports/evidence/14812/summary.json",
        "reports/evidence/14813/readback.csv",
        "reports/evidence/14814/passport.json",
        "reports/evidence/14782/decisions-979.csv",
        "reports/evidence/target-gold-v13/rf005a-independent.csv",
        "reports/evidence/target-gold-v13/rf115-inputs.json",
        "reports/evidence/14798/run.json",
        "reports/evidence/14801/run.json",
        "reports/evidence/14801/targets.csv",
        "reports/evidence/14801/expectations-6.csv",
        "configs/reference/iuphar/rf107-transporter-ion-channel-decisions.csv",
        "configs/reference/iuphar/v37-offline-l2d/profile-offline.template.json",
    }
    assert len(passport["parent_criteria"]) == 8
    for name, digest in passport["inputs"].items():
        assert _digest(reviewed_l2d_input(_DATA, _ROOT / name)) == digest, name
    assert _digest(_OUT / "reconciliation.csv") == passport["ledger_sha256"]
    original = json.loads((_DATA / "14812/summary.json").read_bytes())["delta"]
    assert original == passport["gold"] and original["version"] == 13
    run = json.loads((_RUN / "summary.json").read_bytes())
    rf008 = json.loads((_RUN / "rf008-input.json").read_bytes())
    template = _CONFIG / "v37-offline-l2d/profile-offline.template.json"
    assert (
        _digest(template)
        == rf008["profile_sha256"]
        == run["hashes"]["research_profile"]
    )
    assert _digest(_RUN / "decisions.csv") == rf008["decisions_sha256"]
    assert _digest(_RUN / "rf008-input.json") == run["hashes"]["rf008_input"]
    assert run["versions"] == passport["versions"]
    assert run["builds"] == 2
    assert run["hashes"]["release_with_receipt"] is None
    assert (
        json.loads(template.read_bytes())["acceptance"] is rf008["acceptance"] is None
    )
    assert run["writes"] == run["production_admitted"] == 0
    assert run["qualification"] == rf008["qualification"] == "NOT_RUN"
    assert passport["release"] == "NO_GO" and passport["new_receipt"] is None
    assert set(passport["open_dependencies"]) == {14617, 14618, 14635}
    assert (
        json.loads((_DATA / "14798/run.json").read_bytes())["new_rf008_receipt"] is None
    )
    assert json.loads((_DATA / "14801/run.json").read_bytes())["qualified"] is False


def test_rf110_reports_the_same_preservation_for_each_key() -> None:
    expected = _expected()
    full = _by_id(_rows(_DATA / "14801/targets.csv"), 10714)
    protected = _by_id(_rows(_DATA / "14801/expectations-6.csv"), 6)
    assert {
        k for k, r in full.items() if r["operation"] == "PRESERVE"
    } == expected.keys()
    for key, row in expected.items():
        other = full[key]
        assert other["gold"] == other["preserved"] == "True"
        assert other["admitted"] == "False" and other["reason"] == row["reason"]
        if row["historical_l2c"]:
            prior = protected[key]
            assert (
                row["historical_l2c"] == prior["observed_l2c"] == prior["expected_l2c"]
            )
            assert prior["archive_005"] == prior["l2d_research"]
            assert (
                prior["new_admission"] == "False" and prior["reason"] == row["reason"]
            )
    assert {
        key for key, row in expected.items() if row["historical_l2c"]
    } == protected.keys()
