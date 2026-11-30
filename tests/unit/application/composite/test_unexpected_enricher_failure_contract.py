"""Unexpected provider errors retain optional/required enrichment semantics."""

from __future__ import annotations

import asyncio
import signal
from unittest.mock import AsyncMock, Mock

import polars as pl
import pytest

from bioetl.application.composite.coordinator import EnrichmentCoordinatorService
from bioetl.domain.composite import CompositeDQConfig, EnricherConfig
from bioetl.domain.exceptions.pipeline_shutdown import (
    CheckpointedShutdownError,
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
@pytest.mark.parametrize(
    ("outcome", "simultaneous"),
    [
        ("checkpointed", False),
        ("lock-lost", False),
        ("provider-error", False),
        ("lock-lost", True),
    ],
)
async def test_signal_drains_active_enricher_and_does_not_start_waiting_enricher(
    outcome,
    simultaneous,
):
    active = asyncio.Event()
    notified = asyncio.Event()
    finish = asyncio.Event()
    first = Mock()
    second = Mock()
    error = CheckpointedShutdownError(reason=ShutdownReason.SIGNAL_SIGINT)
    lock_lost = PipelineShutdownError("lock lost", reason=ShutdownReason.LOCK_LOST)

    async def first_run() -> None:
        await active.wait()
        handler = signal.getsignal(signal.SIGINT)
        assert callable(handler)
        handler(signal.SIGINT, None)
        if simultaneous:
            finish.set()
        notified.set()
        raise error

    async def second_run() -> None:
        active.set()
        await finish.wait()
        if outcome == "lock-lost":
            raise lock_lost
        if outcome == "provider-error":
            raise RuntimeError("provider write failed")
        raise CheckpointedShutdownError(reason=ShutdownReason.SIGNAL_SIGINT)

    first.run = AsyncMock(side_effect=first_run)
    second.run = AsyncMock(side_effect=second_run)
    factory = Mock(
        side_effect={
            "crossref_publication": first,
            "pubmed_publication": second,
        }.__getitem__
    )
    coordinator = EnrichmentCoordinatorService(
        logger=Mock(),
        dq_config=CompositeDQConfig(),
        max_concurrency=2,
        clock=fixed_test_clock(),
    )
    enrichers = [
        EnricherConfig(pipeline=pipeline, join_keys=("doi",), required=False)
        for pipeline in (
            "crossref_publication",
            "pubmed_publication",
            "openalex_publication",
        )
    ]
    keys = pl.DataFrame({"doi": ["10.1000/example"]})

    def make_runner(pipeline, _keys):
        return factory(pipeline)

    run = asyncio.create_task(
        coordinator.run_enrichers(keys, enrichers, frozenset(), make_runner)
    )
    try:
        await asyncio.wait_for(notified.wait(), timeout=2)
        if not simultaneous:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(run), timeout=0.05)
    finally:
        finish.set()

    with pytest.raises(PipelineShutdownError) as caught:
        await asyncio.wait_for(run, timeout=2)
    if outcome == "checkpointed":
        assert caught.value is error
    elif outcome == "lock-lost":
        assert caught.value is lock_lost
    else:
        assert type(caught.value) is PipelineShutdownError
        assert "provider write failed" in str(caught.value)
    assert factory.call_count == 2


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
