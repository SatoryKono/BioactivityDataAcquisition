"""RF-110 evidence for #14801 records a technical NO-GO."""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3] / "reports/evidence/14801"
MANIFEST = json.loads((ROOT / "../14800/input-manifest.json").read_bytes())
PINS = json.loads((ROOT / "../14812/summary.json").read_bytes())["l2c_replay"][
    "positive"
]
CHECKS = ("plain", "reference", "compact", "prewrite")
CONTROLS = {"GENE_AMBIGUOUS", "EC_STRICT", "REDUCED_FIELDS"}


def _rows(name: str) -> list[dict[str, str]]:
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _check_cases(rows: list[dict[str, str]]) -> None:
    cases = {r["case_id"]: r for r in MANIFEST["cases"]}
    assert len(rows) == len(cases) == 1150
    assert {r["case_id"] for r in rows} == cases.keys()
    assert Counter(r["group"] for r in rows) == {
        "GENE_AMBIGUOUS": 17,
        "EC_STRICT": 9,
        "REDUCED_FIELDS": 6,
        "IDENTITY": 42,
        "LABEL_BYPASS": 90,
        "LABEL_DENIED": 883,
        "RECONSTRUCTED_103": 103,
    }
    for row in rows:
        case = cases[row["case_id"]]
        assert all(row[k] == case[k] for k in ("target_id", "group", "expected"))
        control = row["group"] in CONTROLS
        synthetic = row["group"] == "RECONSTRUCTED_103"
        if synthetic:
            assert row["mutation"] == "unbound_label_only"
            assert json.loads(row["copy_labels"]) == ["Hydrolase"]
        if row["group"] == "GENE_AMBIGUOUS":
            assert row["ec"] == "unassigned"
        if row["group"] == "EC_STRICT":
            assert row["ec"] == "single_group"
        assert row["scope"] == (
            "SYNTHETIC_TECHNICAL_ONLY" if synthetic else "L2C_DIAGNOSTIC"
        )
        assert row["status"] == ("CONTROL_OK" if control else "REJECTED")
        assert len(row["original"]) == len(row["copy"]) == 64
        assert (row["original"] == row["copy"]) == control
        assert row["l2d"] == "NOT_RUN"
        for key in CHECKS:
            assert row[f"original_{key}"] == "True"
            assert row[key] == str(control)


def test_manifest_cases() -> None:
    rows = _rows("scenarios.csv")
    assert len({row["case_id"] for row in rows}) == 1150
    _check_cases(rows)


@pytest.mark.parametrize("change", ["duplicate", "target", "admit"])
def test_corrupted_case_rejected(change: str) -> None:
    rows = _rows("scenarios.csv")
    index = next(i for i, row in enumerate(rows) if row["group"] == "LABEL_BYPASS")
    if change == "duplicate":
        rows[index] = rows[index - 1].copy()
    elif change == "target":
        rows[index]["target_id"] = "CHEMBL0"
    else:
        rows[index]["plain"] = "True"
    with pytest.raises(AssertionError):
        _check_cases(rows)


def test_local_paths_and_pending_readbacks() -> None:
    cases = {
        r["case_id"]: r
        for r in _rows("scenarios.csv")
        if r["group"] in {"LABEL_BYPASS", "RECONSTRUCTED_103"}
    }
    rows = _rows("paths-193.csv")
    keys = {(r["case_id"], r["target_id"], r["path"]) for r in rows}
    assert len(cases) == 193
    assert len(rows) == len(keys) == 193 * 8
    assert keys == {
        (r["scenario_id"], r["target_id"], r["path"])
        for r in _rows("../14782/scenario-paths-v4.csv")
    }
    assert Counter(r["case_id"] for r in rows) == dict.fromkeys(cases, 8)
    assert Counter(r["result"] for r in rows) == {"REJECTED": 772, "NOT_RUN_RF112": 772}
    for row in rows:
        case = cases[row["case_id"]]
        assert row["target_id"] == case["target_id"]
        assert row["qualified"] == "False"
        assert row["scope"] == case["scope"]
        if row["path"].endswith("_readback"):
            assert row["result"] == "NOT_RUN_RF112"
            assert row["mutation"] == row["original"] == row["copy"] == ""
        else:
            assert row["result"] == "REJECTED"
            assert row["mutation"] == case["mutation"]
            assert (row["original"], row["copy"]) == ("True", "False")


def test_external_controls() -> None:
    expected = {
        target: group
        for group, spec in MANIFEST["external_controls"].items()
        for target in spec["ids"]
    }
    rows = _rows("external.csv")
    assert len(rows) == len(expected) == 100
    assert {r["target_id"]: r["control"] for r in rows} == expected
    for row in rows:
        assert row["original"] == row["observed"]
        assert row["unchanged"] == "True"
        assert row["anchor_label_added"] == "False"
        assert all(row[k] == "True" for k in CHECKS)
        assert row["l2d"] == "NOT_RUN"


