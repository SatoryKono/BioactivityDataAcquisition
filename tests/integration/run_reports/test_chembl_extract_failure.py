"""A failed ChEMBL page keeps its transport evidence through JSON and the CLI."""

from __future__ import annotations

import json
from copy import deepcopy
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from bioetl.application.core.batch_execution import BatchExecutionContext
from bioetl.application.core.batch_extraction_loop_service import (
    BatchExtractionLoopService,
)
from bioetl.application.core.data_sources.subcellular_fraction import (
    SubcellularFractionDataSource,
)
from bioetl.application.core.lifecycle.shutdown import ShutdownSignal
from bioetl.application.services.execution._pipeline_runner_support import (
    build_pipeline_run_result,
    finalize_pipeline_run_report,
)
from bioetl.application.services.execution.pipeline_run_execution_service import (
    PipelineRunExecutionService,
)
from bioetl.application.services.run_reports.query import load_pipeline_report
from bioetl.domain.resilience import AdapterConfig, RetryConfig
from bioetl.infrastructure.adapters.chembl import ChemblAdapter
from bioetl.infrastructure.adapters.http.circuit_breaker import CircuitBreakerGuard
from bioetl.infrastructure.adapters.http.client import UnifiedHTTPClient
from bioetl.infrastructure.adapters.http.rate_limiter import TokenBucketRateLimiter
from bioetl.infrastructure.storage.run_report_store_adapter import (
    FileRunReportStoreAdapter,
)
from bioetl.interfaces.cli.commands.domains.run.result_presenter import echo_run_result
from bioetl.interfaces.http.run_report_ops import load_pipeline_run_report_payload
from tests.helpers.clock import FIXED_TEST_TIME, fixed_test_clock


