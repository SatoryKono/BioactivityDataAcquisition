# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Unit tests for stage accounting and pipeline report builder."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit

import json
from pathlib import Path
from typing import cast

from bioetl.domain.ports import StageAccountingPort
from bioetl.domain.run_reports.accounting import StageAccountingAccumulator
from bioetl.domain.run_reports.models import StageId, TrackingCoverage
from bioetl.domain.run_reports.pipeline_report_assembly import build_pipeline_run_report
from bioetl.domain.run_reports.reason_catalog import default_reason_catalog
from bioetl.domain.run_reports.workflow_report_assembly import build_workflow_run_report


def test_conservation_invariant_ok() -> None:
    acc = StageAccountingAccumulator()
    acc.record_in(StageId.SILVER.value, 100)
    acc.record_out(StageId.SILVER.value, 70)
    acc.record_removal(
        StageId.SILVER.value,
        outcome="filtered_out",
        reason_code="structural_policy_required_missing",
        count=20,
    )
    acc.record_removal(
        StageId.SILVER.value,
        outcome="quarantined",
        reason_code="SCHEMA_VALIDATION_FAILURE",
        count=10,
    )
    layers = acc.snapshot_layers_from_metrics(
        {
            "records_bronze": 100,
            "records_silver": 70,
            "records_gold": 0,
            "records_filtered_out": 20,
            "records_quarantined": 10,
        }
    )
    funnel = acc.snapshot_funnel(layers)
    silver = next(row for row in funnel if row.stage_id == "silver")
    assert silver.records_in == silver.records_out + silver.removed_total
    assert silver.unaccounted == 0
    assert silver.balance_status.value == "OK"


@pytest.mark.parametrize(
    ("fetched", "bronze", "full_tracking", "balance", "unaccounted"),
    [
        (500, 0, False, "DEGRADED", 500),
        (18, 0, False, "DEGRADED", 18),
        (20, 0, False, "DEGRADED", 20),
        (500, 20, False, "DEGRADED", 480),
        (500, 0, True, "FAILING", 500),
        (500, 500, False, "OK", 0),
        (0, 0, False, "OK", 0),
        (500, None, False, "UNKNOWN", 0),
        (None, 0, False, "UNKNOWN", 0),
    ],
)
def test_extract_balance_preserves_fetched_and_written_evidence(
    fetched: int | None,
    bronze: int | None,
    full_tracking: bool,
    balance: str,
    unaccounted: int,
) -> None:
    accounting = StageAccountingAccumulator() if full_tracking else None
    if accounting is not None:
        accounting.mark_instrumented(StageId.EXTRACT.value)
    metrics = {
        key: value
        for key, value in (("records_fetched", fetched), ("records_bronze", bronze))
        if value is not None
    }
    report = build_pipeline_run_report(
        identity={"status": "failed"}, metrics=metrics, accounting=accounting
    )
    extract = next(row for row in report.funnel if row.stage_id == StageId.EXTRACT)
    assert (extract.records_in, extract.records_out) == (fetched or 0, bronze or 0)
    assert extract.balance_status.value == balance
    assert extract.unaccounted == unaccounted
    assert report.identity["status"] == "failed"


def test_extract_balance_accepts_instrumented_bronze_when_metric_is_absent() -> None:
    accounting = StageAccountingAccumulator()
    accounting.mark_instrumented(StageId.BRONZE.value)
    accounting.record_out(StageId.BRONZE.value, 20)
    report = build_pipeline_run_report(
        identity={"status": "failed"},
        metrics={"records_fetched": 500},
        accounting=accounting,
    )
    extract = next(row for row in report.funnel if row.stage_id == StageId.EXTRACT)
    assert extract.records_out == report.layers.bronze_records == 20
    assert extract.unaccounted == 480
    assert extract.balance_status.value == "DEGRADED"


def test_unknown_reason_maps_to_catalog_unknown() -> None:
    acc = StageAccountingAccumulator()
    acc.record_removal(
        StageId.SILVER.value,
        outcome="quarantined",
        reason_code="totally_unknown_xyz",
        count=3,
    )
    assert acc.unmapped_reason_count >= 1
    top = acc.top_reasons()
    assert top[0]["reason_code"] == default_reason_catalog().unknown_code
    assert top[0]["count"] == 3


def test_accumulator_satisfies_stage_accounting_port() -> None:
    port = cast(StageAccountingPort, StageAccountingAccumulator())
    port.record_in(StageId.SILVER.value, 2)
    port.record_out(StageId.SILVER.value, 2)
    layers = port.snapshot_layers_from_metrics({"records_bronze": 2})
    assert port.snapshot_funnel(layers)[2].records_in == 2