def test_historical_labels_do_not_grant_admission() -> None:
    rows = _rows("expectations-6.csv")
    assert len(rows) == len(PINS) == 6
    assert {r["target_id"] for r in rows} == PINS.keys()
    parents = {
        r["target_id"]: r["rf102_parent"] for r in _rows("../14812/eligibility.csv")
    }
    assert Counter(r["parent_state"] for r in rows) == {"HOLD": 4, "SUPPORTED": 2}
    for row in rows:
        assert row["expected_l2c"] == row["observed_l2c"] == PINS[row["target_id"]]
        assert row["archive_005"] == row["l2d_research"] != row["expected_l2c"]
        assert row["parent_state"] == parents[row["target_id"]]
        assert row["new_admission"] == "False"
        assert row["reason"] == (
            "RF102_PARENT_HOLD"
            if row["parent_state"] == "HOLD"
            else "NO_L2D_REAUTHORIZATION"
        )


def test_target_population_and_preservation() -> None:
    rows = _rows("targets.csv")
    silver = {r["target_id"] for r in rows}
    gold = set(MANIFEST["gold_ids"]["ids"])
    recovered = {r["target_id"] for r in MANIFEST["cases"] if r["group"] == "EC_STRICT"}
    appendix = set(MANIFEST["appendix_A"]["keys"])
    preserve = {r["target_id"]: r["reason"] for r in _rows("../14812/eligibility.csv")}
    assert len(rows) == len(silver) == 10714
    payload = "\n".join(sorted(silver)) + "\n"
    assert (
        hashlib.sha256(payload.encode()).hexdigest() == MANIFEST["silver_keys_sha256"]
    )
    assert len(gold) == 9142 and gold < silver
    assert len(appendix) == 254 and appendix < gold
    assert len(recovered) == 9 and recovered < silver
    assert len(recovered & gold) == 3 and len(recovered - gold) == 6
    assert len(preserve) == 979 and preserve.keys() < gold
    for row in rows:
        target = row["target_id"]
        assert row["gold"] == str(target in gold)
        assert row["recovered"] == str(target in recovered)
        assert row["external_pin"] == str(target in PINS)
        assert row["silver_005"] == row["silver_l2c"] == "True"
        if target not in gold:
            assert row["operation"] == "SILVER_ONLY"
            assert all(
                row[k] == ""
                for k in ("gold_005", "gold_l2c", "reason", "preserved", "admitted")
            )
            continue
        assert row["gold_005"] == row["gold_l2c"] == row["preserved"] == "True"
        assert row["admitted"] == "False"
        assert row["operation"] == ("PRESERVE" if target in preserve else "OUTSIDE")
        assert row["reason"] == preserve.get(target, "outside RF-109 set")


def test_bound_ec_rejects_all_negative_cases() -> None:
    rows = _rows("ec-negatives.csv")
    schemas = {r["schema"] for r in rows}
    cases = {r["case"] for r in rows}
    assert len(schemas) == 6 and len(cases) == 14
    assert len(rows) == len({(r["schema"], r["case"]) for r in rows}) == 84
    assert Counter(r["bound"] for r in rows) == {"True": 6, "False": 78}
    for row in rows:
        assert row["bound"] == str(row["case"] == "control")
    synthetic = _rows("ec-synthetic.csv")
    assert len(synthetic) == 5
    assert {r["test"] for r in synthetic} == {
        "unchanged",
        "forged_hash",
        "partial_parse",
        "removed_hash",
        "wrong_column",
    }
    for row in synthetic:
        assert (
            row["ec_valid"]
            == row["gold_schema"]
            == str(row["test"] in {"unchanged", "forged_hash"})
        )


def test_rf107_local_only_and_projection_totals() -> None:
    forms = {
        r["target_id"]: r["rf107_form"]
        for r in _rows("../14812/eligibility.csv")
        if r["rf107_form"] != "OUTSIDE_RF107"
    }
    rows = _rows("rf107-25.csv")
    assert len(rows) == len(forms) == 25
    assert {r["target_id"] for r in rows} == forms.keys()
    assert Counter(forms.values()) == {"MATCHED": 24, "MISMATCHED": 1}
    for row in rows:
        assert row["profile"] == "joint1"
        assert row["verdict"] == "ACCEPT_LOCAL"
        assert row["before"] != row["after"]
        assert row["gain_admitted"] == "0"
    totals: Counter[str] = Counter()
    for row in _rows("transitions.csv"):
        assert int(row["count"]) > 0
        totals[row["profile"]] += int(row["count"])
    assert totals == {"joint1": 9142, "control": 9142, "active": 9142}


def test_no_go_receipt() -> None:
    run = json.loads((ROOT / "run.json").read_bytes())
    assert run["decision"] == "NO-GO"
    assert (
        run["release_authorized"]
        is run["independent_reference"]
        is run["qualified"]
        is False
    )
    assert run["rf112_readbacks"] == run["production_admitted"] == 0
    assert run["l2d"] == "NOT_RUN"
    assert run["ec"]["schema_only_still_accepts"] == ["forged_hash"]
    assert run["ec"]["bound_rejected"] == 78
    assert run["ec"]["controls"] == 6
    assert run["versions"] == MANIFEST["versions"]
    assert set(run["input_sha256"]) == {
        "../14782/scenario-paths-v4.csv",
        "../14800/input-manifest.json",
        "../14800/protocol.md",
        "../14812/eligibility.csv",
        "../14812/summary.json",
    }
    assert set(run["output_sha256"]) == {p.name for p in ROOT.glob("*.csv")}
    for key in ("input_sha256", "output_sha256"):
        for name, digest in run[key].items():
            data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(data).hexdigest() == digest, name
