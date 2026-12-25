"""Pin #15230 registers and refuse synthetic substitutes for missing Delta."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.unit.iuphar_target_class import _physical_qualification_15230 as prep

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "reports/evidence/15230"
RECEIPT = EVIDENCE / "qualification-receipt.json"


def test_tracked_pins_and_compact_registers_match_published_hashes() -> None:
    pins = prep.verify_tracked_pins(ROOT)
    registers = prep.inspect_registers(ROOT)
    csv27 = (
        "reports/evidence/15153/control-criterion-v1/"
        "control-incompatible-or-unadmitted-27.csv"
    )
    csv383 = (
        "reports/evidence/15153/control-criterion-v1/"
        "full-incompatible-or-unadmitted-383.csv"
    )
    manifest = (
        "reports/evidence/15153/control-criterion-v1/acceptance-proposal-manifest.json"
    )
    assert pins[csv27] == (
        "1be9021e670a2ff53e37258d07d21783101a23c9f71569323998050bae7f79cb"
    )
    assert pins[csv383] == (
        "12bb6d5b0f3aa4131781e33ff681e01d5654ce6fa455d1cf1a49c152781b7d6f"
    )
    assert pins[manifest] == (
        "d3b680a1eadc35d10de33f0ee0492ddfe51dd3082b7e6fb521c4a275af8f9c54"
    )
    assert registers["control_27"]["count"] == 27
    assert registers["control_27"]["parent_conflicts"] == 25
    assert registers["control_27"]["distinct_specific"] == 2
    assert registers["control_27"]["owner_overlap"] == 1
    assert registers["full_383"]["count"] == 383
    assert registers["full_383"]["parent_conflicts"] == 381
    assert registers["full_383"]["owner_overlap"] == 43
    assert registers["rf004_309"]["official"] == 305
    assert registers["rf004_309"]["local"] == 4
    assert registers["overlap_71"]["count"] == 71
    assert {row["target_id"] for row in registers["rf112"]} == set(prep.RF112_IDS)
    assert registers["slc_controls"] == list(prep.SLC_IDS)
    assert registers["historical_aud017"] == "MISSING_AUTHENTICATED_COHORT"
    assert registers["step7_1694"]["count"] == 1694
    assert registers["step7_1694"]["owner_overlap"] == 97
    assert registers["step7_1694"]["physical_replay"] == "BLOCKED"
    assert registers["rf005_gold_43"]["count"] == 43
    assert registers["rf005_gold_43"]["disposition"]["RETAIN_15101_ASSIGNMENT"] == 22
    assert registers["rf005_silver_1572"]["count"] == 1572
    assert registers["rf005_silver_1572"]["scalar_missing_431"]["count"] == 431
    assert registers["rf005_silver_1572"]["missing_both_401"]["count"] == 401
    assert registers["rf005_silver_1572"]["no_component_2"] == [
        "CHEMBL5500294",
        "CHEMBL5500295",
    ]
    assert registers["rf005_silver_1572"]["chembl2065_full_silver_disposition"] == (
        "PRESERVE_WORKING_SUBCLASS"
    )
    assert registers["physical_gate"] == "NOT_RUN_TABLES_ABSENT"


def test_missing_physical_tables_are_blocked_and_never_synthesized() -> None:
    physical = prep.inspect_physical(ROOT)
    campaign = ROOT / "data/campaigns/target-classification-15101/output"
    silver = physical["historical_tables"]["15101_target_silver"]
    expected = silver["expected"]
    assert expected["delta_id"] == "459c236d-0274-4fc3-9287-a092625ae9be"
    assert physical["synthetic_replacement"] is False
    assert physical["row_count_is_not_identity"] is True
    assert physical["later_isolated_15154_not_15101_substitute"] is True
    if campaign.exists() and (campaign / "silver/chembl/target").exists():
        assert silver["status"] == "BLOCKED"
        assert silver["reason"] == "IDENTITY_MISMATCH_NOT_HISTORICAL_PIN"
        observed = silver["observed"]
        assert observed["delta_id"] != expected["delta_id"]
        return
    assert physical["status"] == "BLOCKED"
    missing = physical["missing_artifacts"]
    assert "data/campaigns/target-classification-15101/output" in missing
    assert silver["status"] == "BLOCKED"
    assert silver["reason"] == "AUTHENTICATED_TABLE_ABSENT"


def test_qualification_receipt_stays_pending_and_matches_live_prep() -> None:
    live = prep.build_receipt(ROOT)
    stored = json.loads(RECEIPT.read_text(encoding="utf-8"))
    assert stored == live
    assert stored["qualification_status"] == "PENDING"
    assert stored["production_cutover"] is False
    assert stored["historical_passport_rewritten"] is False
    assert stored["rf117"]["status"] == "BLOCKED"
    assert stored["rf117"]["pass"] is False
    assert stored["rollback_rehearsal"] == "OWNED_BY_15159_NOT_CLAIMED"
    campaign = ROOT / "data/campaigns/target-classification-15101/output"
    if campaign.exists() and (campaign / "silver/chembl/target").exists():
        assert stored["final_candidate_run"] == (
            "PHYSICAL_READBACK_COMPLETE_ACCEPTANCE_OPEN"
        )
        assert "COMPOSITE_GOLD_9121_OF_9142_BEFORE_STEP8" in stored["remaining_acceptance"]
        assert "NATIVE_CONTROL_1000_922" in stored["remaining_acceptance"]
        candidate = stored["candidate_qualification"]["candidate"]["tables"]
        assert candidate["candidate_target_silver"]["rows"] == 10714
        assert candidate["candidate_target_gold"]["rows"] == 9142
        assert candidate["candidate_composite_gold"]["rows"] == 10714
    else:
        assert stored["final_candidate_run"] == "BLOCKED_PHYSICAL_INPUTS_ABSENT"
        assert "PHYSICAL_GOLD_43_AND_SILVER_1572_431_401" in stored["remaining_acceptance"]
    assert stored["physical"]["classification_projections_are_not_full_composite"]
    native = stored["physical"]["native_composite_control_tables"]
    assert native["status"] == "BLOCKED"
    assert native["rf005b_1000_1000_is_not_approved_rollback"] is True
    assert "QUALIFICATION_RECEIPT_PENDING_UNTIL_ACCEPTANCE" in stored["remaining_acceptance"]
    assert stored["operational_default"] == {
        "target": "3.7.0",
        "composite": "1.7.0",
    }
    passport = ROOT / "reports/evidence/15101/passport.json"
    assert (
        prep.lf_sha256(passport)
        == stored["tracked_pins"]["reports/evidence/15101/passport.json"]
    )
    for line in (EVIDENCE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        content = (EVIDENCE / name).read_bytes()
        assert hashlib.sha256(content).hexdigest() == digest, name