def test_sample_refs_are_unique_and_bounded() -> None:
    acc = StageAccountingAccumulator()
    for index in range(30):
        acc.record_removal(
            StageId.SILVER.value,
            outcome="quarantined",
            reason_code="SCHEMA_VALIDATION_FAILURE",
            sample_ref=f"id-{index % 25}",
        )
    layers = acc.snapshot_layers_from_metrics({})
    silver = acc.snapshot_funnel(layers)[2]
    samples = silver.removals[0].sample_refs
    assert len(samples) == 20
    assert len(set(samples)) == 20


def test_overcount_is_failing_not_silently_balanced() -> None:
    acc = StageAccountingAccumulator()
    acc.record_in(StageId.SILVER.value, 5)
    acc.record_out(StageId.SILVER.value, 6)
    layers = acc.snapshot_layers_from_metrics({})
    silver = acc.snapshot_funnel(layers)[2]
    assert silver.balance_status.value == "FAILING"


def test_over_accounted_removals_stay_failing_without_clamp() -> None:
    """Mapped removals above the layer budget must not be silently repaired."""
    acc = StageAccountingAccumulator()
    acc.mark_instrumented(StageId.SILVER.value)
    acc.record_in(StageId.SILVER.value, 1)
    acc.record_out(StageId.SILVER.value, 0)
    acc.record_removal(
        StageId.SILVER.value,
        outcome="filtered_out",
        reason_code="required_field_missing",
        count=1,
    )
    acc.record_removal(
        StageId.SILVER.value,
        outcome="filtered_out",
        reason_code="FILTERED_OUT_SILVER",
        count=1,
    )
    layers = acc.snapshot_layers_from_metrics(
        {"records_bronze": 1, "records_filtered_out": 1}
    )
    assert layers.silver_filtered_out == 2
    silver = acc.snapshot_funnel(layers)[2]
    assert sum(r.count for r in silver.removals) == 2
    assert silver.removed_total == 2
    assert silver.removed_total == sum(r.count for r in silver.removals)
    assert silver.balance_status.value == "FAILING"


def test_gold_layer_defaults_repair_bucket_overcount() -> None:
    """Coarse gold_written repairs inflated batch records_out when removals match."""
    acc = StageAccountingAccumulator()
    acc.record_in(StageId.GOLD.value, 1000)
    acc.record_out(StageId.GOLD.value, 1976)
    acc.record_removal(
        StageId.GOLD.value,
        outcome="excluded_by_contract",
        reason_code="gold_contract_schema_failure",
        count=12,
        sample_ref="assay-1",
    )
    layers = acc.snapshot_layers_from_metrics(
        {
            "records_bronze": 1000,
            "records_silver": 1000,
            "records_gold": 988,
            "records_gold_excluded_by_contract": 12,
        }
    )
    gold = next(row for row in acc.snapshot_funnel(layers) if row.stage_id == "gold")
    assert gold.records_in == 1000
    assert gold.records_out == 988
    assert gold.removed_total == 12
    assert gold.balance_status.value == "OK"
    assert gold.removals[0].sample_refs == ("assay-1",)


def test_pipeline_report_builder_from_instrumented_accounting() -> None:
    acc = StageAccountingAccumulator()
    acc.record_in(StageId.EXTRACT.value, 1000)
    acc.record_out(StageId.EXTRACT.value, 1000)
    acc.record_in(StageId.BRONZE.value, 1000)
    acc.record_out(StageId.BRONZE.value, 1000)
    acc.record_in(StageId.SILVER.value, 1000)
    acc.record_out(StageId.SILVER.value, 850)
    acc.record_removal(
        StageId.SILVER.value,
        outcome="filtered_out",
        reason_code="structural_policy_required_missing",
        count=80,
    )
    acc.record_removal(
        StageId.SILVER.value,
        outcome="quarantined",
        reason_code="SCHEMA_VALIDATION_FAILURE",
        count=50,
    )
    acc.record_removal(
        StageId.SILVER.value,
        outcome="deduplicated",
        reason_code="DEDUP_KEY_COLLISION",
        count=20,
    )
    acc.record_in(StageId.GOLD.value, 850)
    acc.record_out(StageId.GOLD.value, 820)
    acc.record_removal(
        StageId.GOLD.value,
        outcome="excluded_by_contract",
        reason_code="gold_contract_required_failure",
        count=30,
    )

    report = build_pipeline_run_report(
        identity={
            "run_id": "run-1",
            "pipeline_name": "chembl_activity",
            "run_type": "incremental",
            "status": "success",
        },
        metrics={
            "records_fetched": 1000,
            "records_bronze": 1000,
            "records_silver": 850,
            "records_gold": 820,
            "records_filtered_out": 80,
            "records_quarantined": 50,
            "records_gold_excluded_by_contract": 30,
        },
        accounting=acc,
    )
    payload = report.to_dict()
    assert payload["schema_version"] == "pipeline_run_report_v2"
    assert payload["layers"]["bronze_records"] == 1000
    silver = next(row for row in payload["funnel"] if row["stage_id"] == "silver")
    assert silver["removed_total"] == 150
    assert len(silver["removals"]) == 3
    assert report.tracking_coverage in {
        TrackingCoverage.FULL,
        TrackingCoverage.PARTIAL,
    }


