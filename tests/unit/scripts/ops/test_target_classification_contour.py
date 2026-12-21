"""Main-contour acceptance keeps shadow, enrich, migration, and biology apart."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from openpyxl import Workbook

from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    composite_target_classification_hash,
)
from bioetl.domain.config.composite_classification_features import (
    COMPOSITE_CLASSIFICATION_BATCH_ID,
    COMPOSITE_CLASSIFICATION_OWNER,
    composite_classification_row_id,
    composite_classification_run_id,
)
from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_FIELDS
from bioetl.infrastructure.storage.target_migration_physical import (
    V31_REFRESH_PHYSICAL_POLICY,
)
from scripts.ops.target_classification_contour import (
    PHYSICAL_CONTRACT,
    ContourEvidenceError,
    ContourMeasurementPaths,
    ContourObservations,
    TargetDeltaPin,
    TargetReadback,
    apply_measurements,
    classification_change_report,
    classification_sha256,
    compare_xlsx_round_trip,
    evaluate_main_contour,
    file_sha256,
    inspect_repository,
    logical_projection_sha256,
    observe_composite_readback,
    observe_target_readback,
    parse_evidence,
    status_distributions,
    unresolved_assay_targets,
    write_contour_report,
)
from scripts.ops.target_classification_migration import main

pytestmark = pytest.mark.unit

_PROFILE = "a" * 64
_CONFIG = "b" * 64
_CANONICAL = "c" * 64
_OTHER = "d" * 64
_COMMIT = "e" * 40
_ROWS = (
    {
        "target_id": "CHEMBL1",
        "pref_name": "alpha",
        "iuphar_target_id": "1",
        "iuphar_class": "enzyme",
        "iuphar_match_status": "matched",
        "iuphar_annotation_status": "partial",
        "local_class": "enzyme",
        "effective_class": "enzyme",
        "effective_source": "iuphar",
        "decision_status": "direct",
        "target_class_profile_sha256": _PROFILE,
    },
    {
        "target_id": "CHEMBL2",
        "pref_name": "beta",
        "iuphar_target_id": None,
        "iuphar_class": None,
        "iuphar_match_status": "ambiguous",
        "iuphar_annotation_status": "source_unavailable",
        "local_class": "unresolved",
        "effective_class": "unresolved",
        "effective_source": "local",
        "decision_status": "conflict",
        "target_class_profile_sha256": _PROFILE,
    },
)


def _phase(report: dict[str, object], name: str) -> str:
    phases = report["phases"]
    assert isinstance(phases, dict)
    phase = phases[name]
    assert isinstance(phase, dict)
    status = phase["status"]
    assert isinstance(status, str)
    return status


def _not_run_evidence() -> dict[str, object]:
    empty_counts = {
        field: {}
        for field in (
            "iuphar_match_status",
            "local_class",
            "effective_class",
            "decision_status",
        )
    }
    return {
        "schema_version": "bioetl_iuphar_main_contour_evidence_v1",
        "shadow": {
            "executed": False,
            "run_id": None,
            "separate_directory": False,
            "contract_version": None,
            "business_rows_unchanged": False,
            "profile_sha256": None,
            "config_sha256": None,
            "cohort_sha256": None,
            "discrepancy_report_sha256": None,
            "independent_expectations_sha256": None,
            "row_count": 0,
            "status_counts": empty_counts,
            "source_completeness": "not_recorded",
        },
        "isolated_enrich": _enrich_body(executed=False),
        "composite_enrich": {
            "executed": False,
            "separate_directory": False,
            "agreed_cohort_sha256": None,
            "same_cohort_as_shadow": False,
            "classification_columns_present": False,
        },
        "migration": {
            "rehearsal_rollback": "NOT_RUN",
            "fk_unresolved": None,
            "writers_quiesced": False,
            "promoted": False,
            "source_identity_matches": False,
            "effective_config_sha256": None,
            "effective_profile_sha256": None,
            "physical_contract": None,
            "backup_retained": False,
            "full_cohort": False,
        },
        "live": {
            "readback": False,
            "next_run_executed": False,
            "next_run_id": None,
            "tables_match_promoted": False,
            "classification_reproduced": False,
            "observed_profile_sha256": None,
            "observed_config_sha256": None,
        },
        "biological": {
            "biological_accuracy_accepted": False,
            "matched_count": None,
            "matched_count_used_as_qualification": False,
            "scientific_status": None,
            "rf008_receipt_status": "NOT_RUN",
            "rf008_receipt_sha256": None,
            "independent_reference_sha256": None,
            "reviewer_reference": None,
        },
        "local": {"status": "NOT_RUN", "evidence_sha256": None},
        "ci": {"status": "NOT_RUN", "commit_sha": None},
    }


def _enrich_body(*, executed: bool) -> dict[str, object]:
    return {
        "executed": executed,
        "separate_directory": executed,
        "limit": 1000 if executed else None,
        "full_table_proof": False,
        "silver_contract": "3.1.0" if executed else None,
        "gold_contract": "3.1.0" if executed else None,
        "profile_sha256": _PROFILE if executed else None,
        "config_sha256": _CONFIG if executed else None,
        "evidence_manifest_sha256": _OTHER if executed else None,
        "persisted_silver_sha256": None,
        "persisted_gold_sha256": None,
        "repeat": {
            "same_inputs": executed,
            "same_versions": executed,
            "classification_sha256": None,
            "repeat_classification_sha256": None,
        },
        "xlsx": {
            "table_sha256": None,
            "xlsx_sha256": None,
            "historical_columns": ["pref_name"] if executed else [],
        },
    }


def _write_csv(
    path: Path, rows: tuple[dict[str, object], ...] | list[dict[str, object]]
) -> None:
    import csv

    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_xlsx(path: Path, rows: tuple[dict[str, object], ...]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    headers = list(rows[0])
    sheet.append(headers)
    for row in rows:
        sheet.append([row[header] for header in headers])
    workbook.save(path)
    workbook.close()


def _ready_case(tmp_path: Path) -> tuple[dict[str, object], ContourObservations]:
    table = tmp_path / "enrich.csv"
    repeat = tmp_path / "repeat.csv"
    silver = tmp_path / "silver.csv"
    gold = tmp_path / "gold.csv"
    assay = tmp_path / "assay.csv"
    workbook = tmp_path / "targets.xlsx"
    discrepancy = tmp_path / "discrepancy.json"
    expectations = tmp_path / "expectations.json"
    shadow_business = tmp_path / "shadow-business.csv"
    shadow_classification = tmp_path / "shadow-classification.csv"
    _write_csv(
        shadow_business,
        tuple(
            {"target_id": row["target_id"], "pref_name": row["pref_name"]}
            for row in _ROWS
        ),
    )
    _write_csv(shadow_classification, _ROWS)
    _write_csv(table, _ROWS)
    _write_csv(repeat, _ROWS)
    _write_csv(silver, _ROWS)
    _write_csv(gold, _ROWS)
    _write_csv(
        assay,
        ({"target_id": "CHEMBL1"}, {"target_id": "CHEMBL2"}, {"target_id": ""}),
    )
    _write_xlsx(workbook, _ROWS)
    discrepancy.write_text('{"compared": true}\n', encoding="utf-8")
    expectations.write_text('{"independent": true}\n', encoding="utf-8")
    cohort = "1" * 64
    evidence = _not_run_evidence()
    counts = status_distributions(_ROWS)
    evidence["shadow"] = {
        "executed": True,
        "run_id": "shadow-1000",
        "separate_directory": True,
        "contract_version": "3.0.0",
        "business_rows_unchanged": True,
        "profile_sha256": _PROFILE,
        "config_sha256": _OTHER,
        "cohort_sha256": cohort,
        "discrepancy_report_sha256": file_sha256(discrepancy),
        "independent_expectations_sha256": file_sha256(expectations),
        "row_count": len(_ROWS),
        "status_counts": counts,
        "source_completeness": "admission_complete",
    }
    enrich = _enrich_body(executed=True)
    enrich["persisted_silver_sha256"] = file_sha256(silver)
    enrich["persisted_gold_sha256"] = file_sha256(gold)
    enrich["repeat"] = {
        "same_inputs": True,
        "same_versions": True,
        "classification_sha256": classification_sha256(_ROWS),
        "repeat_classification_sha256": classification_sha256(_ROWS),
    }
    enrich["xlsx"] = {
        "table_sha256": file_sha256(table),
        "xlsx_sha256": file_sha256(workbook),
        "historical_columns": ["pref_name"],
    }
    evidence["isolated_enrich"] = enrich
    evidence["composite_enrich"] = {
        "executed": True,
        "separate_directory": True,
        "agreed_cohort_sha256": cohort,
        "same_cohort_as_shadow": True,
        "classification_columns_present": True,
    }
    evidence["migration"] = {
        "rehearsal_rollback": "PASS",
        "fk_unresolved": 0,
        "writers_quiesced": True,
        "promoted": False,
        "source_identity_matches": True,
        "effective_config_sha256": _CONFIG,
        "effective_profile_sha256": _PROFILE,
        "physical_contract": PHYSICAL_CONTRACT,
        "backup_retained": True,
        "full_cohort": True,
    }
    evidence["biological"] = {
        "biological_accuracy_accepted": False,
        "matched_count": 1,
        "matched_count_used_as_qualification": False,
        "scientific_status": "bounded_reference_cases_only",
        "rf008_receipt_status": "PASS",
        "rf008_receipt_sha256": _OTHER,
        "independent_reference_sha256": _CANONICAL,
        "reviewer_reference": None,
    }
    evidence["local"] = {"status": "PASS", "evidence_sha256": _OTHER}
    evidence["ci"] = {"status": "PASS", "commit_sha": _COMMIT}
    parsed = parse_evidence(evidence)
    fields = ("target_type", *TARGET_CLASSIFICATION_FIELDS)
    observations = apply_measurements(
        ContourObservations(
            canonical_mode="off",
            canonical_config_sha256=_CANONICAL,
            composite_classification_fields=fields,
            entity_classification_fields=fields,
            composite_contract_properties=frozenset(TARGET_CLASSIFICATION_FIELDS),
        ),
        parsed,
        ContourMeasurementPaths(
            discrepancy_report=discrepancy,
            expectations=expectations,
            shadow_table=shadow_business,
            shadow_classification=shadow_classification,
            table=table,
            repeat_table=repeat,
            xlsx=workbook,
            isolated_silver=silver,
            isolated_gold=gold,
            silver=silver,
            gold=gold,
            assay=assay,
        ),
    )
    return parsed, observations


def test_repository_contour_requires_evidence_with_shipped_enrich() -> None:
    observations = inspect_repository()
    report = evaluate_main_contour(_not_run_evidence(), observations)

    assert observations.canonical_mode == "enrich"
    assert observations.composite_classification_fields == (
        observations.entity_classification_fields
    )
    assert set(TARGET_CLASSIFICATION_FIELDS).issubset(
        observations.composite_classification_fields
    )
    assert set(TARGET_CLASSIFICATION_FIELDS).issubset(
        observations.composite_contract_properties
    )
    assert report["promotion_decision"] == "BLOCKED"
    assert report["biological_accuracy_accepted"] is False
    assert report["matched_count_substitutes_biological_qualification"] is False
    assert _phase(report, "shadow") == "NOT_RUN"
    assert _phase(report, "isolated_enrich") == "NOT_RUN"
    assert _phase(report, "composite_enrich") == "NOT_RUN"
    assert _phase(report, "migration") == "NOT_RUN"
    assert _phase(report, "live") == "NOT_RUN"
    axes = report["axes"]
    assert isinstance(axes, dict)
    assert axes["local"]["status"] == "NOT_RUN"
    assert axes["ci"]["status"] == "NOT_RUN"
    assert axes["biological"]["status"] == "NOT_ACCEPTED"
    assert axes["biological"]["rf008_admitted"] is False


@pytest.mark.parametrize(
    "physical_contract", (PHYSICAL_CONTRACT, V31_REFRESH_PHYSICAL_POLICY)
)
def test_ready_report_does_not_treat_matched_count_as_biological_acceptance(
    tmp_path: Path,
    physical_contract: str,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    evidence["migration"] = {**migration, "physical_contract": physical_contract}
    if physical_contract == V31_REFRESH_PHYSICAL_POLICY:
        observations = replace(observations, canonical_mode="enrich")
    report = evaluate_main_contour(evidence, observations)

    assert report["promotion_decision"] == "READY"
    assert report["biological_accuracy_accepted"] is False
    assert report["rf008_admitted"] is True
    assert report["matched_count"] == 1
    assert _phase(report, "shadow") == "PASS"
    assert _phase(report, "isolated_enrich") == "PASS"
    assert _phase(report, "composite_enrich") == "PASS"
    assert _phase(report, "migration") == "PASS"
    assert _phase(report, "live") == "NOT_RUN"
    assert report["distributions"]["iuphar_match_status"] == {
        "ambiguous": 1,
        "matched": 1,
    }
    assert report["distribution_source"] == "shadow_classification"


def test_refresh_report_requires_live_enrich_before_ready(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    evidence["migration"] = {
        **migration,
        "physical_contract": V31_REFRESH_PHYSICAL_POLICY,
    }
    report = evaluate_main_contour(evidence, observations)

    assert report["promotion_decision"] == "BLOCKED"
    assert _phase(report, "migration") == "FAIL"
    migration_reasons = report["phases"]["migration"]["reasons"]
    assert isinstance(migration_reasons, list)
    assert "refresh_canonical_not_enrich" in migration_reasons
    assert "premature_canonical_activation" not in migration_reasons


def test_shadow_pass_does_not_pass_enrich(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    enrich = dict(evidence["isolated_enrich"])
    enrich["executed"] = False
    evidence["isolated_enrich"] = enrich
    report = evaluate_main_contour(evidence, observations)

    assert _phase(report, "shadow") == "PASS"
    assert _phase(report, "isolated_enrich") == "NOT_RUN"
    assert report["promotion_decision"] == "BLOCKED"


def test_matched_count_cannot_qualify_biology(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    biological = dict(evidence["biological"])
    biological["matched_count_used_as_qualification"] = True
    biological["biological_accuracy_accepted"] = True
    evidence["biological"] = biological
    report = evaluate_main_contour(evidence, observations)
    axes = report["axes"]
    assert isinstance(axes, dict)

    assert axes["biological"]["status"] == "FAIL"
    assert report["promotion_decision"] == "BLOCKED"
    assert "matched_count_used_as_qualification" in axes["biological"]["reasons"]


def test_bounded_reference_is_not_biological_pass(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    biological = dict(evidence["biological"])
    biological["biological_accuracy_accepted"] = True
    biological["reviewer_reference"] = "reviewer-1"
    evidence["biological"] = biological
    report = evaluate_main_contour(evidence, observations)
    axes = report["axes"]
    assert isinstance(axes, dict)

    assert axes["biological"]["status"] == "FAIL"
    assert (
        "bounded_reference_is_not_biological_acceptance"
        in axes["biological"]["reasons"]
    )


def test_unresolved_fk_and_xlsx_mismatch_fail_their_own_phases(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    fk_report = evaluate_main_contour(evidence, replace(observations, fk_unresolved=37))
    assert _phase(fk_report, "migration") == "FAIL"
    assert _phase(fk_report, "isolated_enrich") == "PASS"
    assert fk_report["promotion_decision"] == "BLOCKED"

    broken = tmp_path / "broken.xlsx"
    _write_xlsx(
        broken,
        (
            {**_ROWS[0], "iuphar_class": "truncated"},
            _ROWS[1],
        ),
    )
    mismatched = apply_measurements(
        observations,
        evidence,
        ContourMeasurementPaths(table=tmp_path / "enrich.csv", xlsx=broken),
    )
    xlsx_report = evaluate_main_contour(evidence, mismatched)
    assert _phase(xlsx_report, "isolated_enrich") == "FAIL"
    assert _phase(xlsx_report, "shadow") == "PASS"


def test_repeat_mismatch_fails_enrich_only(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    changed = tmp_path / "changed.csv"
    _write_csv(changed, ({**_ROWS[0], "decision_status": "other"}, _ROWS[1]))
    measured = apply_measurements(
        observations,
        evidence,
        ContourMeasurementPaths(
            table=tmp_path / "enrich.csv",
            repeat_table=changed,
        ),
    )
    report = evaluate_main_contour(evidence, measured)

    assert _phase(report, "isolated_enrich") == "FAIL"
    assert (
        "repeat_classification_mismatch"
        in report["phases"]["isolated_enrich"]["reasons"]
    )


def test_promoted_failure_requires_rollback(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    report = evaluate_main_contour(
        evidence,
        replace(observations, canonical_mode="off"),
    )

    assert report["promotion_decision"] == "ROLLBACK_REQUIRED"
    assert report["rollback_required"] is True


def test_contour_report_cli_writes_blocked_report_without_promoting(
    tmp_path: Path,
) -> None:
    evidence_path = tmp_path / "evidence.json"
    output = tmp_path / "contour-report.json"
    evidence_path.write_text(
        json.dumps(_not_run_evidence(), sort_keys=True),
        encoding="utf-8",
    )
    exit_code = main(
        [
            "contour-report",
            "--evidence",
            str(evidence_path),
            "--output",
            str(output),
            "--repo-root",
            str(Path(__file__).resolve().parents[4]),
        ]
    )
    report = json.loads(output.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert report["canonical"]["mode"] == "enrich"
    assert report["promotion_decision"] == "BLOCKED"
    ready_code = main(
        [
            "contour-report",
            "--evidence",
            str(evidence_path),
            "--output",
            str(tmp_path / "required.json"),
            "--repo-root",
            str(Path(__file__).resolve().parents[4]),
            "--require-ready",
        ]
    )
    assert ready_code == 1


def test_contour_report_cli_rejects_invalid_evidence(tmp_path: Path) -> None:
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text("{", encoding="utf-8")
    with pytest.raises(SystemExit) as caught:
        main(
            [
                "contour-report",
                "--evidence",
                str(evidence_path),
                "--output",
                str(tmp_path / "report.json"),
            ]
        )
    assert caught.value.code == 2


def test_claimed_profile_must_match_each_current_row(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    other = "f" * 64
    enrich = dict(evidence["isolated_enrich"])
    enrich["profile_sha256"] = other
    evidence["isolated_enrich"] = enrich
    migration = dict(evidence["migration"])
    migration["effective_profile_sha256"] = other
    evidence["migration"] = migration
    report = evaluate_main_contour(evidence, observations)

    assert _phase(report, "isolated_enrich") == "FAIL"
    assert (
        "enrich_profile_row_mismatch" in report["phases"]["isolated_enrich"]["reasons"]
    )
    assert report["promotion_decision"] == "BLOCKED"


def test_closed_gold_version_does_not_close_a_current_assay_fk() -> None:
    current_assay = [{"target_id": "CHEMBL1", "_is_current": True}]
    closed_gold = [{"target_id": "CHEMBL1", "_is_current": False}]
    current_gold = [{"target_id": "CHEMBL1", "_is_current": True}]
    closed_assay = [{"target_id": "CHEMBL9", "_is_current": False}]

    assert unresolved_assay_targets(current_assay, closed_gold) == 1
    assert unresolved_assay_targets(current_assay, current_gold) == 0
    assert unresolved_assay_targets(closed_assay, current_gold) == 0
    assert unresolved_assay_targets([{"target_id": "CHEMBL1"}], current_gold) == 0
    assert (
        unresolved_assay_targets(
            [{"target_id": "CHEMBL9", "_is_current": 0}],
            current_gold,
        )
        == 0
    )
    assert (
        unresolved_assay_targets(
            [{"target_id": "CHEMBL9", "_is_current": None}],
            current_gold,
        )
        == 0
    )


def test_shadow_counts_come_from_classification_not_the_business_table(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    business = tmp_path / "v30.csv"
    _write_csv(
        business,
        tuple(
            {"target_id": row["target_id"], "pref_name": row["pref_name"]}
            for row in _ROWS
        ),
    )
    shorter = tmp_path / "smoke.csv"
    _write_csv(shorter, (_ROWS[0],))
    measured = apply_measurements(
        observations,
        evidence,
        ContourMeasurementPaths(
            shadow_table=business,
            shadow_classification=tmp_path / "shadow-classification.csv",
            table=shorter,
            repeat_table=shorter,
        ),
    )
    report = evaluate_main_contour(evidence, measured)

    assert _phase(report, "shadow") == "PASS"
    assert report["distribution_source"] == "shadow_classification"
    assert report["distributions"]["iuphar_match_status"] == {
        "ambiguous": 1,
        "matched": 1,
    }
    assert _phase(report, "isolated_enrich") == "FAIL"

    business_only = apply_measurements(
        replace(observations, shadow_classification_rows=None),
        evidence,
        ContourMeasurementPaths(shadow_table=business),
    )
    business_report = evaluate_main_contour(evidence, business_only)
    reasons = business_report["phases"]["shadow"]["reasons"]
    assert isinstance(reasons, list)
    assert "shadow_classification_not_read" in reasons
    assert "status_count_conflict" not in reasons


def test_directory_identity_is_measured_for_silver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence, observations = _ready_case(tmp_path)
    directory = tmp_path / "silver-delta"
    directory.mkdir()
    monkeypatch.setattr(
        "scripts.ops.target_classification_contour.load_table",
        lambda _path: list(_ROWS),
    )
    measured = apply_measurements(
        observations,
        evidence,
        ContourMeasurementPaths(isolated_silver=directory),
    )
    assert measured.silver_sha256 == logical_projection_sha256(list(_ROWS))
    report = evaluate_main_contour(evidence, measured)
    assert "silver_hash_conflict" in report["phases"]["isolated_enrich"]["reasons"]


def test_live_matches_current_silver_rather_than_the_smoke_table(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    observations = replace(
        observations,
        canonical_mode="enrich",
        canonical_config_sha256=_CONFIG,
        live_projection_match=True,
    )
    report = evaluate_main_contour(evidence, observations)

    assert _phase(report, "live") == "PASS"
    assert report["promotion_decision"] == "LIVE_ACCEPTED"


def test_ci_failure_after_promotion_requires_rollback(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["ci"] = {"status": "FAIL", "commit_sha": _COMMIT}
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    report = evaluate_main_contour(
        evidence,
        replace(
            observations,
            canonical_mode="enrich",
            canonical_config_sha256=_CONFIG,
        ),
    )

    assert report["promotion_decision"] == "ROLLBACK_REQUIRED"
    assert "ci" in report["promotion_reasons"]


def test_not_run_ci_after_promotion_does_not_request_rollback(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["ci"] = {"status": "NOT_RUN", "commit_sha": None}
    report = evaluate_main_contour(
        evidence,
        replace(observations, canonical_mode="enrich", canonical_config_sha256=_CONFIG),
    )

    assert report["rollback_required"] is False
    assert report["promotion_decision"] == "BLOCKED"


def test_report_refuses_to_replace_an_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "contour-report.json"
    write_contour_report({"artifact": "bioetl_iuphar_main_contour_report"}, output)
    with pytest.raises(ContourEvidenceError, match="refusing to replace"):
        write_contour_report({"artifact": "bioetl_iuphar_main_contour_report"}, output)
    assert json.loads(output.read_text(encoding="utf-8"))["artifact"] == (
        "bioetl_iuphar_main_contour_report"
    )


def test_relative_path_escape_is_rejected() -> None:
    with pytest.raises(ValueError, match="refusing path outside"):
        file_sha256(Path("../outside-the-repository"))


def test_csv_closed_flags_stay_out_of_current_checks(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    rows: list[dict[str, object]] = []
    for row in _ROWS:
        current = dict(row)
        current["_is_current"] = "True"
        rows.append(current)
    for target_id, flag in (
        ("CHEMBL7", "False"),
        ("CHEMBL8", "false"),
        ("CHEMBL9", "0"),
    ):
        closed = dict(_ROWS[0])
        closed["target_id"] = target_id
        closed["_is_current"] = flag
        closed["iuphar_class"] = "ion channel"
        closed["target_class_profile_sha256"] = "f" * 64
        rows.append(closed)
    table = tmp_path / "history.csv"
    repeat = tmp_path / "history-repeat.csv"
    workbook = tmp_path / "history.xlsx"
    _write_csv(table, rows)
    _write_csv(repeat, rows)
    _write_xlsx(workbook, _ROWS)
    current_hash = classification_sha256(_ROWS)
    enrich = dict(evidence["isolated_enrich"])
    enrich["repeat"] = {
        "same_inputs": True,
        "same_versions": True,
        "classification_sha256": current_hash,
        "repeat_classification_sha256": current_hash,
    }
    enrich["xlsx"] = {
        "table_sha256": file_sha256(table),
        "xlsx_sha256": file_sha256(workbook),
        "historical_columns": ["pref_name"],
    }
    evidence["isolated_enrich"] = enrich
    measured = apply_measurements(
        observations,
        evidence,
        ContourMeasurementPaths(table=table, repeat_table=repeat, xlsx=workbook),
    )
    report = evaluate_main_contour(evidence, measured)

    assert _phase(report, "isolated_enrich") == "PASS"


def test_live_readback_rejects_missing_classification_fields(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    thin = tuple(
        {
            "target_id": row["target_id"],
            "target_class_profile_sha256": _PROFILE,
        }
        for row in _ROWS
    )
    silver = tmp_path / "silver-thin.csv"
    gold = tmp_path / "gold-thin.csv"
    _write_csv(silver, thin)
    _write_csv(gold, thin)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    measured = apply_measurements(
        replace(
            observations,
            canonical_mode="enrich",
            canonical_config_sha256=_CONFIG,
        ),
        evidence,
        ContourMeasurementPaths(silver=silver, gold=gold),
    )
    report = evaluate_main_contour(evidence, measured)
    phases = report["phases"]
    assert isinstance(phases, dict)
    live = phases["live"]
    assert isinstance(live, dict)

    assert measured.live_projection_match is False
    assert measured.silver_sha256 == observations.silver_sha256
    assert _phase(report, "isolated_enrich") == "PASS"
    assert _phase(report, "live") == "FAIL"
    assert "classification_not_reproduced" in live["reasons"]
    assert report["promotion_decision"] == "ROLLBACK_REQUIRED"


def test_main_contour_readback_does_not_replace_isolated_hashes(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    extra = dict(_ROWS[0])
    extra["target_id"] = "CHEMBL3"
    rows = (*_ROWS, extra)
    silver = tmp_path / "main-silver.csv"
    gold = tmp_path / "main-gold.csv"
    _write_csv(silver, rows)
    _write_csv(gold, rows)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    measured = apply_measurements(
        replace(
            observations,
            canonical_mode="enrich",
            canonical_config_sha256=_CONFIG,
        ),
        evidence,
        ContourMeasurementPaths(silver=silver, gold=gold),
    )
    report = evaluate_main_contour(evidence, measured)

    assert measured.silver_sha256 == observations.silver_sha256
    assert measured.gold_sha256 == observations.gold_sha256
    assert _phase(report, "isolated_enrich") == "PASS"
    assert _phase(report, "live") == "PASS"
    assert report["promotion_decision"] == "LIVE_ACCEPTED"


def test_live_readback_rejects_matching_but_wrong_row_profiles(
    tmp_path: Path,
) -> None:
    """Live Silver/Gold may match each other yet disagree with the promoted digest."""
    evidence, observations = _ready_case(tmp_path)
    wrong = tuple({**row, "target_class_profile_sha256": _OTHER} for row in _ROWS)
    silver = tmp_path / "live-wrong-silver.csv"
    gold = tmp_path / "live-wrong-gold.csv"
    _write_csv(silver, wrong)
    _write_csv(gold, wrong)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    measured = apply_measurements(
        replace(
            observations,
            canonical_mode="enrich",
            canonical_config_sha256=_CONFIG,
        ),
        evidence,
        ContourMeasurementPaths(silver=silver, gold=gold),
    )
    report = evaluate_main_contour(evidence, measured)
    phases = report["phases"]
    assert isinstance(phases, dict)
    live = phases["live"]
    assert isinstance(live, dict)

    assert measured.silver_profile_values == observations.silver_profile_values
    assert measured.gold_profile_values == observations.gold_profile_values
    assert measured.live_silver_profile_values == (_OTHER, _OTHER)
    assert measured.live_gold_profile_values == (_OTHER, _OTHER)
    assert measured.live_projection_match is True
    assert _phase(report, "isolated_enrich") == "PASS"
    assert _phase(report, "live") == "FAIL"
    assert "live_silver_profile_row_mismatch" in live["reasons"]
    assert "live_gold_profile_row_mismatch" in live["reasons"]
    assert report["promotion_decision"] != "LIVE_ACCEPTED"


def test_duplicate_current_target_id_blocks_live_acceptance(
    tmp_path: Path,
) -> None:
    evidence, observations = _ready_case(tmp_path)
    conflict = dict(_ROWS[0])
    conflict["effective_class"] = "gpcr"
    silver_rows = (conflict, *_ROWS)
    silver = tmp_path / "duplicate-silver.csv"
    _write_csv(silver, silver_rows)
    migration = dict(evidence["migration"])
    migration["promoted"] = True
    evidence["migration"] = migration
    evidence["live"] = {
        "readback": True,
        "next_run_executed": True,
        "next_run_id": "next-run",
        "tables_match_promoted": True,
        "classification_reproduced": True,
        "observed_profile_sha256": _PROFILE,
        "observed_config_sha256": _CONFIG,
    }
    measured = apply_measurements(
        replace(
            observations,
            canonical_mode="enrich",
            canonical_config_sha256=_CONFIG,
        ),
        evidence,
        ContourMeasurementPaths(silver=silver, gold=tmp_path / "gold.csv"),
    )
    report = evaluate_main_contour(evidence, measured)
    phases = report["phases"]
    assert isinstance(phases, dict)
    live = phases["live"]
    assert isinstance(live, dict)

    assert measured.duplicate_current_target_ids is True
    assert _phase(report, "live") == "FAIL"
    assert "duplicate_current_target_id" in live["reasons"]
    assert report["promotion_decision"] == "ROLLBACK_REQUIRED"


def test_standard_xlsx_rejoins_split_historical_text(tmp_path: Path) -> None:
    import pyarrow as pa

    from bioetl.infrastructure.export.xlsx_text_parts import write_arrow_xlsx

    rows = [dict(row) for row in _ROWS]
    rows[0]["pref_name"] = "n" * 32768
    workbook = tmp_path / "split.xlsx"
    write_arrow_xlsx(
        pa.Table.from_pylist(rows),
        workbook,
        table_name="target",
        layer="gold",
    )
    status, preserved = compare_xlsx_round_trip(rows, workbook, ("pref_name",))

    assert status == "PASS"
    assert preserved is True


def test_smoke_limit_cannot_claim_full_table_proof(tmp_path: Path) -> None:
    evidence, observations = _ready_case(tmp_path)
    enrich = dict(evidence["isolated_enrich"])
    enrich["full_table_proof"] = True
    evidence["isolated_enrich"] = enrich
    report = evaluate_main_contour(evidence, observations)

    assert _phase(report, "isolated_enrich") == "FAIL"
    assert (
        "smoke_cannot_prove_full_table"
        in report["phases"]["isolated_enrich"]["reasons"]
    )
    assert _phase(report, "migration") == "PASS"


def _target_rows() -> list[dict[str, object]]:
    """Synthetic Target 3.7.0 input. None of these rows are accepted Gold data."""
    first: dict[str, object] = {
        "target_id": "CHEMBL1",
        "entity_id": "entity-1",
        "taxonomy_id": 9606,
        "primary_component_id": 10,
        "effective_class": "Enzyme",
        "effective_subclasses": '["Kinase","Transferase"]',
        "effective_source": "local",
        "decision_status": "resolved",
        "classification_evidence_refs": '{"match_evidence_ids":[],"local_evidence_ids":["a"]}',
        "target_subclass_evidence": '["a"]',
        "_is_current": True,
    }
    return [
        first,
        first
        | {
            "target_id": "CHEMBL2",
            "entity_id": "entity-2",
            "primary_component_id": 20,
            "effective_class": "Receptor",
            "effective_subclasses": '["GPCR"]',
        },
    ]


def _publish_target(
    root: Path,
    run: str,
    silver_rows: list[dict[str, object]],
    gold_rows: list[dict[str, object]],
    *,
    composite: bool = False,
) -> TargetReadback:
    import pyarrow as pa
    from deltalake import DeltaTable, write_deltalake
    from bioetl.domain.types.merged_transaction import (
        MergedTransactionMetadata,
        MergedTransactionTargets,
    )
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        LocalTargetClassificationEvidenceStore,
        load_profile,
    )
    from bioetl.infrastructure.storage.delta.merged_transaction import (
        merged_commit_properties,
        verify_merged_commits,
    )
    from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle

    if composite:
        run = composite_classification_run_id(run)
    batch = COMPOSITE_CLASSIFICATION_BATCH_ID if composite else "b"
    snapshot, bundle = synthetic_snapshot_bundle(root / run)
    classifier = IupharTargetClassificationAdapter(
        load_profile(
            snapshot / "profile.json", bundle.profile_sha256, require_acceptance=False
        )
    )
    store = LocalTargetClassificationEvidenceStore(
        root / "evidence",
        mode="enrich",
        snapshot_manifest_sha256=classifier.snapshot_manifest_sha256,
        profile_sha256=classifier.profile_sha256,
    )
    attempt = f"write-{run}"
    store.begin_attempt(run_id=run, attempt_id=attempt)
    targets = MergedTransactionTargets(
        str((root / "silver").resolve()),
        str((root / "gold").resolve()),
        "composite/target" if composite else "silver/chembl/target",
        "composite/target" if composite else "gold/chembl/target",
    )
    ids = []
    for target in sorted(
        {
            str(r.get("target_id") or r["chembl.target.target_id"])
            for r in silver_rows
            if not composite or r.get("_is_current", True)
        }
    ):
        result = classifier.classify_record(
            {
                "target_id": target,
                "target_type": "SINGLE PROTEIN",
                "taxonomy_id": 9606,
                "organism": "Homo sapiens",
                "component_accessions": '["P12345"]',
            },
            input_row_id=composite_classification_row_id(target)
            if composite
            else f"chembl.target:{target}",
            run_id=run,
            run_started_at="2026-11-16T00:01:00Z",
        )
        store.prepare_result(result, run_id=run, attempt_id=attempt, batch_id=batch)
        ids.append((batch, result.input_row_id))
    seal = store.seal_attempt(
        run_id=run, attempt_id=attempt, rows=tuple(ids), targets=targets
    )
    pins = {}
    for metadata, path, rows in (
        (
            MergedTransactionMetadata(
                run, attempt, seal, "silver", targets.silver_table
            ),
            targets.silver_uri,
            silver_rows,
        ),
        (
            MergedTransactionMetadata(run, attempt, seal, "gold", targets.gold_table),
            targets.gold_uri,
            gold_rows,
        ),
    ):
        payload = [
            r | {"target_class_profile_sha256": classifier.profile_sha256} for r in rows
        ]
        if composite and metadata.layer == "silver":
            for row in payload:
                row.setdefault(
                    "content_hash", composite_target_classification_hash(row)
                )
        data = pa.Table.from_pylist(payload)
        write_deltalake(
            path,
            data,
            mode="overwrite",
            commit_properties=merged_commit_properties(
                metadata, layer=metadata.layer, table=metadata.table
            ),
        )
        table = DeltaTable(path)
        pins[metadata.layer] = TargetDeltaPin(str(table.metadata().id), table.version())
    published = store.recover_verified_run(
        run_id=run,
        attempt_id=attempt,
        silver_uri=targets.silver_uri,
        gold_uri=targets.gold_uri,
        silver_table=targets.silver_table,
        gold_table=targets.gold_table,
        verify=verify_merged_commits,
    )
    reference = store.finalize_run(run_id=run, expected_row_ids=published)
    return TargetReadback(
        store, run, attempt, reference, seal, pins["silver"], pins["gold"]
    )


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (None, "commit_unavailable"),
        ('{"add":{}}', "commit_unavailable"),
        ('{"commitInfo":null}', "commit_invalid"),
        ('{"commitInfo":{}}\n{"commitInfo":{}}', "commit_invalid"),
        ('{"commitInfo":{}}\n{', "commit_unavailable"),
    ],
)
def test_target_requires_one_commit_in_the_pinned_log(
    tmp_path: Path, entry: str | None, reason: str
) -> None:
    from scripts.ops.target_classification_contour import _target_commit

    log = tmp_path / "_delta_log"
    log.mkdir()
    if entry is not None:
        (log / f"{3:020d}.json").write_text(entry, encoding="utf-8")
    (log / f"{4:020d}.json").write_text('{"commitInfo":{}}', encoding="utf-8")
    with pytest.raises(ContourEvidenceError, match=f"silver: {reason}"):
        _target_commit(tmp_path, 3, "silver")


def _swapped_rows(
    original: list[dict[str, object]], *, composite: bool = False
) -> list[dict[str, object]]:
    a, b = original
    changed = b | {
        "effective_class": "Enzyme",
        "effective_source": "iuphar",
        "classification_evidence_refs": None,
    }
    if composite:
        changed["target_subclass_evidence"] = None
    return [
        changed,
        a | {"effective_class": "Receptor", "effective_subclasses": '["Kinase"]'},
        a | {"_is_current": False},
    ]


def test_target_observation_reads_the_published_version_after_another_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deltalake import DeltaTable

    original = _target_rows()
    encoded = json.dumps(original, sort_keys=True, separators=(",", ":")).encode()
    assert (
        hashlib.sha256(encoded).hexdigest()
        == (
            "e3c4c2ba87d21e34fc7f1e9e2503da3e90b6f5661e40b7c68d71983566bb107f"  # pragma: allowlist secret
        )
    )
    previous = _publish_target(tmp_path, "baseline", original, original)
    after = _swapped_rows(original)
    attempt = _publish_target(tmp_path, "current", after, after)
    observed = observe_target_readback(baseline=previous, attempt=attempt)
    later = _publish_target(tmp_path, "later", original, original)
    assert (
        later.gold and attempt.gold and later.gold.version == attempt.gold.version + 1
    )
    # A snapshot at N can report commit N+1 as N in deltalake 1.7.0.
    monkeypatch.setattr(
        DeltaTable, "history", lambda self: pytest.fail("unpinned history")
    )
    assert observe_target_readback(baseline=previous, attempt=attempt) == observed
    assert observed["process"] == "chembl_target"
    old, new = observed["baseline"], observed["attempt"]
    assert isinstance(old, dict) and isinstance(new, dict)
    assert old["input_ids_sha256"] == new["input_ids_sha256"]
    assert old["projection_sha256"] != new["projection_sha256"]
    assert new["publication_sha256"] == attempt.reference.sha256
    changes = observed["changes"]
    assert isinstance(changes, dict)
    assert changes["silver_to_gold"] == []
    assert changes["silver"] == changes["gold"]
    assert [(row["target_id"], row["reasons"]) for row in changes["gold"]] == [
        ("CHEMBL1", ["effective_class", "effective_subclasses"]),
        (
            "CHEMBL2",
            ["effective_class", "effective_source", "classification_evidence_refs"],
        ),
    ]
    assert observe_target_readback(baseline=previous, attempt=later)["changes"] == {
        "silver": [],
        "gold": [],
        "silver_to_gold": [],
    }
    with pytest.raises(ContourEvidenceError, match="gold: commit_mismatch"):
        observe_target_readback(
            baseline=previous, attempt=replace(attempt, gold=later.gold)
        )


def test_target_rejects_missing_sources_and_unverified_identity(tmp_path: Path) -> None:
    rows = _target_rows()
    baseline = _publish_target(tmp_path, "baseline", rows, rows)
    assert baseline.silver and baseline.gold
    for changed, reason in (
        (replace(baseline, gold=None), "gold: source_missing"),
        (replace(baseline, silver=baseline.gold), "silver: table_id_mismatch"),
        (replace(baseline, gold=baseline.silver), "gold: table_id_mismatch"),
        (
            replace(baseline, reference=replace(baseline.reference, sha256="0" * 64)),
            "publication_incomplete",
        ),
        (replace(baseline, seal_digest="a" * 64), "invalid_seal_digest"),
        (replace(baseline, silver=replace(baseline.silver, version=-1)), "invalid_pin"),
    ):
        with pytest.raises(ContourEvidenceError, match=reason):
            observe_target_readback(baseline=baseline, attempt=changed)


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_target_missing_version_never_falls_back_to_latest(
    tmp_path: Path, layer: str
) -> None:
    rows = _target_rows()
    baseline = _publish_target(tmp_path, "baseline", rows, rows)
    (part,) = (tmp_path / layer).glob("*.parquet")
    latest = _publish_target(tmp_path, "later", rows, rows)
    part.rename(tmp_path / "archived.parquet")
    with pytest.raises(ContourEvidenceError, match=f"{layer}: version_unavailable"):
        observe_target_readback(baseline=baseline, attempt=latest)
    observe_target_readback(baseline=latest, attempt=latest)


def test_target_compares_both_directions_and_context_by_current_key(
    tmp_path: Path,
) -> None:
    a, b = _target_rows()
    historical = a | {"_is_current": False}
    baseline = _publish_target(tmp_path, "baseline", [a, b], [a, b])
    current = _publish_target(
        tmp_path,
        "changed",
        [b, a | {"effective_subclasses": '["Transferase","Kinase"]'}],
        [a | {"primary_component_id": 11}, historical],
    )
    result = observe_target_readback(baseline=baseline, attempt=current)
    changes = result["changes"]
    assert isinstance(changes, dict)
    assert changes["silver"] == []
    old, new = result["baseline"], result["attempt"]
    assert isinstance(old, dict) and isinstance(new, dict)
    assert old["projection_sha256"]["silver"] == new["projection_sha256"]["silver"]
    assert changes["gold"] == changes["silver_to_gold"]
    assert [item["reasons"] for item in changes["gold"]] == [
        ["component_context"],
        ["removed"],
    ]
    reverse = observe_target_readback(baseline=current, attempt=baseline)["changes"]
    assert isinstance(reverse, dict)
    assert reverse["gold"][1]["reasons"] == ["added"]
    empty = _publish_target(tmp_path, "empty", [historical], [historical])
    summary = observe_target_readback(baseline=baseline, attempt=empty)["attempt"]
    assert isinstance(summary, dict)
    assert summary["current_rows"] == {"silver": 0, "gold": 0}
    invalid = _publish_target(tmp_path, "invalid", [a, a], [a, b])
    with pytest.raises(ContourEvidenceError, match="duplicate_current_target_id"):
        observe_target_readback(baseline=baseline, attempt=invalid)


def test_target_incomplete_publication_and_missing_table_are_unavailable(
    tmp_path: Path,
) -> None:
    rows = _target_rows()
    receipt = _publish_target(tmp_path, "attempt", rows, rows)
    manifest = tmp_path / "evidence" / "attempt" / "manifest.json"
    saved = tmp_path / "interrupted.json"
    manifest.rename(saved)
    with pytest.raises(ContourEvidenceError, match="publication_incomplete"):
        observe_target_readback(baseline=receipt, attempt=receipt)
    saved.rename(manifest)
    observation = observe_target_readback(baseline=receipt, attempt=receipt)
    assert observation["baseline"] == observation["attempt"]
    (tmp_path / "silver").rename(tmp_path / "archived-silver")
    with pytest.raises(ContourEvidenceError, match="silver: table_missing"):
        observe_target_readback(baseline=receipt, attempt=receipt)


def _composite_rows() -> list[dict[str, object]]:
    """Synthetic joined Silver 3.7.0 rows before the writer binds the profile."""
    return [
        row
        | {
            "entity_id": f"joined-{row['target_id']}",
            "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
            "effective_subclass_projection_version": "1.1.0",
            SOURCE_HASH_FIELD: hashlib.sha256(
                json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        }
        for row in _target_rows()
    ]


def _composite_gold(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    fields = {
        *composite_classification_fields_for_version("1.7.0"),
        "entity_id",
        "target_id",
        "taxonomy_id",
        "_is_current",
    }
    return [{k: v for k, v in row.items() if k in fields} for row in rows]


def _composite_baseline(root: Path) -> tuple[TargetReadback, TargetReadback]:
    target = _publish_target(root / "target", "seed", _target_rows(), _target_rows())
    rows = _composite_rows()
    original = _publish_target(
        root, "original", rows, _composite_gold(rows), composite=True
    )
    return target, original


def test_composite_pinned_readback_and_shared_target_fields(tmp_path: Path) -> None:
    target, baseline = _composite_baseline(tmp_path)
    original = _composite_rows()
    for rows, expected in (
        (
            original,
            "72444e3996d601c1e73c94456277eee5968e228c4b0efa336dae405909210fc8",  # pragma: allowlist secret
        ),
        (
            _composite_gold(original),
            "ae2968cdf40abdc3e9bb469b14adb480820a9218842efe1b9f7eec21f0a5d10a",  # pragma: allowlist secret
        ),
    ):
        encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(encoded).hexdigest() == expected
    current = _swapped_rows(original, composite=True)
    changed = _publish_target(
        tmp_path, "changed", current, _composite_gold(current), composite=True
    )
    report = observe_composite_readback(
        baseline=baseline, attempt=changed, target=target
    )
    later = _publish_target(
        tmp_path, "later", original, _composite_gold(original), composite=True
    )
    assert report == observe_composite_readback(
        baseline=baseline, attempt=changed, target=target
    )
    assert report["process"] == "composite_target"
    old, new, seed = report["baseline"], report["attempt"], report["target"]
    assert isinstance(old, dict) and isinstance(new, dict) and isinstance(seed, dict)
    assert old["input_ids_sha256"] == new["input_ids_sha256"]
    assert seed["publication_sha256"] == target.reference.sha256
    assert new["published_rows"] == 2
    assert new["current_rows"] == {"silver": 2, "gold": 2}
    for layer in ("silver", "gold"):
        assert old[layer]["version"] == 0 and new[layer]["version"] == 1
        assert old[layer]["table_id"] == new[layer]["table_id"]
        assert old["projection_sha256"][layer] != new["projection_sha256"][layer]
    changes = report["changes"]
    assert isinstance(changes, dict)
    assert changes["silver_to_gold"] == []
    for layer in ("silver", "gold"):
        reasons = [
            ("CHEMBL1", ["effective_class", "effective_subclasses"]),
            (
                "CHEMBL2",
                ["effective_class", "effective_source", "target_subclass_evidence"],
            ),
        ]
        if layer == "silver":
            reasons[1][1].append("classification_evidence_refs")
        for key in (layer, f"target_to_composite_{layer}"):
            assert [(r["target_id"], r["reasons"]) for r in changes[key]] == reasons
    restored = observe_composite_readback(
        baseline=baseline, attempt=later, target=target
    )
    assert isinstance(restored["changes"], dict)
    assert not any(restored["changes"].values())
    with pytest.raises(ContourEvidenceError, match="gold: commit_mismatch"):
        observe_composite_readback(
            baseline=baseline, attempt=replace(changed, gold=later.gold), target=target
        )


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_composite_pins_never_fall_back_to_latest(tmp_path: Path, layer: str) -> None:
    target, baseline = _composite_baseline(tmp_path)
    rows = _composite_rows()
    (part,) = (tmp_path / layer).glob("*.parquet")
    latest = _publish_target(
        tmp_path, "latest", rows, _composite_gold(rows), composite=True
    )
    wrong_table = replace(baseline, **{layer: getattr(target, layer)})
    with pytest.raises(ContourEvidenceError, match=f"{layer}: table_id_mismatch"):
        observe_composite_readback(
            baseline=baseline, attempt=wrong_table, target=target
        )
    part.rename(tmp_path / "archived.parquet")
    with pytest.raises(ContourEvidenceError, match=f"{layer}: version_unavailable"):
        observe_composite_readback(baseline=baseline, attempt=latest, target=target)
    observe_composite_readback(baseline=latest, attempt=latest, target=target)


def test_composite_readback_context_and_full_outer_join(tmp_path: Path) -> None:
    target, baseline = _composite_baseline(tmp_path)
    a, b = _composite_rows()
    silver = [
        b | {"primary_component_id": 99},
        a | {"effective_subclasses": '["Transferase","Kinase"]'},
    ]
    current = _publish_target(
        tmp_path, "context", silver, _composite_gold([a]), composite=True
    )
    changes = observe_composite_readback(
        baseline=baseline, attempt=current, target=target
    )["changes"]
    assert isinstance(changes, dict)
    for key in ("silver", "target_to_composite_silver"):
        assert [(r["target_id"], r["reasons"]) for r in changes[key]] == [
            ("CHEMBL2", ["component_context"])
        ]
    for key in ("gold", "silver_to_gold", "target_to_composite_gold"):
        assert [(r["target_id"], r["reasons"]) for r in changes[key]] == [
            ("CHEMBL2", ["removed"])
        ]
    reverse = observe_composite_readback(
        baseline=current, attempt=baseline, target=target
    )["changes"]
    assert isinstance(reverse, dict)
    assert reverse["gold"][0]["reasons"] == ["added"]


def test_composite_no_incomplete_attempt_or_process_substitution(
    tmp_path: Path,
) -> None:
    target, baseline = _composite_baseline(tmp_path)
    for wrong, reason in (
        (target, "process_mismatch"),
        (replace(baseline, gold=None), "gold: source_missing"),
        (replace(baseline, seal_digest="a" * 64), "invalid_seal_digest"),
    ):
        with pytest.raises(ContourEvidenceError, match=reason):
            observe_composite_readback(baseline=baseline, attempt=wrong, target=target)
    with pytest.raises(ContourEvidenceError, match="process_mismatch"):
        observe_composite_readback(baseline=baseline, attempt=baseline, target=baseline)
    manifest = tmp_path / "evidence" / baseline.run_id / "manifest.json"
    before = observe_composite_readback(
        baseline=baseline, attempt=baseline, target=target
    )
    archived = manifest.rename(tmp_path / "interrupted.json")
    with pytest.raises(ContourEvidenceError, match="publication_incomplete"):
        observe_composite_readback(baseline=baseline, attempt=baseline, target=target)
    archived.rename(manifest)
    assert before == observe_composite_readback(
        baseline=baseline, attempt=baseline, target=target
    )
    (tmp_path / "gold").rename(tmp_path / "unavailable")
    with pytest.raises(ContourEvidenceError, match="gold: table_missing"):
        observe_composite_readback(baseline=baseline, attempt=baseline, target=target)


def test_composite_confirmed_empty_set_and_duplicate_keys(tmp_path: Path) -> None:
    target, baseline = _composite_baseline(tmp_path)
    a, b = _composite_rows()
    closed = [a | {"_is_current": False}]
    empty = _publish_target(
        tmp_path, "closed", closed, _composite_gold(closed), composite=True
    )
    report = observe_composite_readback(baseline=baseline, attempt=empty, target=target)
    assert isinstance(report["attempt"], dict)
    assert report["attempt"]["published_rows"] == 0
    assert report["attempt"]["current_rows"] == {"silver": 0, "gold": 0}
    duplicate = _publish_target(
        tmp_path, "duplicate", [a, b], _composite_gold([a, a]), composite=True
    )
    with pytest.raises(ContourEvidenceError, match="gold: duplicate_current_target_id"):
        observe_composite_readback(baseline=baseline, attempt=duplicate, target=target)


def test_composite_silver_requires_verified_source_and_agreed_aliases() -> None:
    from scripts.ops.target_classification_contour import _target_index

    row = _composite_rows()[0] | {"target_class_profile_sha256": _PROFILE}
    row["content_hash"] = composite_target_classification_hash(row)
    for patch, reason in (
        ({"target_classification_owner": "seed"}, "owner_mismatch"),
        ({SOURCE_HASH_FIELD: None}, "missing_source_hash"),
        ({SOURCE_HASH_FIELD: "b" * 64}, "content_hash_mismatch"),
        (
            {"effective_subclass_projection_version": "1.0.0"},
            "projection_version_mismatch",
        ),
    ):
        with pytest.raises(ContourEvidenceError, match=f"silver: {reason}"):
            _target_index([row | patch], "silver", _PROFILE, composite=True)
    qualified = row.copy()
    qualified["chembl.target.target_id"] = qualified.pop("target_id")
    qualified["content_hash"] = composite_target_classification_hash(qualified)
    assert _target_index(
        [qualified], "silver", _PROFILE, composite=True
    ) == _target_index([row], "silver", _PROFILE, composite=True)
    qualified["target_id"] = "CHEMBL2"
    qualified["content_hash"] = composite_target_classification_hash(qualified)
    with pytest.raises(ContourEvidenceError, match="silver: conflicting_target_id"):
        _target_index([qualified], "silver", _PROFILE, composite=True)


def _fixture_digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _synthetic_report(root: Path) -> dict[str, object]:
    """Replay both source fixtures and retain the actual four Delta receipts locally."""
    target, composite = _composite_baseline(root)
    changed = _swapped_rows(_target_rows())
    joined = _swapped_rows(_composite_rows(), composite=True)
    current = _publish_target(root / "target", "changed", changed, changed)
    merged = _publish_target(
        root, "changed", joined, _composite_gold(joined), composite=True
    )
    original = _target_rows()[::-1]
    restored = _composite_rows()[::-1]
    target_later = _publish_target(root / "target", "restored", original, original)
    composite_later = _publish_target(
        root, "restored", restored, _composite_gold(restored), composite=True
    )
    receipts = {
        "target_baseline": target,
        "target_attempt": current,
        "composite_baseline": composite,
        "composite_attempt": merged,
    }
    report = classification_change_report(**receipts, enabled=True)
    assert report and report["status"] == "observed", report
    assert report == classification_change_report(**receipts, enabled=True)
    assert report["baseline_promoted"] is False
    assert isinstance(report["attempts"], dict)
    for key, attempt in receipts.items():
        manifest = report["attempts"][key]
        assert manifest["publication_sha256"] == attempt.reference.sha256
        assert manifest["seal_sha256"] == attempt.seal_digest
        for layer in ("silver", "gold"):
            pin = getattr(attempt, layer)
            assert manifest[layer] == {"table_id": pin.table_id, "version": pin.version}
    journal = root / "journal.json"
    write_contour_report(report, journal)
    with pytest.raises(ContourEvidenceError, match="refusing to replace"):
        write_contour_report(report, journal)
    assert json.loads(journal.read_bytes()) == report

    recovery = classification_change_report(
        target_baseline=target,
        target_attempt=target_later,
        composite_baseline=composite,
        composite_attempt=composite_later,
    )
    assert recovery and recovery["status"] == "observed"
    assert recovery["summary"] == {
        "targets": 2,
        "flagged": [],
        "unchanged": ["CHEMBL1", "CHEMBL2"],
        "telemetry": {},
    }
    assert isinstance(recovery["attempts"], dict)
    for key in ("target_attempt", "composite_attempt"):
        for layer in ("silver", "gold"):
            assert recovery["attempts"][key][layer]["version"] == 2
    # Temporary roots and freshly generated Delta UUIDs differ across replays.
    for item in report["attempts"].values():
        del item["seal_sha256"]
        for layer in ("silver", "gold"):
            del item[layer]["table_id"]
    return {
        "issue": 14867,
        "parent": 14679,
        "scope": "synthetic_only",
        "production_admitted": False,
        "parent_acceptance": "NOT_RUN",
        "full_cycle_dependencies": [14627, 14628],
        "contracts": {
            "target": "3.7.0",
            "composite_gold": "1.7.0",
            "subclass_projection": "1.1.0",
        },
        "input_versions": {
            "target": "9c9428c7a8d3b3072074ff9113b4605b39f6291a",
            "composite": "704b9218b8c5a55af41f7267588b90375d8df7df",
        },
        "input_sha256": {
            "target": _fixture_digest(_target_rows()),
            "composite_silver": _fixture_digest(_composite_rows()),
            "composite_gold": _fixture_digest(_composite_gold(_composite_rows())),
        },
        "local_journal_only": ["seal_sha256", "silver.table_id", "gold.table_id"],
        "observation": report,
        "observation_sha256": _fixture_digest(report),
        "restored_version": 2,
        "restored_summary": recovery["summary"],
        "unassessed_ids": [],
    }


def test_classification_change_report_matches_synthetic_passport(
    tmp_path: Path,
) -> None:
    passport = _synthetic_report(tmp_path)
    path = (
        Path(__file__).resolve().parents[4]
        / "reports/evidence/target-gold-v13/target-readback-14867-synthetic.json"
    )
    assert passport == json.loads(path.read_bytes())
    report = passport["observation"]
    assert isinstance(report, dict)
    summary = report["summary"]
    assert (
        summary["targets"] == len(summary["flagged"]) + len(summary["unchanged"]) == 2
    )
    assert summary["flagged"] == ["CHEMBL1", "CHEMBL2"]
    expected = Counter(
        reason
        for comparisons in report["changes"].values()
        for entries in comparisons.values()
        for entry in entries
        for reason in entry["reasons"]
    )
    assert (
        expected
        == summary["telemetry"]
        == {
            "effective_class": 8,
            "effective_source": 4,
            "effective_subclasses": 4,
            "classification_evidence_refs": 3,
            "target_subclass_evidence": 4,
        }
    )
    for manifest in report["attempts"].values():
        assert manifest["published_rows"] == 2
        assert manifest["core_classified"] == manifest["projection_classified"] == 2
        assert manifest["current_rows"] == {"silver": 2, "gold": 2}


def test_classification_change_report_unavailable_and_disabled(tmp_path: Path) -> None:
    target, composite = _composite_baseline(tmp_path)
    receipts = {
        "target_baseline": target,
        "target_attempt": target,
        "composite_baseline": composite,
        "composite_attempt": composite,
    }
    for invalid, reason in (
        (None, "source_missing"),
        (replace(composite, silver=target.silver), "silver: table_id_mismatch"),
        (replace(composite, gold=None), "gold: source_missing"),
    ):
        report = classification_change_report(
            **(receipts | {"composite_attempt": invalid}), enabled=True
        )
        assert report and report["status"] == "unavailable"
        assert report["reason"] == reason and report["scope"] == "composite_attempt"
        assert not report["baseline_promoted"]
        assert not {"changes", "summary", "attempts"} & report.keys()
    manifest = tmp_path / "evidence" / composite.run_id / "manifest.json"
    moved = manifest.rename(tmp_path / "interrupted.json")
    assert classification_change_report(**receipts, enabled=False) is None
    interrupted = classification_change_report(**receipts, enabled=True)
    assert interrupted and interrupted["reason"] == "publication_incomplete"
    moved.rename(manifest)
    recovered = classification_change_report(**receipts, enabled=True)
    assert recovered and recovered["status"] == "observed"


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (None, "missing_kernel_evidence"),
        (b"{", "invalid_kernel_evidence"),
        (b"[]", "invalid_kernel_evidence"),
    ],
)
def test_classification_change_report_rejects_missing_or_broken_kernel_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: bytes | None, reason: str
) -> None:
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationArtifact,
    )

    from scripts.ops.target_classification_contour import _readback_decisions

    target, composite = _composite_baseline(tmp_path)
    intents = target.store._intents(target.run_id, target.attempt_id)
    batch, result = intents[0]
    artifacts = tuple(a for a in result.artifacts if a.name != "classification.json")
    if payload is not None:
        artifacts += (TargetClassificationArtifact("classification.json", payload),)
    intents[0] = batch, replace(result, artifacts=artifacts)
    monkeypatch.setattr(target.store, "_intents", lambda *args: intents)
    # A missing artifact at the counting boundary has a specific diagnosis.
    with pytest.raises(ContourEvidenceError, match=reason):
        _readback_decisions(target, {})
    # The full observer checks the publication first and stops even earlier.
    report = classification_change_report(
        target_baseline=target,
        target_attempt=target,
        composite_baseline=composite,
        composite_attempt=composite,
    )
    assert report and report["status"] == "unavailable"
    assert report["reason"] == "publication_incomplete"
    assert report["scope"] == "target_baseline"
    assert "summary" not in report


def test_classification_change_report_rejects_incompatible_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, composite = _composite_baseline(tmp_path)
    status = composite.store.inspect_run(
        run_id=composite.run_id, reference=composite.reference
    )
    for invalid, reason in (
        (replace(status, profile_sha256="a" * 64), "silver: profile_mismatch"),
        (replace(status, snapshot_manifest_sha256="a" * 64), "target_profile_mismatch"),
    ):
        monkeypatch.setattr(
            composite.store,
            "inspect_run",
            lambda *, snapshot=invalid, **kwargs: snapshot,
        )
        report = classification_change_report(
            target_baseline=target,
            target_attempt=target,
            composite_baseline=composite,
            composite_attempt=composite,
        )
        assert (
            report and report["status"] == "unavailable" and report["reason"] == reason
        )
        assert "changes" not in report


def test_classification_change_report_accepts_only_the_named_migration(
    tmp_path: Path,
) -> None:
    target, composite = _composite_baseline(tmp_path)

    def migrated(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        changed = []
        for row in rows:
            item = dict(row)
            if item.get("target_id") == "CHEMBL2":
                item["effective_source"] = "migrated"
            changed.append(item)
        return changed

    target_rows = migrated(_target_rows())
    composite_rows = migrated(_composite_rows())
    current = _publish_target(tmp_path / "target", "changed", target_rows, target_rows)
    merged = _publish_target(
        tmp_path,
        "changed",
        composite_rows,
        _composite_gold(composite_rows),
        composite=True,
    )
    receipts = {
        "target_baseline": target,
        "target_attempt": current,
        "composite_baseline": composite,
        "composite_attempt": merged,
    }
    flagged = classification_change_report(**receipts)
    assert flagged and flagged["status"] == "observed"
    assert flagged["summary"]["flagged"] == ["CHEMBL2"]
    assert flagged["summary"]["telemetry"] == {"effective_source": 4}
    allowed = {
        "version": "fixture-migration-v1",
        "allowed": [{"target_id": "CHEMBL2", "fields": ["effective_source"]}],
    }
    approved = classification_change_report(**receipts, approved_migration=allowed)
    assert approved and approved["status"] == "observed"
    assert approved["baseline_promoted"] is False
    assert approved["approved_migration"] == {
        "version": "fixture-migration-v1",
        "keys": ["CHEMBL2"],
    }
    assert approved["summary"]["telemetry"] == {}
    assert approved["summary"]["flagged"] == []
    assert approved["approved_changes"]
    partial = classification_change_report(
        **receipts,
        approved_migration={
            "version": "fixture-migration-v1",
            "allowed": [{"target_id": "CHEMBL1", "fields": ["effective_class"]}],
        },
    )
    assert partial and partial["summary"]["flagged"] == ["CHEMBL2"]
    assert partial["summary"]["telemetry"] == {"effective_source": 4}
    rejected = classification_change_report(
        **receipts, approved_migration={"allowed": allowed["allowed"]}
    )
    assert rejected and rejected["status"] == "unavailable"
    assert rejected["scope"] == "approved_migration"
    assert rejected["reason"] == "invalid_migration"
    assert rejected["baseline_promoted"] is False
