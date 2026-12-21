"""Final unique concrete-subclass count and cohort regression for #14901."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PACKAGE = EVIDENCE / "14901"
PASSPORT = json.loads((PACKAGE / "count.json").read_bytes())
ROLES = {
    "Regulatory enzyme subunit",
    "Enzyme inhibitor",
    "Enzyme cofactor",
    "Enzyme-associated protein",
}


def _digest(path: Path) -> str:
    payload = path.read_bytes().replace(b"\r\n", b"\n")
    hasher = hashlib.sha256()
    hasher.update(payload)
    return hasher.hexdigest()


def _ids_digest(ids: set[str] | list[str]) -> str:
    ordered = sorted(ids)
    blob = "\n".join(ordered)
    if ordered:
        blob += "\n"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _keyed(path: Path) -> dict[str, dict[str, str]]:
    keyed: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            target_id = row["target_id"]
            assert target_id not in keyed
            keyed[target_id] = row
    return keyed


def _gold_ids() -> set[str]:
    rows = _keyed(EVIDENCE / "14801/targets.csv")
    gold = {tid for tid, row in rows.items() if row["gold"] == "True"}
    assert all(rows[tid]["admitted"] == "False" for tid in gold)
    return gold


def _threshold_met(n_concrete: int, denominator: int = 9142) -> bool:
    return 10 * n_concrete >= 9 * denominator


def _verify(
    gold: set[str],
    remain: dict[str, dict[str, str]],
    ledger: dict[str, dict[str, str]],
    readback: dict[str, dict[str, str]],
) -> None:
    specific = gold - set(remain)
    cohort = set(PASSPORT["cohort"])
    refused = {row["target_id"]: row for row in PASSPORT["refused"]}
    union = json.loads((EVIDENCE / "14899/method-union.json").read_bytes())
    prior = json.loads((EVIDENCE / "14900/classification.json").read_bytes())
    coverage = json.loads(
        (EVIDENCE / "target-gold-v13/rf005c-coverage.json").read_bytes()
    )
    provenance = json.loads(
        (
            ROOT / "configs/reference/iuphar/v37-subclass-review-provenance.json"
        ).read_bytes()
    )
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")

    assert PASSPORT["accepted"] == []
    assert PASSPORT["accepted_count"] == 0
    assert PASSPORT["gain"] == PASSPORT["losses"] == PASSPORT["production_writes"] == 0
    assert len(gold) == 9142
    assert _ids_digest(gold) == PASSPORT["gold"]["sorted_target_id_lf_sha256"]
    assert set(remain) <= gold
    assert len(remain) == 3617
    assert _ids_digest(set(remain)) == PASSPORT["remainder"]["ids_sha256"]
    assert len(specific) == 5525
    assert _ids_digest(specific) == PASSPORT["gold"]["specific_ids_sha256"]
    assert specific.isdisjoint(remain)
    assert specific | set(remain) == gold
    assert PASSPORT["count"]["n_concrete"] == len(specific)
    assert PASSPORT["count"]["missing_concrete"] == len(remain)
    assert PASSPORT["count"]["needed"] == 8228 - len(specific) == 2703
    assert PASSPORT["count"]["observed_numerator"] == 10 * len(specific)
    assert PASSPORT["count"]["required_numerator"] == 9 * 9142
    assert PASSPORT["count"]["met"] is False
    assert not _threshold_met(len(specific))
    assert _threshold_met(8228)
    assert not _threshold_met(8227)

    l2c = set(
        next(
            step["new_specific"]
            for step in coverage["timeline"]
            if step["iteration"] == "L2C"
        )
    )
    assert l2c == set(PASSPORT["l2c"]["ids"])
    assert l2c <= set(remain)
    assert l2c.isdisjoint(specific)

    role_rows = [row for row in provenance["reviews"] if row.get("subclass") in ROLES]
    role_ids = {row["target_id"] for row in role_rows}
    assert role_ids == set(PASSPORT["role_only_control"]["ids"])
    assert len(role_ids) == 9
    assert role_ids <= specific
    assert PASSPORT["role_only_control"]["n_if_excluded"] == len(specific) - 9 == 5516
    assert not _threshold_met(5516)

    assert union["summary"]["added"] == union["summary"]["losses"] == 0
    assert prior["accepted"] == []
    assert prior["gain"] == 0
    assert cohort == set(readback) == set(ledger) == set(refused)
    assert len(cohort) == 83
    assert _ids_digest(cohort) == PASSPORT["cohort_ids_sha256"]
    assert cohort <= set(remain)
    assert (
        _ids_digest(set(remain) - cohort)
        == PASSPORT["remainder"]["outside_cohort_ids_sha256"]
    )
    for tid in cohort:
        gap = remain[tid]
        row = ledger[tid]
        source = readback[tid]
        assert source["decision"] == "REFUSED"
        assert source["applied"] == "false"
        assert source["gain"] == "0"
        assert row["decision"] == "REFUSED"
        assert row["regression"] == "UNCHANGED"
        assert row["applied"] == "false"
        assert row["gain"] == "0"
        assert row["parent"] == gap["parent"] == source["effective_class"]
        assert row["gold_tier"] == gap["gold_tier"] == source["gold_tier"]
        assert row["effective_subclasses"] == source["effective_subclasses"]
        assert row["prior_reason"] == source["reason"] == refused[tid]["reason"]
        assert row["composite_result"] == source["composite_result"]
        assert f"`{tid}`" in readme
        assert tid not in specific
    assert PASSPORT["regression"] == {
        "gained": 0,
        "lost": 0,
        "replaced": 0,
        "unchanged": 83,
    }
    assert PASSPORT["refused_count"] == 83
    if "CHEMBL5291533" in ledger:
        assert ledger["CHEMBL5291533"]["composite_result"] == "SUBCLASS_DRIFT"
        assert "REPLAY_SLC_NOT_ADMITTED" in ledger["CHEMBL5291533"]["prior_reason"]


def test_inputs_and_outputs_keep_pinned_hashes() -> None:
    for name, digest in PASSPORT["inputs_sha256"].items():
        assert _digest(ROOT / name) == digest
    for name, digest in PASSPORT["outputs_sha256"].items():
        assert _digest(ROOT / name) == digest
    assert PASSPORT["gold"]["delta_id"] == "1ae0e175-045e-418f-b537-e6623be4aabb"
    assert PASSPORT["silver"]["delta_id"] == "74b18345-f598-419c-8141-e64b8d434076"
    assert PASSPORT["gold"]["version"] == 13
    assert PASSPORT["silver"]["version"] == 24


def test_final_count_and_cohort_regression() -> None:
    _verify(
        _gold_ids(),
        _keyed(EVIDENCE / "target-gold-v13/rf005c-remaining.csv"),
        _keyed(PACKAGE / "regression.csv"),
        _keyed(EVIDENCE / "14900/readback.csv"),
    )


@pytest.mark.parametrize(
    "mutate",
    [
        "swap_ids",
        "drop_remain",
        "duplicate_gold",
        "count_l2c",
        "apply_proposal",
        "admit_without_grant",
        "threshold_8227",
        "generic_as_specific",
        "remainder_hash",
    ],
)
def test_negative_cases_are_rejected(mutate: str) -> None:
    gold = _gold_ids()
    remain = _keyed(EVIDENCE / "target-gold-v13/rf005c-remaining.csv")
    ledger = _keyed(PACKAGE / "regression.csv")
    readback = _keyed(EVIDENCE / "14900/readback.csv")
    if mutate == "swap_ids":
        left, right = "CHEMBL1075029", "CHEMBL5291533"
        ledger[left], ledger[right] = (
            dict(ledger[right], target_id=left),
            dict(ledger[left], target_id=right),
        )
    elif mutate == "drop_remain":
        remain.pop("CHEMBL1075053")
    elif mutate == "duplicate_gold":
        gold = set(gold)
        assert len(gold) == 9142
        gold.add("CHEMBL1075029")
        gold.remove("CHEMBL1950")
    elif mutate == "count_l2c":
        remain.pop("CHEMBL5045")
    elif mutate == "apply_proposal":
        ledger["CHEMBL5291533"] = dict(
            ledger["CHEMBL5291533"],
            effective_subclasses='["SLC"]',
            decision="ACCEPTED",
            applied="true",
            gain="1",
            regression="GAINED",
        )
    elif mutate == "admit_without_grant":
        ledger["CHEMBL1075029"] = dict(
            ledger["CHEMBL1075029"], decision="ACCEPTED", applied="true"
        )
    elif mutate == "threshold_8227":
        specific = gold - set(remain)
        assert not _threshold_met(8227)
        remain_ids = set(remain)
        extra = sorted(remain_ids)[: 8227 - len(specific)]
        remain = {tid: remain[tid] for tid in remain if tid not in extra}
        gold = set(gold)
    elif mutate == "generic_as_specific":
        generic = next(
            tid for tid, row in remain.items() if row["gold_tier"] == "generic"
        )
        remain.pop(generic)
    elif mutate == "remainder_hash":
        remain.pop("CHEMBL1075053")
        remain["CHEMBL0000000"] = {
            "target_id": "CHEMBL0000000",
            "parent": "Enzyme",
            "gold_tier": "empty",
        }
    else:
        raise AssertionError(mutate)
    with pytest.raises(AssertionError):
        _verify(gold, remain, ledger, readback)
