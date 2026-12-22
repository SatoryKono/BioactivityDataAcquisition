"""RF-005c cohort classification after the #14899 method union."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence"
PACKAGE = EVIDENCE / "14900"
PASSPORT = json.loads((PACKAGE / "classification.json").read_bytes())
PROFILE = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"
PACKET_FIELDS = {
    "rf001a": "gold_effective_subclasses",
    "rf001b": "gold_effective_subclasses",
    "rf003a": "gold_l2",
    "rf003b": "gold_l2",
}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _ids_digest(ids: set[str] | list[str]) -> str:
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(ids)).encode()
    ).hexdigest()


def _keyed(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    keyed = {row["target_id"]: row for row in rows}
    assert len(rows) == len(keyed)
    return keyed


def _labels(tier: str, parent: str) -> str:
    if tier == "empty":
        return "[]"
    if tier == "generic":
        assert parent == "Other Protein Target"
        return '["Other protein targets"]'
    if tier == "unresolved" and parent == "Enzyme":
        return '["Unresolved enzyme subclass"]'
    if tier == "unresolved" and parent == "Transporter":
        return '["Unresolved transporter subclass"]'
    raise AssertionError((tier, parent))


def _union() -> dict[str, dict[str, object]]:
    document = json.loads((EVIDENCE / "14899/method-union.json").read_bytes())
    rows = {row["target_id"]: row for row in document["rows"]}
    assert len(rows) == 83
    return rows


def _chembl() -> dict[str, dict[str, object]]:
    document = json.loads((PACKAGE / "chembl-37-targets.json").read_bytes())
    assert document["chembl_db_version"] == "ChEMBL_37"
    rows = {row["target_id"]: row for row in document["records"]}
    assert len(rows) == 83
    return rows


def _slice() -> dict[str, dict[str, object]]:
    rows = {}
    with (PACKAGE / "target-slice.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            rows[row["target_id"]] = row
    assert len(rows) == 83
    return rows


def _components(cohort: set[str]) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for path in sorted((EVIDENCE / "14830").glob("batch-*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["target_id"] not in cohort:
                    continue
                assert row["target_id"] not in found
                found[row["target_id"]] = row
    assert set(found) == cohort
    return found


def _gold18() -> dict[str, dict[str, object]]:
    rows = {}
    with (EVIDENCE / "14818/gold-slice.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            rows[row["target_id"]] = row
    return rows


def test_inputs_and_outputs_keep_pinned_hashes() -> None:
    for name, digest in PASSPORT["inputs_sha256"].items():
        assert _digest(ROOT / name) == digest
    for name, digest in PASSPORT["outputs_sha256"].items():
        assert _digest(ROOT / name) == digest
    remain = _keyed(EVIDENCE / "target-gold-v13/rf005c-remaining.csv")
    cohort = set(PASSPORT["cohort"])
    assert PASSPORT["cohort_ids_sha256"] == _ids_digest(cohort)
    assert PASSPORT["remainder"]["ids_sha256"] == _ids_digest(set(remain))
    assert PASSPORT["remainder"]["outside_cohort_ids_sha256"] == _ids_digest(
        set(remain) - cohort
    )
    assert PASSPORT["gold"]["delta_id"] == "1ae0e175-045e-418f-b537-e6623be4aabb"
    assert PASSPORT["silver"]["delta_id"] == "74b18345-f598-419c-8141-e64b8d434076"


def _verify(
    union: dict[str, dict[str, object]],
    ledger: dict[str, dict[str, str]],
    chembl: dict[str, dict[str, object]],
    sliced: dict[str, dict[str, object]],
    remain: dict[str, dict[str, str]],
) -> None:
    read14 = _keyed(EVIDENCE / "14814/readback.csv")
    read13 = _keyed(EVIDENCE / "14813/readback.csv")
    admitted = _keyed(EVIDENCE / "14801/targets.csv")
    components = _components(set(union))
    gold18 = _gold18()
    reviews = {
        packet: _keyed(EVIDENCE / f"target-gold-v13/{packet}-review.csv")
        for packet in {remain[tid]["packet"] for tid in union}
    }
    refused = {row["target_id"]: row for row in PASSPORT["refused"]}
    assert PASSPORT["accepted"] == []
    assert PASSPORT["accepted_count"] == 0
    assert PASSPORT["refused_count"] == 83
    assert set(refused) == set(union) == set(ledger) == set(sliced) == set(chembl)
    assert set(union) <= set(remain)
    assert _ids_digest(set(ledger)) == PASSPORT["cohort_ids_sha256"]
    assert _ids_digest(set(remain)) == PASSPORT["remainder"]["ids_sha256"]
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    for tid, source in union.items():
        gap = remain[tid]
        labels = _labels(gap["gold_tier"], gap["parent"])
        packet = gap["packet"]
        field = PACKET_FIELDS.get(packet)
        if field and reviews[packet][tid].get(field):
            assert reviews[packet][tid][field] == labels
        if tid in read13:
            assert read13[tid]["prior"] == labels
        if tid in gold18:
            assert gold18[tid]["effective_subclasses"] == labels
            assert gold18[tid]["effective_class"] == gap["parent"]
        identity = chembl[tid]
        component = components[tid]
        assert identity["tax_id"] == source["taxon"] == int(component["taxon"])
        assert identity["component_id"] == source["component_id"]
        assert identity["accession"] == component["accession"]
        assert sliced[tid]["effective_class"] == gap["parent"]
        assert sliced[tid]["effective_subclasses"] == labels
        assert sliced[tid]["gold_tier"] == gap["gold_tier"]
        assert sliced[tid]["accession"] == identity["accession"]
        assert sliced[tid]["taxonomy_id"] == identity["tax_id"]
        assert sliced[tid]["target_class_profile_sha256"] == PROFILE
        assert source["decision"] == "HOLD_NO_ADMISSION"
        assert source["applied"] is False
        assert source["accepted"] == []
        assert admitted[tid]["admitted"] == "False"
        assert ledger[tid]["decision"] == "REFUSED"
        assert ledger[tid]["applied"] == "false"
        assert ledger[tid]["gain"] == "0"
        assert ledger[tid]["effective_class"] == gap["parent"]
        assert ledger[tid]["effective_subclasses"] == labels
        assert "HOLD_NO_ADMISSION" in ledger[tid]["reason"]
        assert refused[tid]["reason"] == ledger[tid]["reason"]
        assert refused[tid]["proposals"] == source["proposals"]
        assert f"`{tid}`" in readme
        if tid == "CHEMBL5291533":
            assert read14[tid]["composite_result"] == "SUBCLASS_DRIFT"
            assert read13[tid]["observed_replay"] == '["SLC"]'
            assert "REPLAY_SLC_NOT_ADMITTED" in ledger[tid]["reason"]
        else:
            assert read14[tid]["composite_result"] == "GOLD_READ"
    assert Counter(remain[tid]["gold_tier"] for tid in union) == {
        "empty": 52,
        "generic": 8,
        "unresolved": 23,
    }
    assert PASSPORT["remainder"]["count"] == 3617
    assert PASSPORT["gain"] == 0
    assert PASSPORT["production_writes"] == 0


def test_every_cohort_id_is_classified_and_refused() -> None:
    cohort = _union()
    assert set(cohort) == set(PASSPORT["cohort"])
    _verify(
        cohort,
        _keyed(PACKAGE / "readback.csv"),
        _chembl(),
        _slice(),
        _keyed(EVIDENCE / "target-gold-v13/rf005c-remaining.csv"),
    )


def test_historical_composite_and_contract_subset() -> None:
    read14 = _keyed(EVIDENCE / "14814/readback.csv")
    cohort = set(PASSPORT["cohort"])
    results = Counter(read14[tid]["composite_result"] for tid in cohort)
    assert results == {"GOLD_READ": 82, "SUBCLASS_DRIFT": 1}
    assert PASSPORT["composite"]["contract_readback_ids"] == [
        "CHEMBL1075194",
        "CHEMBL1075198",
        "CHEMBL1075262",
        "CHEMBL1075263",
        "CHEMBL1075316",
        "CHEMBL1250366",
        "CHEMBL1250405",
        "CHEMBL1287626",
    ]
    assert PASSPORT["composite"]["live_delta_present"] is False


@pytest.mark.parametrize(
    "mutate",
    [
        "swap_ids",
        "drop_id",
        "duplicate_id",
        "apply_proposal",
        "wrong_taxon",
        "wrong_accession",
        "missing_chembl",
        "remainder_hash",
        "admit_without_grant",
    ],
)
def test_negative_cases_are_rejected(mutate: str) -> None:
    union = _union()
    ledger = _keyed(PACKAGE / "readback.csv")
    chembl = _chembl()
    sliced = _slice()
    remain = _keyed(EVIDENCE / "target-gold-v13/rf005c-remaining.csv")
    if mutate == "swap_ids":
        left, right = "CHEMBL1075029", "CHEMBL5291533"
        ledger[left], ledger[right] = (
            dict(ledger[right], target_id=left),
            dict(ledger[left], target_id=right),
        )
    elif mutate == "drop_id":
        ledger.pop("CHEMBL1075029")
    elif mutate == "duplicate_id":
        rows = [*ledger.values(), ledger["CHEMBL1075029"]]
        keyed = {row["target_id"]: row for row in rows}
        assert len(rows) != len(keyed)
        ledger = keyed
        ledger.pop("CHEMBL2111")
    elif mutate == "apply_proposal":
        sliced["CHEMBL5291533"] = dict(
            sliced["CHEMBL5291533"], effective_subclasses='["SLC"]'
        )
        ledger["CHEMBL5291533"] = dict(
            ledger["CHEMBL5291533"], effective_subclasses='["SLC"]'
        )
    elif mutate == "wrong_taxon":
        chembl["CHEMBL1075029"] = dict(chembl["CHEMBL1075029"], tax_id=9606)
    elif mutate == "wrong_accession":
        chembl["CHEMBL1075029"] = dict(chembl["CHEMBL1075029"], accession="P00000")
    elif mutate == "missing_chembl":
        chembl.pop("CHEMBL2111")
    elif mutate == "remainder_hash":
        remain.pop("CHEMBL1075053")
    elif mutate == "admit_without_grant":
        ledger["CHEMBL1075029"] = dict(
            ledger["CHEMBL1075029"], decision="ACCEPTED", applied="true"
        )
    else:
        raise AssertionError(mutate)
    with pytest.raises(AssertionError):
        _verify(union, ledger, chembl, sliced, remain)
