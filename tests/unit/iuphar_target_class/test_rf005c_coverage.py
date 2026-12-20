"""Reconcile the public RF-005c decisions without requiring local Delta files."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence/target-gold-v13"
REPORT = json.loads((EVIDENCE / "rf005c-coverage.json").read_bytes())
GAP = REPORT["remaining"]
STEPS = {step["iteration"]: step for step in REPORT["timeline"]}


def _digest(filename: str) -> str:
    raw = (EVIDENCE / filename).read_bytes()
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def _ids_digest(ids: set[str]) -> str:
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(ids)).encode()
    ).hexdigest()


def _keyed(filename: str) -> dict[str, dict[str, str]]:
    with (EVIDENCE / filename).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    result = {row["target_id"]: row for row in rows}
    assert len(rows) == len(result)
    return result


def test_residuals_cover_each_review_once() -> None:
    assert _digest(GAP["file"]) == GAP["sha256"]
    rows = _keyed(GAP["file"])
    assert len(rows) == 3617
    assert _ids_digest(set(rows)) == GAP["ids_sha256"]
    assert len(REPORT["packets"]) == 13
    seen: set[str] = set()
    for code, packet in REPORT["packets"].items():
        manifest = f"{code}-review.json"
        assert _digest(manifest) == packet["source_manifest_sha256"]
        source = json.loads((EVIDENCE / manifest).read_bytes())
        assert (
            _digest(source["ledger"])
            == packet["ledger_sha256"]
            == source["ledger_sha256"]
        )
        members = set(_keyed(source["ledger"]))
        assert members == {key for key, row in rows.items() if row["packet"] == code}
        assert (
            _ids_digest(members)
            == source["sorted_target_id_lf_sha256"]
            == packet["ids_sha256"]
        )
        assert not seen.intersection(members)
        assert len(members) == packet["n"] == packet["missing"]
        assert packet["accepted_gain"] == packet["regressions"] == 0
        seen.update(members)
    assert seen == set(rows)


def test_reasons_are_traceable_and_respect_scope_holds() -> None:
    rows = _keyed(GAP["file"])
    holds = json.loads((EVIDENCE / "rf002e-review.json").read_bytes())["audit"][
        "prior_candidate_holds"
    ]
    assert set(holds["targets"]) == {
        i for i, r in rows.items() if r["decision"] == "HOLD_SCOPE_RF002E"
    }
    for packet in REPORT["packets"].values():
        for key, original in _keyed(packet["ledger"]).items():
            row = rows[key]
            reason = (
                original.get("limitation")
                or original.get("limitations")
                or original.get("dependency")
            )
            if key in holds["targets"]:
                reason = holds["reason"]
                assert not row["proposed_only"]
                assert row["outcome"] == "HOLD"
            else:
                assert row["decision"] == (
                    original.get("ai_review") or original["decision"]
                )
            assert (
                reason and " ".join(reason.split()) == GAP["reasons"][row["reason_id"]]
            )
    assert Counter(r["outcome"] for r in rows.values()) == REPORT["totals"]["outcomes"]
    assert Counter(r["gold_tier"] for r in rows.values()) == {
        "empty": 2867,
        "generic": 272,
        "unresolved": 478,
    }


def test_proposals_and_approved_pairs_do_not_fill_delta() -> None:
    rows = _keyed(GAP["file"])
    proposed = {i for i, r in rows.items() if r["proposed_only"]}
    owners = _keyed("rf005a-user22.csv")
    reviewed = {i for i, r in owners.items() if r["in_l2c"] == "1"}
    assert len(proposed) == 594
    assert _ids_digest(proposed) == GAP["proposal_ids_sha256"]
    assert len(reviewed) == 6
    assert (
        proposed.intersection(owners) == reviewed == set(STEPS["L2C"]["new_specific"])
    )
    assert reviewed == {i for i, r in rows.items() if r["outcome"] == "RESEARCH_ONLY"}
    assert proposed - reviewed == {
        i for i, r in rows.items() if r["outcome"] == "PROPOSAL_PENDING"
    }
    assert {i for i, r in rows.items() if r["owner_parent_conflict"] == "1"} == {
        i for i, r in owners.items() if r["class_delta"] == "CONFLICT"
    }
    a, b = (set(STEPS[profile]["new_specific"]) for profile in ("L2A", "L2B"))
    assert a.isdisjoint(b) and a | b == reviewed
    assert REPORT["totals"]["accepted_gain"] == REPORT["production_writes"] == 0


def test_readback_and_exact_integer_boundary() -> None:
    for filename, digest in REPORT["inputs_sha256"].items():
        assert _digest(filename) == digest
    proof = json.loads((EVIDENCE / "rf005b-qualification.json").read_bytes())
    baseline = proof["baseline"]
    n = baseline["denominator"]
    assert n == 9142
    assert len(proof["full_runs"]["recovery"]) == 2
    for number, run in enumerate(proof["full_runs"]["recovery"], 1):
        step = STEPS[f"recovery_{number}"]
        assert step["source"] == "DELTA"
        assert step["readback"]["gold"] == run["gold"]
        assert run["gold"]["target_hash"] == baseline["sorted_target_id_lf_sha256"]
        assert run["gold"]["current"] == n
        assert step["counts"] == baseline["effective_subclasses"]
        assert step["remaining_sha256"] == GAP["ids_sha256"]
        assert not step["semantic_diff"]
    bound = REPORT["threshold"]
    assert 10 * (bound["minimum"] - 1) < 9 * n <= 10 * bound["minimum"]
    assert bound["needed"] == bound["minimum"] - REPORT["totals"]["current"] == 2703
    assert not bound["met"] and REPORT["status"] == "BLOCKED"
    assert REPORT["production"] == proof["decision"] == "NO-GO"
    assert REPORT["writer_checks"] == proof["writers"]["matrix"]
    assert not REPORT["cutover"]


@pytest.mark.parametrize("name", sorted(STEPS))
def test_transitions_preserve_parents_and_specific_subclasses(name: str) -> None:
    step = STEPS[name]
    changes = 0
    assert sum(pair["n"] for pair in step["transitions"]) == 9142
    for pair in step["transitions"]:
        assert pair["parent_from"] == pair["parent_to"]
        if pair["labels_from"] != pair["labels_to"]:
            assert step["source"] == "PROJECTION"
            assert all(
                label.startswith("Unresolved") or label == "Other protein targets"
                for label in pair["labels_from"]
            )
            assert pair["labels_to"]
            changes += pair["n"]
    assert changes == len(step["new_specific"]) == step["specific"] - 5525
    assert not step["lost_specific"] and not step["changed_specific"]
    assert not step["changed_conflicts"]
    assert (
        sum(group["current"] for group in step["by_parent"].values())
        == step["specific"]
    )
    assert (
        sum(group["missing"] for group in step["by_parent"].values()) == step["other"]
    )
    assert not step["threshold_met"]


def test_screen_intersections_are_diagnostic() -> None:
    screens = REPORT["screens"]
    assert len(screens) == 12
    for name, group in screens.items():
        assert group["gap_alone"] + group["in_other_screens"] == group["missing"]
        assert group["accepted_by_screen"] == 0
        assert group["gap_intersection"][name] == group["missing"]
        assert group["gap_intersection"].keys() == screens.keys()
        for other, count in group["gap_intersection"].items():
            assert count == screens[other]["gap_intersection"][name]
            assert 0 <= count <= group["missing"]


def test_rf003b_donor_audit_keeps_recipient_coverage_unchanged() -> None:
    from bioetl.infrastructure.audit.orthology_donor_audit import build_report

    report = build_report()
    assert report["balances"]["pairs"] == 380
    assert report["balances"]["donors"] == 251
    assert report["balances"]["recipients"] == 150
    assert report["balances"]["coverage_delta"] == 0
    assert report["balances"]["transfer_allowed"] == 0
    assert report["accuracy"]["status"] == "NOT_VERIFIABLE"