def test_workflow_report_extracted_rollup() -> None:
    report = build_workflow_run_report(
        identity={
            "workflow_name": "demo",
            "status": "success",
            "workflow_run_id": "wf-1",
        },
        plan_steps=[
            {
                "step_id": "seed",
                "kind": "pipeline",
                "pipeline_name": "chembl_activity",
                "depends_on": [],
            },
            {
                "step_id": "dep",
                "kind": "pipeline",
                "pipeline_name": "chembl_assay",
                "depends_on": ["seed"],
            },
        ],
        execution_steps=[
            {
                "step_id": "seed",
                "kind": "pipeline",
                "pipeline_name": "chembl_activity",
                "status": "success",
                "records_extracted": 1000,
                "records_silver": 850,
            },
            {
                "step_id": "dep",
                "kind": "pipeline",
                "pipeline_name": "chembl_assay",
                "status": "success",
                "records_extracted": 200,
                "records_silver": 190,
            },
        ],
    )
    payload = report.to_dict()
    assert payload["schema_version"] == "workflow_run_report_v1"
    assert payload["totals"]["records_extracted_sum"] == 1200
    assert payload["totals"]["steps_succeeded"] == 2
    assert payload["index"]["chembl_activity"]["records_extracted"] == 1000


def test_workflow_report_reconciliation_totals_are_additive() -> None:
    report = build_workflow_run_report(
        identity={
            "workflow_name": "demo",
            "status": "success",
            "workflow_run_id": "wf-1",
        },
        plan_steps=[
            {
                "step_id": "reconcile",
                "kind": "transform",
                "depends_on": [],
            }
        ],
        execution_steps=[
            {
                "step_id": "reconcile",
                "kind": "transform",
                "status": "success",
                "gold_excluded_by_contract": 2,
                "payload": {
                    "transform_name": "reconcile_foreign_keys",
                    "records_gold": 10,
                    "source_layer": "gold",
                    "source_table": "activity",
                    "source_scope": "all_current",
                    "mutation_mode": "gold_scd2_expiry",
                    "orphan_rows_deleted": 3,
                    "source_snapshot": {
                        "physical_rows": 13,
                        "current_rows": 10,
                    },
                },
            }
        ],
    )
    totals = report.to_dict()["totals"]
    assert totals["written_by_pipeline"] == 10
    assert totals["contract_excluded"] == 2
    assert totals["reconciliation_deactivated"] == 3
    assert totals["final_current_by_table"] == {"activity": 10}
    assert totals["historical_by_table"] == {"activity": 3}
    assert (
        totals["historical_by_table"]["activity"]
        + totals["final_current_by_table"]["activity"]
        == 13
    )


def test_golden_pipeline_fixture_shape() -> None:
    path = (
        Path(__file__).resolve().parents[3]
        / "fixtures"
        / "reports"
        / "pipeline_run_report_golden.json"
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "pipeline_run_report_v1"
    assert payload["funnel"][2]["stage_id"] == "silver"
    assert payload["funnel"][2]["removed_total"] == 150


def test_chembl_assay_backfill_fixture_accounting() -> None:
    path = (
        Path(__file__).resolve().parents[3]
        / "fixtures"
        / "reports"
        / "chembl_assay_backfill_run_report_golden.json"
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    layers = payload["layers"]
    assert payload["identity"]["pipeline_name"] == "chembl_assay"
    assert payload["identity"]["run_type"] == "backfill"
    assert layers["bronze_records"] == 1000
    assert layers["silver_valid"] == 1000
    assert layers["gold_written"] == 983
    assert layers["gold_excluded_by_contract"] == 17
    assert layers["silver_quarantined"] == 0
    assert layers["gold_quarantined"] == 0
    assert layers["gold_written"] + layers["gold_excluded_by_contract"] == 1000
