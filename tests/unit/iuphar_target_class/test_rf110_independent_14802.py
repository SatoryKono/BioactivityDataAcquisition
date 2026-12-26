"""Independent checks for the RF-110 technical disposition, without a writer."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from tests.unit.iuphar_target_class.l2d_review_inputs import reviewed_l2d_input

pytestmark = pytest.mark.unit
EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence"
SOURCE = json.loads((EVIDENCE / "14800/input-manifest.json").read_bytes())
AUDIT = json.loads((EVIDENCE / "14802/audit.json").read_bytes())
LOCAL = {
    "valid_effective_subclasses": "plain",
    "valid_effective_subclasses_with_independent_accepted": "reference",
    "verify_candidate_decision": "prewrite",
    "valid_projected_effective_subclasses": "compact",
}
PHYSICAL = {
    f"{layer}_run_{attempt}_readback"
    for layer in ("target", "composite")
    for attempt in (1, 2)
}
CONTROLS = {"REDUCED_FIELDS", "EC_STRICT", "GENE_AMBIGUOUS"}


def _rows(file: str) -> list[dict[str, str]]:
    with (EVIDENCE / file).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _index(rows, key="target_id"):
    indexed = {row[key]: row for row in rows}
    assert len(indexed) == len(rows) and all(indexed)
    return indexed


def _digest(ids):
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(ids)).encode()
    ).hexdigest()


def _compare(before, after):
    """Check all protected elements even for HOLD and a nonempty label set."""
    left, right = _index(before), _index(after)
    assert left.keys() == right.keys()
    for key, original in left.items():
        other = right[key]
        assert original.keys() == other.keys()
        for field, value in original.items():
            if field == "labels":
                assert Counter(json.loads(value)) == Counter(json.loads(other[field]))
            else:
                assert value == other[field]


@pytest.mark.parametrize(
    "change",
    [
        {"accession": ""},
        {"taxon": "other"},
        {"direct": False},
        {"family_path": "new"},
        {"labels": '["a"]'},
        {"target_id": "substitution"},
        {"parent": "other"},
        {"evidence": "different"},
        {"delta": "other"},
    ],
)
def test_preservation_rejects_hidden_loss(change):
    row = {
        "target_id": "one",
        "accession": "x",
        "taxon": "taxon",
        "direct": True,
        "family_id": "fixed",
        "family_path": "old",
        "labels": '["a","b"]',
        "status": "HOLD",
        "parent": "p",
        "evidence": "ref",
        "delta": "table",
    }
    second = {**row, "target_id": "two"}
    baseline = [row, second]
    _compare(baseline, [second, {**row, "labels": '["b","a"]'}])
    for copy in ([{**row, **change}, second], [row, row], [row]):
        with pytest.raises(AssertionError):
            _compare(baseline, copy)


def test_no_go_and_artifact_bindings():
    assert AUDIT["issue"] == 14802 and AUDIT["parent"] == 14625
    assert AUDIT["decision"] == "NO-GO" and AUDIT["parent_ready"] is False
    assert AUDIT["scientific_acceptance"] is AUDIT["write_authorized"] is False
    assert AUDIT["release_admissions"] == AUDIT["rf112_reads"] == 0
    assert AUDIT["versions"] == SOURCE["versions"]
    assert len(AUDIT["criteria"]) == 8
    assert [item["id"] for item in AUDIT["criteria"]] == list(range(1, 9))
    assert all(
        c["status"] in {"PARTIAL", "BLOCKED", "TECHNICAL_ONLY"}
        and c["verified"]
        and c["remaining"]
        for c in AUDIT["criteria"]
    )
    required = {f"14801/{f.name}" for f in (EVIDENCE / "14801").glob("*.csv")}
    required.update(
        {
            "14800/protocol.md",
            "14800/input-manifest.json",
            "14801/run.json",
            "14782/scenario-paths-v4.csv",
            "14812/eligibility.csv",
            "14812/summary.json",
            "14802/verdicts.csv",
            "14804/summary.json",
            "14804/decisions.csv",
        }
    )
    assert set(AUDIT["sha256"]) == required
    for relative, expected in AUDIT["sha256"].items():
        path = reviewed_l2d_input(EVIDENCE, EVIDENCE / relative)
        data = path.read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(data).hexdigest() == expected, relative
    parent_run = json.loads((EVIDENCE / "14801/run.json").read_bytes())
    assert parent_run["decision"] == "NO-GO" and parent_run["l2d"] == "NOT_RUN"
    assert not parent_run["qualified"] and not parent_run["release_authorized"]
    assert set(AUDIT["blocked_by"]) == set(parent_run["blockers"])


def test_named_dispositions_and_universe():
    panel = _index(SOURCE["cases"], "case_id")
    records = _index(_rows("14801/scenarios.csv"), "case_id")
    outside = _index(_rows("14801/external.csv"))
    judgments = _index(_rows("14802/verdicts.csv"), "case_id")
    assert records.keys() == panel.keys() and len(records) == 1150
    assert len(outside) == 100
    assert judgments.keys() == panel.keys() | {f"EXTERNAL-{x}" for x in outside}
    keys = {x["target_id"] for x in records.values()}
    assert (len(keys), len(keys | outside.keys())) == (1108, 1207)
    original = {
        r["target_id"] for r in records.values() if r["group"] != "RECONSTRUCTED_103"
    }
    assert len(original) == 1005
    assert keys & outside.keys() == {"CHEMBL2216746"}
    assert Counter(x["group"] for x in records.values()) == {
        "GENE_AMBIGUOUS": 17,
        "EC_STRICT": 9,
        "REDUCED_FIELDS": 6,
        "IDENTITY": 42,
        "LABEL_BYPASS": 90,
        "RECONSTRUCTED_103": 103,
        "LABEL_DENIED": 883,
    }
    gold = set(SOURCE["gold_ids"]["ids"])
    assert len(keys - gold) == 10
    assert Counter(x["decision"] for x in judgments.values()) == {
        "REJECTED_COPY": 1118,
        "VALID_ORIGINAL": 32,
        "EXTERNAL_UNCHANGED": 100,
    }
    for case_id, case in panel.items():
        row, verdict = records[case_id], judgments[case_id]
        assert all(case[k] == row[k] for k in ("target_id", "group", "expected"))
        assert (
            row["target_id"] == verdict["target_id"]
            and row["group"] == verdict["group"]
        )
        assert row["layer"] == ("Gold" if row["target_id"] in gold else "Silver")
        positive = case["group"] in CONTROLS
        assert verdict["decision"] == (
            "VALID_ORIGINAL" if positive else "REJECTED_COPY"
        )
        assert verdict["l2d"] == row["l2d"] == "NOT_RUN"
        expected_reasons = {
            "GENE_AMBIGUOUS": "no_gene_inference",
            "REDUCED_FIELDS": "bound_projection_matches",
            "EC_STRICT": "source_replay_matches",
            "IDENTITY": f"changed_{row['mutation']}",
            "RECONSTRUCTED_103": "synthetic_unbound_Hydrolase",
        }
        if case["group"] in expected_reasons:
            assert verdict["reason"] == expected_reasons[case["group"]]
        else:
            assert case["group"] in {"LABEL_BYPASS", "LABEL_DENIED"}
            assert (
                verdict["reason"]
                == {
                    "remove_support": "evidence_removed",
                    "unbound_label_only": "unsupported_label",
                }[row["mutation"]]
            )
        assert (row["original"] == row["copy"]) == positive
        assert all(
            row["original_" + f] == "True" and row[f] == str(positive)
            for f in LOCAL.values()
        )
        if row["mutation"] == "remove_support":
            assert row["labels"] == row["copy_labels"]
        if row["mutation"] == "unbound_label_only":
            assert set(json.loads(row["labels"])) != set(json.loads(row["copy_labels"]))
    for key, x in outside.items():
        v = judgments[f"EXTERNAL-{key}"]
        assert v["target_id"] == key and v["decision"] == "EXTERNAL_UNCHANGED"
        assert key in SOURCE["external_controls"][x["control"]]["ids"]
        assert v["reason"] == x["control"] and v["l2d"] == "NOT_RUN"
        assert x["original"] == x["observed"] and x["anchor_label_added"] == "False"
        assert all(x[k] == "True" for k in LOCAL.values())


def _check_paths(rows):
    panel = _index(_rows("14801/scenarios.csv"), "case_id")
    required = {
        k
        for k, x in panel.items()
        if x["group"] in {"LABEL_BYPASS", "RECONSTRUCTED_103"}
    }
    assert len(required) == 193
    source = _rows("14782/scenario-paths-v4.csv")
    keys = {(k, path) for k in required for path in set(LOCAL) | PHYSICAL}
    assert keys == {(x["scenario_id"], x["path"]) for x in source}
    assert len(rows) == len(source) == len(keys)
    for row in rows:
        key, path = row["case_id"], row["path"]
        assert (key, path) in keys
        keys.remove((key, path))
        target = panel[key]
        assert row["target_id"] == target["target_id"] and row["qualified"] == "False"
        if path in PHYSICAL:
            assert row["result"] == "NOT_RUN_RF112"
            assert row["mutation"] == row["original"] == row["copy"] == ""
        else:
            assert row["result"] == "REJECTED" and row["mutation"] == target["mutation"]
            assert row["original"] == target["original_" + LOCAL[path]] == "True"
            assert row["copy"] == target[LOCAL[path]] == "False"
    assert not keys


def test_all_paths_distinguish_a_denial_from_a_missing_readback():
    rows = _rows("14801/paths-193.csv")
    _check_paths(rows)
    physical = next(r for r in rows if r["path"] in PHYSICAL)
    for corrupt in (
        [r for r in rows if r["scope"] != "SYNTHETIC_TECHNICAL_ONLY"],
        [*rows[:-1], rows[0]],
        [{**r, "result": "REJECTED"} if r is physical else r for r in rows],
    ):
        with pytest.raises(AssertionError):
            _check_paths(corrupt)


def test_archive_coverage_and_preservation():
    silver = _index(_rows("14801/targets.csv"))
    gold = {k for k, x in silver.items() if x["gold"] == "True"}
    assert len(silver) == 10714 and _digest(silver) == SOURCE["silver_keys_sha256"]
    assert len(gold) == 9142 and gold == set(SOURCE["gold_ids"]["ids"])
    appendix = set(SOURCE["appendix_A"]["keys"])
    eligibility = _index(_rows("14812/eligibility.csv"))
    assert len(appendix) == 254 and appendix <= gold
    assert len(eligibility) == 979 and eligibility.keys() <= gold
    assert not appendix.intersection(eligibility)
    for k, x in silver.items():
        assert x["silver_005"] == x["silver_l2c"] == "True"
        if k in gold:
            assert x["gold_005"] == x["gold_l2c"] == x["preserved"] == "True"
            assert x["admitted"] == "False"
            if k in eligibility:
                assert x["operation"] == "PRESERVE"
                assert eligibility[k]["l2d_admission"] == "DENIED"
                assert x["reason"] == eligibility[k]["reason"]
            else:
                assert x["operation"] == "OUTSIDE"
        else:
            assert x["operation"] == "SILVER_ONLY"
            assert all(
                not x[f] for f in ("gold_005", "gold_l2c", "preserved", "admitted")
            )
    losses = _index(_rows("14801/losses-16.csv"))
    assert losses.keys() == SOURCE["historical_losses_silver"].keys()
    assert losses.keys() & gold == set(SOURCE["historical_losses_gold"])
    parents = _index(_rows("14801/parents-721.csv"))
    filled = set(SOURCE["operational_class_fills"]["ids"])
    replaced = set(SOURCE["operational_class_replacements"]["ids"])
    assert parents.keys() == filled | replaced and not filled & replaced
    assert {k for k, x in parents.items() if x["class_delta"] == "FILL"} == filled
    assert (len(filled), len(replaced)) == (690, 31)
    for key in replaced:
        assert parents[key]["class_delta"] == "RF006_CHANGE"
        assert parents[key]["ref"].endswith(f"#{key}")
    history = _index(_rows("14801/expectations-6.csv"))
    assert history.keys() == {
        k for k, x in silver.items() if x["external_pin"] == "True"
    }
    assert (
        len(history) == 6
        and sum(x["parent_state"] == "HOLD" for x in history.values()) == 4
    )
    for key, x in history.items():
        assert x["observed_l2c"] == x["expected_l2c"]
        assert x["archive_005"] == x["l2d_research"] and x["new_admission"] == "False"
        assert x["reason"] == eligibility[key]["reason"]


def test_local_coverage_is_not_credited():
    archived = {"active": 5524, "control": 5525, "joint1": 5531}
    generic = {
        "Other protein targets",
        "Unresolved enzyme subclass",
        "Unresolved transporter subclass",
    }
    rows = _rows("14801/transitions.csv")
    for profile, baseline in archived.items():
        selected = [x for x in rows if x["profile"] == profile]
        assert sum(int(x["count"]) for x in selected) == 9142
        assert all(x["previous_parent"] == x["current_parent"] for x in selected)
        for field, total in (
            ("previous_labels", baseline),
            ("current_labels", baseline + 25),
        ):
            assert (
                sum(
                    int(x["count"])
                    for x in selected
                    if set(json.loads(x[field])) - generic
                )
                == total
            )
    changes = _index(_rows("14801/rf107-25.csv"))
    assert len(changes) == 25 and all(
        x["gain_admitted"] == "0" for x in changes.values()
    )
    probes = _rows("14801/ec-negatives.csv")
    assert len(probes) == len({(x["schema"], x["case"]) for x in probes}) == 84
    assert Counter(x["bound"] for x in probes) == {"True": 6, "False": 78}
    assert all(x["bound"] == str(x["case"] == "control") for x in probes)
    synthetic = _index(_rows("14801/ec-synthetic.csv"), "test")
    assert {k for k, x in synthetic.items() if x["gold_schema"] == "True"} == {
        "unchanged",
        "forged_hash",
    }


def test_research_build_still_denies_all_979_decisions():
    summary = json.loads((EVIDENCE / "14804/summary.json").read_bytes())
    research = _index(_rows("14804/decisions.csv"))
    registry = _index(_rows("14812/eligibility.csv"))
    assert summary["versions"] == AUDIT["versions"]
    assert summary["hashes"]["release_with_receipt"] is None
    assert summary["accepted"] == summary["writes"] == 0
    assert len(research) == 979 and research.keys() == registry.keys()
    for key, row in research.items():
        assert row["activation"] == "EXCLUDED" and row["l2d_admission"] == "DENIED"
        for field in (
            "decision_id",
            "bound_decision_sha256",
            "reason",
            "l2d_admission",
        ):
            assert row[field] == registry[key][field], (key, field)
