"""RF-113 dual admission matrix and first-failure four-table checks (#14628)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.infrastructure.storage import target_rf113_admission_rehearsal as rf113
from bioetl.infrastructure.storage import target_v37_fresh_root as fresh

pytestmark = pytest.mark.unit

_CONFIGS = Path(__file__).resolve().parents[4] / "configs"
_PROFILE = _CONFIGS / "reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"
_ADMISSION = _CONFIGS / "reference/iuphar/operational-admission.json"
_PROFILE_SHA = (
    "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
)


def test_dual_admission_matrix_admits_both_pipelines_independently() -> None:
    matrix = rf113.evaluate_dual_write_admission(
        config_root=_CONFIGS,
        admission_path=_ADMISSION,
        profile_path=_PROFILE,
        profile_sha256=_PROFILE_SHA,
    )
    assert matrix.chembl_target.admitted is True
    assert matrix.composite_target.admitted is True
    assert matrix.laboratory_verdict == "GO"
    assert matrix.production_cutover == "NOT_ENABLED"
    assert matrix.release_pins["table_contract"] == "3.7.0"
    assert matrix.release_pins["composite_contract"] == "1.7.0"
    assert matrix.release_pins["profile_sha256"] == _PROFILE_SHA
    document = rf113.matrix_document(matrix)
    assert document["artifact"] == "bioetl_rf113_dual_admission_matrix_v1"


def test_dual_admission_negatives_never_admit_foreign_destinations() -> None:
    negatives = rf113.evaluate_dual_write_admission_negatives(
        config_root=_CONFIGS,
        admission_path=_ADMISSION,
        profile_path=_PROFILE,
        profile_sha256=_PROFILE_SHA,
    )
    assert set(negatives) == {
        "chembl_destinations_on_composite_call",
        "swapped_composite_pair",
        "wrong_composite_contract",
    }
    assert all(probe.admitted is False for probe in negatives.values())
    assert all(probe.error for probe in negatives.values())


def test_missing_operational_admission_is_no_go(tmp_path: Path) -> None:
    missing = tmp_path / "missing-admission.json"
    matrix = rf113.evaluate_dual_write_admission(
        config_root=_CONFIGS,
        admission_path=missing,
        profile_path=_PROFILE,
        profile_sha256=_PROFILE_SHA,
    )
    assert matrix.laboratory_verdict == "NO-GO"
    assert matrix.chembl_target.admitted is False
    assert matrix.composite_target.admitted is False


def test_first_failure_without_confirmed_pair_is_no_go(tmp_path: Path) -> None:
    silver = tmp_path / "silver"
    gold = tmp_path / "gold"
    silver.mkdir()
    (silver / "part.parquet").write_bytes(b"x")
    gold.mkdir()
    verdict = rf113.first_failure_four_table_verdict(
        silver_path=silver,
        gold_path=gold,
        chembl_pair_complete=True,
    )
    assert verdict["verdict"] == "NO-GO"
    assert "no confirmed prior Silver/Gold pair" in str(verdict["reason"])


def test_first_failure_requires_complete_chembl_pair(tmp_path: Path) -> None:
    verdict = rf113.first_failure_four_table_verdict(
        silver_path=tmp_path / "silver",
        gold_path=tmp_path / "gold",
        chembl_pair_complete=False,
    )
    assert verdict["verdict"] == "NO-GO"
    assert "chembl" in str(verdict["reason"]).lower()


def test_candidate_baseline_pins_and_readback(tmp_path: Path) -> None:
    from tests.unit.infrastructure.storage.test_target_v37_fresh_root import _roots

    _, _, _, candidate_config, candidate_data = _roots(tmp_path)
    # Candidate profile needs sibling pin files for document completeness;
    # capture_baseline reads pins from the profile JSON itself.
    baseline = fresh.capture_baseline(
        release_id="rf113-candidate",
        config_root=candidate_config,
        data_root=candidate_data,
        candidate=True,
    )
    pins = fresh.require_release_pins(baseline)
    assert pins["acceptance_sha256"]
    assert pins["gold_family_approvals_sha256"]
    assert pins["matching_policy_version"]
    assert pins["rules_version"]
    rf113.capture_and_compare_readback(
        release_id="rf113-candidate",
        config_root=candidate_config,
        data_root=candidate_data,
        expected=baseline,
        candidate=True,
    )


def test_admission_matrix_cli_writes_sorted_json(tmp_path: Path) -> None:
    from scripts.ops import target_v37_fresh_root as cli

    output = tmp_path / "admission-matrix.json"
    status = cli.main(
        [
            "admission-matrix",
            "--config-root",
            str(_CONFIGS),
            "--admission",
            str(_ADMISSION),
            "--profile",
            str(_PROFILE),
            "--profile-sha256",
            _PROFILE_SHA,
            "--output",
            str(output),
        ]
    )
    assert status == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["laboratory_verdict"] == "GO"
    assert payload["production_cutover"] == "NOT_ENABLED"
    assert payload["chembl_target"]["admitted"] is True
    assert payload["composite_target"]["admitted"] is True
    assert payload["negatives"]["wrong_composite_contract"]["admitted"] is False


def test_mutated_admission_hash_blocks_only_matching_pipeline(tmp_path: Path) -> None:
    admission = tmp_path / "operational-admission.json"
    document = json.loads(_ADMISSION.read_bytes())
    document["destinations"] = {
        "chembl_target": ["chembl.target", "chembl.target"],
        "composite_target": ["retired/target", "retired/target"],
    }
    admission.write_text(json.dumps(document), encoding="utf-8")
    matrix = rf113.evaluate_dual_write_admission(
        config_root=_CONFIGS,
        admission_path=admission,
        profile_path=_PROFILE,
        profile_sha256=_PROFILE_SHA,
    )
    assert matrix.chembl_target.admitted is True
    assert matrix.composite_target.admitted is False
    assert matrix.laboratory_verdict == "NO-GO"
