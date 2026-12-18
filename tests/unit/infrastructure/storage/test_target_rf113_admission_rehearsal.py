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
_PROFILE_SHA = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"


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
    (silver / "_delta_log").mkdir(parents=True)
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


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _binding(
    occurrence: Path, config_root: Path, data_root: Path, release_id: str
) -> None:
    _write_json(
        occurrence / "active-deployment.json",
        {
            "artifact": fresh.ARTIFACT,
            "config_root": str(config_root.resolve()),
            "data_root": str(data_root.resolve()),
            "instruction_version": fresh.INSTRUCTION_VERSION,
            "release_id": release_id,
            "schema_version": fresh.SCHEMA_VERSION,
        },
    )


@pytest.mark.parametrize(
    ("phase", "published"),
    [
        ("switching_tables", False),
        ("switching_tables", True),
        ("rolling_back", False),
        ("rolling_back", True),
    ],
)
def test_pointer_interrupt_blocks_writes_then_restores_legacy(
    tmp_path: Path, phase: str, published: bool
) -> None:
    from tests.unit.infrastructure.storage.test_target_v37_fresh_root import _roots

    occurrence, legacy_config, legacy_data, candidate_config, candidate_data = _roots(
        tmp_path
    )
    release_id = f"rf113-{phase}-{published}"
    qualified = fresh.capture_baseline(
        release_id=release_id,
        config_root=candidate_config,
        data_root=candidate_data,
        candidate=True,
    )
    fresh.begin_cutover(
        occurrence_root=occurrence,
        release_id=release_id,
        legacy_config_root=legacy_config,
        legacy_data_root=legacy_data,
        candidate_config_root=candidate_config,
        candidate_data_root=candidate_data,
        qualified_candidate=qualified,
    )
    stopped = fresh.mark_writers_stopped(occurrence)
    legacy_before = stopped["legacy_baseline"]
    fresh.switch_configuration(occurrence)
    if phase == "rolling_back":
        assert fresh.switch_tables(occurrence)["phase"] == "active"

    journal_path = occurrence / "cutover-journal.json"
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    if phase == "switching_tables":
        journal["phase"] = "switching_tables"
        journal["active_config_root"] = str(candidate_config.resolve())
        journal["active_data_root"] = str(candidate_data.resolve())
        pointer_config = candidate_config if published else legacy_config
        pointer_data = candidate_data if published else legacy_data
    else:
        journal["phase"] = "rolling_back"
        journal["active_config_root"] = str(legacy_config.resolve())
        journal["active_data_root"] = str(legacy_data.resolve())
        pointer_config = legacy_config if published else candidate_config
        pointer_data = legacy_data if published else candidate_data
    journal["interrupted_after"] = phase
    _write_json(journal_path, journal)
    _binding(occurrence, pointer_config, pointer_data, release_id)

    interrupted = json.loads(journal_path.read_text(encoding="utf-8"))
    binding = fresh.read_active_binding(occurrence)
    assert interrupted["phase"] == phase
    assert Path(str(binding["config_root"])) == pointer_config.resolve()
    assert Path(str(binding["data_root"])) == pointer_data.resolve()
    with pytest.raises(ValueError, match="ordinary writes blocked"):
        fresh.require_cutover_writes_aligned(occurrence)

    if phase == "switching_tables":
        resumed = fresh.switch_tables(occurrence)
        assert resumed["phase"] == "active"
        fresh.require_cutover_writes_aligned(occurrence)
        assert fresh.switch_tables(occurrence)["phase"] == "active"
        rolled = fresh.rollback_cutover(occurrence)
    else:
        rolled = fresh.rollback_cutover(occurrence)
        assert fresh.rollback_cutover(occurrence)["phase"] == "rolled_back"
    assert rolled["phase"] == "rolled_back"
    restored = fresh.require_cutover_writes_aligned(occurrence)
    assert restored["phase"] == "rolled_back"
    assert Path(str(restored["config_root"])) == legacy_config.resolve()
    assert Path(str(restored["data_root"])) == legacy_data.resolve()
    fresh.readback_matches_baseline(
        legacy_before,
        fresh.capture_baseline(
            release_id=release_id,
            config_root=legacy_config,
            data_root=legacy_data,
        ),
    )