def _check_legacy_report(report, root: Path, store: FileRunReportStoreAdapter) -> None:
    """Both readers must preserve an existing report without the new field."""
    legacy = deepcopy(report)
    del legacy["failure"]["last_attempt_outcome"]
    path = (
        root / "pipeline" / "chembl_target" / "test-target" / "pipeline-run-report.json"
    )
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    assert (
        load_pipeline_run_report_payload(
            root=root, pipeline_name="chembl_target", run_id="test-target"
        )
        == legacy
    )
    assert (
        load_pipeline_report(
            root=root, pipeline_name="chembl_target", run_id="test-target", store=store
        )
        == legacy
    )


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "scenario",
        "primed",
        "page",
        "sent",
        "status",
        "reason",
        "fetched",
        "bronze",
        "attempt",
    ),
    [
        ("first_page", 2, 0, 1, 500, "circuit_open", 0, 0, "http_response"),
        ("fraction", 0, 500, 3, 504, "circuit_open", 0, 0, "http_response"),
        ("second_page", 0, 500, 3, 500, "circuit_open", 500, 300, "http_response"),
        ("gateway", 0, 0, 3, 504, "circuit_open", 0, 0, "http_response"),
        ("disconnect", 0, 0, 3, 504, "circuit_open", 0, 0, "remote_protocol_error"),
        (
            "no_headers",
            0,
            500,
            1,
            None,
            "circuit_open",
            500,
            300,
            "remote_protocol_error",
        ),
        ("mixed", 1, 0, 2, 500, "circuit_open", 0, 0, "timeout"),
        ("before_send", 0, 0, 0, None, "circuit_open", 0, 0, None),
        ("before_params", 0, None, 0, None, "adapter_unhealthy", 0, 0, None),
        ("persist_failure", 0, None, 0, None, None, 0, 0, None),
    ],
)
async def test_page_failure_reaches_disk_and_cli(
    scenario,
    primed,
    page,
    sent,
    status,
    reason,
    fetched,
    bronze,
    attempt,
    tmp_path,
    capsys,
):
    # Stop on the first send of the second page to rule out a stale HTTP 200.
    guard = CircuitBreakerGuard(
        provider="chembl", failure_threshold=1 if scenario == "no_headers" else 3
    )
    limiter = TokenBucketRateLimiter(10000, 10)
    acquire = AsyncMock(wraps=limiter.acquire)
    limiter.acquire = acquire
    if scenario == "before_send":
        acquire.side_effect = guard.force_open
    if scenario == "before_params":
        guard.force_open()
    client = UnifiedHTTPClient(
        rate_limiter=limiter,
        circuit_breaker=guard,
        provider="chembl",
        logger=MagicMock(),
        retry_config=RetryConfig(max_attempts=5, base_delay=0.001, max_delay=0.01),
    )
    adapter = ChemblAdapter(
        http_client=client,
        logger=client.logger,
        adapter_config=AdapterConfig(page_size=500),
    )
    offsets = []

    def respond(request):
        if request.url.path == "/prime":
            return httpx.Response(500)
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        if scenario == "fraction":
            if offset:
                return httpx.Response(504)
            assays = [{"assay_subcellular_fraction": "cytosol"}] * 500
            return httpx.Response(
                200, json={"assays": assays, "page_meta": {"next": "/next"}}
            )
        if scenario in {"second_page", "persist_failure", "no_headers"} and offset == 0:
            rows = [{"target_chembl_id": f"CHEMBL{i}"} for i in range(500)]
            return httpx.Response(
                200, json={"targets": rows, "page_meta": {"next": "/next"}}
            )
        if scenario == "no_headers" or (scenario == "disconnect" and len(offsets) == 3):
            raise httpx.RemoteProtocolError("private transport detail", request=request)
        if scenario == "mixed" and len(offsets) == 2:
            raise httpx.ReadTimeout("private transport detail", request=request)
        code = 504 if scenario in {"gateway", "disconnect"} else 500
        return httpx.Response(code, text="private provider response")

    state = SimpleNamespace(
        records_fetched=0, records_bronze=0, records_silver=0, records_filtered_out=0
    )
    memory = MagicMock()
    memory.get_check_interval.return_value = 100
    memory.check_pressure.side_effect = lambda size, *_: size
    memory.maybe_recover.side_effect = lambda size: size
    entity = "subcellular_fraction" if scenario == "fraction" else "target"
    source = (
        SubcellularFractionDataSource(adapter) if scenario == "fraction" else adapter
    )
    loop = BatchExtractionLoopService(
        batch_processing_service=SimpleNamespace(
            extract_records=partial(source.fetch, entity)
        ),
        shutdown_signal=ShutdownSignal(),
        memory_manager=memory,
        progress_service=MagicMock(),
        checkpoint_recovery_service=AsyncMock(),
        checkpoint_interval=1000,
    )

    async def persist(records, _start_index):
        if scenario == "persist_failure":
            raise ValueError("write failed")
        state.records_bronze += len(records)

    async def run():
        await loop.run(
            BatchExecutionContext(limit=1000, query=None, offset=None, resume_offset=0),
            batch_size=300,
            process_batch=persist,
            progress_state=state,
        )

    runner = SimpleNamespace(run=run)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client._client = transport
        for _ in range(primed):
            with pytest.raises(httpx.HTTPStatusError):
                await client.get_once("https://example.test/prime")
        outcome = await PipelineRunExecutionService(clock=fixed_test_clock()).execute(
            runner=runner,
            run_logger=MagicMock(),
            metrics_extractor=SimpleNamespace(extract_metrics=lambda _: vars(state)),
        )
    store = FileRunReportStoreAdapter()
    result = build_pipeline_run_result(
        outcome=outcome,
        runner=runner,
        pipeline_name=f"chembl_{entity}",
        run_id="test-target",
        run_type="backfill",
        started_at=FIXED_TEST_TIME,
        store=store,
        write_report=False,
    )
    result = finalize_pipeline_run_report(
        result=result, report_root=tmp_path, store=store
    )
    assert result.run_report_error is None
    report = json.loads(Path(result.run_report_json_path).read_text(encoding="utf-8"))
    failure = report["failure"]
    if scenario == "persist_failure":
        assert failure["failed_stage"] is None
        assert failure["error_type"] == "ValueError"
        assert "requests_sent" not in failure
        assert "last_attempt_outcome" not in failure
        assert "quarantine" in failure["exit_hint"]
        echo_run_result(result)
        captured = capsys.readouterr()
        assert "write failed" in captured.err and "Page offset" not in captured.out
        return
    assert failure["error_type"] == (
        "CriticalError" if scenario == "before_params" else "ServiceUnavailableError"
    )
    assert failure["failed_stage"] == "extract"
    assert failure["page_offset"] == page
    assert failure["requests_sent"] == sent == offsets.count(page)
    assert failure["last_http_status"] == status
    assert failure["last_attempt_outcome"] == attempt
    if scenario == "mixed":
        _check_legacy_report(report, tmp_path / "legacy", store)
    assert failure["terminal_reason"] == reason
    assert failure["circuit_state"] == "OPEN"
    expected_retries = max(0, sent - 1)
    assert failure["retries_scheduled"] == expected_retries
    waits = [
        call
        for call in client.logger.info.call_args_list
        if call.args[0] == "http_retry_wait"
    ]
    assert len(waits) == expected_retries
    assert acquire.await_count == primed + len(offsets) + (scenario == "before_send")
    if reason == "circuit_open":
        assert failure["circuit_cooldown_seconds"] > 0
        assert failure["probe_delay_seconds"] == failure["circuit_cooldown_seconds"]
        assert "single recovery probe" in failure["exit_hint"]
        assert "Retry-After (if present)" in failure["exit_hint"]
    assert failure["provider_retry_after_seconds"] is None
    assert failure["records_fetched"] == fetched
    assert failure["records_bronze"] == bronze
    assert failure["records_silver"] == failure["records_gold"] == 0
    if scenario in {"second_page", "no_headers"}:
        extract = next(row for row in report["funnel"] if row["stage_id"] == "extract")
        assert (extract["records_in"], extract["records_out"]) == (fetched, bronze)
        assert extract["unaccounted"] == fetched - bronze
        assert extract["balance_status"] == "DEGRADED"
    md = Path(result.run_report_markdown_path).read_text(encoding="utf-8")
    assert "terminal_reason" in md and reason in md

    echo_run_result(result)
    captured = capsys.readouterr()
    if scenario == "fraction":
        for output in (failure["exit_hint"], captured.out):
            assert "restart the assay scan from the beginning" in output
            assert "snapshot or row order" in output
            assert "Resume the pending request" not in output
    assert "Failed stage: extract" in captured.out
    assert f"Requests sent: {sent}" in captured.out
    assert f"Retries scheduled: {expected_retries}" in captured.out
    assert ("Last attempt outcome:" in captured.out) == (attempt is not None)
    if attempt is not None:
        assert f"Last attempt outcome: {attempt}" in captured.out
    assert f"Terminal reason: {reason}" in captured.out
    assert ("Earliest probe delay" in captured.out) == (reason == "circuit_open")
    assert f"Bronze={bronze}" in captured.out
    assert ("Page offset:" in captured.out) == (page is not None)
    assert ("Last HTTP status:" in captured.out) == (status is not None)
    if page is not None:
        assert f"Page offset: {page}" in captured.out
    if status is not None:
        assert f"Last HTTP status: {status}" in captured.out
    for output in (json.dumps(report), md, captured.out, captured.err):
        assert "private" not in output
    for output in (json.dumps(failure), captured.out, captured.err):
        assert "https://" not in output
