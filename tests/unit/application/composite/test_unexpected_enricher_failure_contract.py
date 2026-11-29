"""Unexpected provider errors retain optional/required enrichment semantics."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import polars as pl
import pytest

from bioetl.application.composite.coordinator import EnrichmentCoordinatorService
from bioetl.domain.composite import CompositeDQConfig, EnricherConfig
from bioetl.domain.exceptions.pipeline_shutdown import (
    PipelineShutdownError,
    ShutdownReason,
)
from tests.helpers.clock import fixed_test_clock

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize("required", [False, True])
async def test_shutdown_propagates_from_public_run_enrichers(required):
    error = PipelineShutdownError("stop", reason=ShutdownReason.USER_REQUESTED)
    runner = Mock()
    runner.run = AsyncMock(side_effect=error)
    factory = Mock(return_value=runner)
    coordinator = EnrichmentCoordinatorService(
        logger=Mock(), dq_config=CompositeDQConfig(), clock=fixed_test_clock()
    )
    enricher = EnricherConfig(
        pipeline="crossref_publication", join_keys=("doi",), required=required
    )
    keys = pl.DataFrame({"doi": ["10.1000/example"]})

    with pytest.raises(PipelineShutdownError) as caught:
        await coordinator.run_enrichers(keys, [enricher], frozenset(), factory)

    assert caught.value is error
    assert caught.value.reason is ShutdownReason.USER_REQUESTED
    runner.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_shutdown_drains_running_enricher_without_starting_queued():
    error = PipelineShutdownError("stop", reason=ShutdownReason.USER_REQUESTED)
    running = asyncio.Event()
    stopping = asyncio.Event()
    release = asyncio.Event()
    checkpoint = asyncio.Event()

    async def stop():
        await running.wait()
        stopping.set()
        raise error

    async def finish_batch():
        running.set()
        await release.wait()
        checkpoint.set()
        raise PipelineShutdownError("stop", reason=ShutdownReason.USER_REQUESTED)

    runners = {
        "stop": Mock(run=AsyncMock(side_effect=stop)),
        "running": Mock(run=AsyncMock(side_effect=finish_batch)),
    }
    factory = Mock(side_effect=lambda name, keys: runners[name])
    coordinator = EnrichmentCoordinatorService(
        logger=Mock(),
        dq_config=CompositeDQConfig(),
        max_concurrency=2,
        clock=fixed_test_clock(),
    )
    enrichers = [
        EnricherConfig(pipeline=name, join_keys=("doi",))
        for name in ("stop", "running", "queued")
    ]
    task = asyncio.create_task(
        coordinator.run_enrichers(
            pl.DataFrame({"doi": ["10.1000/example"]}), enrichers, frozenset(), factory
        )
    )
    await stopping.wait()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(PipelineShutdownError) as caught:
        await task
    assert caught.value is error
    assert checkpoint.is_set()
    assert [call.args[0] for call in factory.call_args_list] == ["stop", "running"]


@pytest.mark.asyncio
@pytest.mark.parametrize("required", [False, True])
async def test_unexpected_provider_exception_retains_failure_identity_and_reason(
    required,
):
    class ProviderUnexpectedError(Exception):
        pass

    error = ProviderUnexpectedError("upstream implementation failed")
    factory = Mock(side_effect=error)
    logger = Mock()
    coordinator = EnrichmentCoordinatorService(
        logger=logger, dq_config=CompositeDQConfig(), clock=fixed_test_clock()
    )
    enricher = EnricherConfig(
        pipeline="crossref_publication", join_keys=("doi",), required=required
    )
    keys = pl.DataFrame({"doi": ["10.1000/example"]})
    if required:
        with pytest.raises(ProviderUnexpectedError) as caught:
            await coordinator._run_single_enricher(enricher, keys, factory)
        assert caught.value is error
        log = logger.error
    else:
        result = await coordinator._run_single_enricher(enricher, keys, factory)
        assert result.status.value == "failed"
        assert result.error_message == str(error)
        log = logger.warning
    assert log.call_args.kwargs["reason_code"] == "unexpected_provider_error"
    factory.assert_called_once_with(enricher.pipeline, keys)
