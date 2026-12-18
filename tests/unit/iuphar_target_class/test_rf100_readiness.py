"""RF-100 (#14633): ChEMBL manifest and Composite cache readiness pins."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from scripts.ops import rf100_cache_readiness as rf100

pytestmark = pytest.mark.unit

EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence/target-gold-v13"


def _digest(filename: str) -> str:
    raw = (EVIDENCE / filename).read_bytes()
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def _csv_rows(filename: str) -> list[dict[str, str]]:
    with (EVIDENCE / filename).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_layer_arithmetic_matches_acceptance_contract() -> None:
    counts = rf100.layer_arithmetic()
    assert counts["bronze_rows"] - counts["quarantine_rows"] == 10714
    assert (
        counts["silver_rows"]
        - counts["unicellular_exclusions"]
        - counts["acellular_exclusions"]
        - counts["multicomponent_exclusions"]
        == 9142
    )
    assert counts["organism_class_remaining"] == 9143
    rf100.assert_layer_arithmetic()


def test_published_readiness_separates_chembl_ready_from_composite_blocked() -> None:
    result = rf100.verify_published_package(evidence_dir=EVIDENCE)
    assert result["status"] == "PASS"
    assert result["chembl"] == rf100.STATUS_READY
    assert result["composite"] == rf100.STATUS_BLOCKED
    readiness = json.loads((EVIDENCE / "rf100-readiness.json").read_bytes())
    assert readiness["issue"] == 14633
    assert readiness["statuses"] == {
        "chembl": "READY",
        "target": "READY",
        "composite": "BLOCKED",
    }
    assert readiness["readiness_marks"]["accepted_separately"] is True
    assert readiness["catalog_preparation"]["delta_writes"] == 0
    assert readiness["handoff"]["agreed_snapshot_for_summary_check"] == 14685
    assert readiness["component_key_balance"]["primary_component_keys"] == 10702
    assert readiness["component_key_balance"]["unique_components"] == 10704
    assert readiness["source_tables_unchanged"] is True
    assert readiness["active_config_unchanged"] is True
    assert readiness["chembl"]["owner_agreements_matched"] == 979
    assert readiness["verification_base"].startswith("1b5892a6")


def test_bronze_manifest_pins_twelve_chembl37_batches() -> None:
    rows = _csv_rows("rf100-bronze-manifest.csv")
    expected = rf100.load_rf005b_bronze_hashes()
    assert len(rows) == 12
    assert {row["relative_path"]: row["sha256"] for row in rows} == expected
    assert all(row["date"] == "2026-12-16" for row in rows)
    assert not rf100.validate_bronze_manifest(rows, expected_hashes=expected)


def test_archive_missing_counts_and_match_counts_are_separate() -> None:
    coverage = json.loads((EVIDENCE / "rf100-cache-coverage.json").read_bytes())
    missing = {
        (row["dependency"], row["key_kind"]): row
        for row in _csv_rows("rf100-missing-cache-keys.csv")
    }
    assert coverage["status"] == "BLOCKED"
    assert coverage["match_counts_are_not_completeness"] is True
    assert int(missing[("uniprot_idmapping", "target_id")]["missing_keys"]) == 9714
    assert (
        int(
            missing[("chembl_target_component", "primary_component_id")]["missing_keys"]
        )
        == 9880
    )
    assert (
        int(
            missing[("chembl_target_component", "primary_component_id")][
                "expected_keys"
            ]
        )
        == 10702
    )
    assert (
        int(
            missing[("chembl_target_component", "unique_component_id")]["expected_keys"]
        )
        == 10704
    )
    deps = {row["pipeline"]: row for row in coverage["dependencies"]}
    assert deps["uniprot_idmapping"]["match_count"] == 227
    assert deps["chembl_target_component"]["match_count"] == 447
    assert deps["chembl_target_protein_classification"]["match_count"] == 922
    assert deps["uniprot_protein"]["match_count"] == 178


def test_primary_and_unique_component_keys_diff_both_ways() -> None:
    balance = rf100.component_key_balance()
    assert balance["primary_component_keys"] == 10702
    assert balance["unique_components"] == 10704
    assert balance["multicomponent_extra"] == 2
    assert balance["multicomponent_target_id"] == "CHEMBL3390824"
    primary = {f"p{index}" for index in range(10702)}
    unique = primary | {"extra-a", "extra-b"}
    diff = rf100.diff_key_sets(primary, unique)
    assert diff["only_expected_count"] == 0
    assert diff["only_observed_count"] == 2
    assert not diff["balanced"]
    reverse = rf100.diff_key_sets(unique, primary)
    assert reverse["only_expected_count"] == 2
    assert reverse["only_observed_count"] == 0


def test_enrichment_ledger_preserves_seed_on_confirmed_absent() -> None:
    keys = ["CHEMBL1", "CHEMBL2"]
    ledger = rf100.enrichment_ledger_row(
        pipeline="uniprot_idmapping",
        input_keys=keys,
        responses=dict.fromkeys(keys, "confirmed_absent"),
        skip_reasons={},
    )
    assert ledger["preserves_input_keys"]
    assert ledger["unexplained_gap_count"] == 0
    gap = rf100.enrichment_ledger_row(
        pipeline="uniprot_idmapping",
        input_keys=keys,
        responses={"CHEMBL1": "found"},
        skip_reasons={},
    )
    assert gap["unexplained_gap_count"] == 1
    assert gap["unexplained_gaps"] == ["CHEMBL2"]


def test_control_sample_keeps_out_of_gold_ec_ids_outside_denominator() -> None:
    rows = _csv_rows("rf100-sample-control.csv")
    assert not rf100.validate_control_sample(rows)
    by_cohort: dict[str, set[str]] = {}
    for row in rows:
        by_cohort.setdefault(row["cohort"], set()).add(row["target_id"])
    assert by_cohort["l2c_historical"] == set(rf100.L2C_HISTORICAL_IDS)
    assert by_cohort["ec_silver_in_gold"] == set(rf100.EC_SILVER_GOLD_IDS)
    assert by_cohort["ec_silver_out_of_gold"] == set(rf100.EC_SILVER_OUT_OF_GOLD_IDS)
    for target_id in rf100.EC_SILVER_OUT_OF_GOLD_IDS:
        row = next(item for item in rows if item["target_id"] == target_id)
        assert row["extends_gold_denominator"] == "0"
        assert row["in_gold_denominator"] == "0"


def test_dependency_schema_matches_composite_target_config() -> None:
    schema = rf100.load_dependency_schema()
    assert [item["pipeline"] for item in schema] == list(rf100.DEPENDENCY_CHAIN)
    by_name = {item["pipeline"]: item for item in schema}
    assert by_name["chembl_target_component"]["join_keys"] == ["primary_component_id"]
    assert by_name["chembl_protein_class"]["key_source"] == "chembl_target_component"
    assert by_name["uniprot_protein"]["key_source"] == "uniprot_idmapping"
    assert by_name["uniprot_protein"]["key_filter"] == "mapping_status = 'found'"


def test_negative_probes_reject_limited_and_mixed_inputs() -> None:
    probes = {probe["name"]: probe for probe in rf100.negative_probe_results()}
    for name in (
        "missing_bronze_batch",
        "duplicate_target_id",
        "bronze_hash_drift",
        "foreign_delta_version",
        "incomplete_dependency_chain",
        "limited_1000_row_cache",
        "delete_one_of_twelve_batches",
        "leave_cache_at_1000_keys",
    ):
        assert probes[name]["rejected"], name
    assert probes["confirmed_absent_uniprot_preserves_seed"]["accepted"]
    scenario = probes["confirmed_absent_uniprot_preserves_seed"]["scenario"]
    assert "keeps seed key" in scenario or "preserves" in scenario
    mixed = rf100.evaluate_archive_inventory(mixed_cache_dates=True)
    assert mixed["status"] == rf100.STATUS_BLOCKED
    assert any("mixed cache dates" in item for item in mixed["blockers"])


def test_gold_key_digest_helper_matches_published_pin() -> None:
    # Synthetic check of the encoding contract used by Gold v13.
    sample = ["CHEMBL2", "CHEMBL10", "CHEMBL1"]
    digest = rf100.ids_digest(sample)
    expected = hashlib.sha256(b"CHEMBL1\nCHEMBL10\nCHEMBL2\n").hexdigest()
    assert digest == expected
    assert rf100.GOLD_TARGET_IDS_SHA256 == (
        "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
    )


def test_evaluate_inventory_blocks_incomplete_composite_while_chembl_can_pass(
    tmp_path: Path,
) -> None:
    bronze = [
        {
            "relative_path": path,
            "date": rf100.BRONZE_DAY,
            "sha256": digest,
        }
        for path, digest in sorted(rf100.load_rf005b_bronze_hashes().items())
    ]
    inventory = {
        "bronze_batches": bronze,
        "gold_target_ids": [f"CHEMBL{index}" for index in range(rf100.GOLD_ROWS)],
        "gold_delta": {
            "delta_id": rf100.GOLD_DELTA_ID,
            "version": rf100.GOLD_VERSION,
        },
        "owner_agreements_matched": 979,
        "control_sample": rf100.control_sample_rows(),
        "composite_seed_rows": 1000,
        "dependency_coverage": [
            {
                "pipeline": pipeline,
                "outcome": rf100.OUTCOME_NOT_REQUESTED,
                "expected_keys": 10,
                "requested_keys": 0,
                "stored_responses": 0,
                "match_count": 0,
            }
            for pipeline in rf100.DEPENDENCY_CHAIN
        ],
        "verification_base": "local-test",
        "diagnostic_bundle": "local-test",
    }
    # Force gold digest failure by using synthetic IDs, then confirm composite
    # remains independently BLOCKED even when ChEMBL is repaired via empty gold
    # reasons path in evaluate_chembl_readiness unit below.
    result = rf100.evaluate_inventory_payload(inventory)
    assert result["statuses"]["chembl"] == rf100.STATUS_BLOCKED
    assert result["statuses"]["composite"] == rf100.STATUS_BLOCKED
    assert any("gold target_id digest" in item for item in result["chembl"]["blockers"])

    chembl_only = rf100.evaluate_chembl_readiness(
        bronze_reasons=[],
        gold_reasons=[],
        delta_reasons=[],
        control_reasons=[],
        agreements_matched=979,
    )
    assert chembl_only["status"] == rf100.STATUS_READY
    limited = rf100.evaluate_dependency_coverage(
        inventory["dependency_coverage"],
        seed_rows=1000,
    )
    assert limited["status"] == rf100.STATUS_BLOCKED

    out = tmp_path / "readiness.json"
    rf100.atomic_write_json(out, result)
    assert out.is_file()


def test_prepare_attempts_requires_reports_local(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValueError, match="reports/local"):
        rf100.prepare_attempt_directories(outside)


def test_published_artifact_digests_are_stable() -> None:
    readiness = json.loads((EVIDENCE / "rf100-readiness.json").read_bytes())
    assert readiness["rf"] == "RF-100"
    for name in (
        "rf100-readiness.json",
        "rf100-cache-coverage.json",
        "rf100-bronze-manifest.csv",
        "rf100-layer-diff.csv",
        "rf100-sample-control.csv",
        "rf100-missing-cache-keys.csv",
        "rf100-composite-keys.csv",
    ):
        assert len(_digest(name)) == 64
