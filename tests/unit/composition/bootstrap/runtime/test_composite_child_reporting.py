"""Composite children retain real terminal evidence before propagating failure."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from bioetl.application.services.execution.pipeline_run_context_service import (
    PipelineRunContextService,
)
from bioetl.application.services.execution.pipeline_run_execution_service import (
    PipelineRunExecutionService,
)
from bioetl.application.services.execution.pipeline_runner_models import (
    PipelineRunResult,
    RunOptions,
    RunResult,
)
from bioetl.application.services.execution.pipeline_runner_service import (
    PipelineRunnerService,
)
from bioetl.application.services.run_reports.observations import record_run_observation
from bioetl.composition.bootstrap.runtime.composite_child_runner import (
    ReportedChildRunner,
    build_reported_child_runner,
)
from bioetl.composition.bootstrap.runtime.pipeline_context_builder import (
    build_pipeline_context,
)
from bioetl.composition.factories.pipeline.runner import create_metrics_extractor
from bioetl.domain.exceptions.pipeline_shutdown import (
    CheckpointedShutdownError,
    PipelineShutdownError,
    ShutdownReason,
)
from bioetl.infrastructure.storage.run_report_store_adapter import (
    FileRunReportStoreAdapter,
)
from bioetl.infrastructure.time import SystemClock


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["success", "failure", "shutdown", "cancel", "constructor"]
)
async def test_terminal_child_report_survives_all_outcomes(
    tmp_path, monkeypatch, outcome
):
    clock = SystemClock()
    audit = MagicMock()
    audit.log_event = AsyncMock()
    service = PipelineRunnerService(
        runner_factory=MagicMock(),
        metrics_extractor=create_metrics_extractor(),
        logger=MagicMock(),
        metrics=MagicMock(),
        audit=audit,
        clock=clock,
        _context_service=PipelineRunContextService(),
        _execution_service=PipelineRunExecutionService(clock=clock),
        report_store=FileRunReportStoreAdapter(),
        report_root=tmp_path,
    )
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime.composite_child_runner.bootstrap_pipeline_runner_service",
        lambda: service,
    )
    options = RunOptions(
        limit=1000,
        skip_gold=True,
        ignore_yaml_filter=True,
        execution_context="dependency",
        multi_filter_ids={"target_id": ("CHEMBL1",), "component_id": ("2",)},
    )
    context = build_pipeline_context(
        "chembl_target",
        options,
        clock=clock,
        run_id=UUID("00000000-0000-0000-0000-000000000120"),
    )

    class Runner:
        run_id = str(context.run_id)
        shutdown_signal = None
        execution_metrics = {
            "records_fetched": 1,
            "records_bronze": 1,
            "records_silver": 1,
            "records_gold": 0,
            "records_quarantined": 0,
            "records_gold_excluded_by_contract": 0,
        }

        async def run(self):
            if outcome == "failure":
                raise ValueError("provider failed")
            if outcome == "shutdown":
                raise PipelineShutdownError("stop")
            if outcome == "cancel":
                raise asyncio.CancelledError()

    def builder(actual):
        assert actual.limit == 1000
        assert actual.skip_gold and actual.ignore_yaml_filter
        assert actual.execution_context.value == "dependency"
        assert actual.input_filter.multi_filter_ids == options.multi_filter_ids
        record_run_observation(
            "Provider", verdict="OK", reason="constructor_probe", facts={}
        )
        if outcome == "constructor":
            raise ValueError("bad construction")
        return Runner()

    runner = build_reported_child_runner(
        context=context, options=options, runner_builder=builder
    )
    if outcome == "success":
        await runner.run()
        assert runner.execution_metrics["records_silver"] == 1
    else:
        expected = {
            "failure": RuntimeError,
            "shutdown": PipelineShutdownError,
            "cancel": asyncio.CancelledError,
            "constructor": ValueError,
        }[outcome]
        with pytest.raises(expected):
            await runner.run()
    reports = [json.loads(p.read_text()) for p in tmp_path.rglob("*.json")]
    reports = [
        r for r in reports if r.get("schema_version") == "pipeline_run_report_v2"
    ]
    assert reports
    expected_status = (
        "success"
        if outcome == "success"
        else "shutdown"
        if outcome in {"cancel", "shutdown"}
        else "failed"
    )
    assert all(r["identity"]["status"] == expected_status for r in reports)
    assert all(r["identity"]["run_id"] == runner.run_id for r in reports)
    assert all(
        r["observations"]["Provider"]["reason"] == "constructor_probe" for r in reports
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error_type", "expected"),
    [
        (
            PipelineRunResult.SHUTDOWN,
            "CheckpointedShutdownError",
            CheckpointedShutdownError,
        ),
        (PipelineRunResult.SHUTDOWN, None, PipelineShutdownError),
        (PipelineRunResult.SHUTDOWN, "OtherError", PipelineShutdownError),
        (PipelineRunResult.FAILED, "CheckpointedShutdownError", RuntimeError),
    ],
)
async def test_child_shutdown_confirmation_only_for_matching_result(
    monkeypatch, status, error_type, expected
):
    result = RunResult(
        status=status,
        pipeline_name="child",
        run_id="id",
        run_type="incremental",
        error_type=error_type,
    )
    service = MagicMock()
    service.run = AsyncMock(return_value=result)
    context = MagicMock(pipeline_name="child", run_id="id")
    record = MagicMock()
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime.composite_child_runner.record_composite_child",
        record,
    )
    runner = ReportedChildRunner(context, RunOptions(), service, MagicMock())

    with pytest.raises(expected) as caught:
        await runner.run()

    assert type(caught.value) is expected
    if isinstance(caught.value, PipelineShutdownError):
        assert caught.value.reason is ShutdownReason.UNKNOWN
    record.assert_called_once_with(result)


@pytest.mark.asyncio
async def test_checkpointed_shutdown_does_not_hide_report_failure(monkeypatch):
    result = RunResult(
        status=PipelineRunResult.SHUTDOWN,
        pipeline_name="child",
        run_id="id",
        run_type="incremental",
        error_type="CheckpointedShutdownError",
        run_report_error="write failed",
    )
    service = MagicMock()
    service.run = AsyncMock(return_value=result)
    monkeypatch.setattr(
        "bioetl.composition.bootstrap.runtime.composite_child_runner.record_composite_child",
        MagicMock(),
    )
    runner = ReportedChildRunner(
        MagicMock(pipeline_name="child", run_id="id"),
        RunOptions(),
        service,
        MagicMock(),
    )
    with pytest.raises(RuntimeError, match="write failed"):
        await runner.run()
