"""Batch lifecycle and observability tests for the parent stage (PARENT-06).

The parent recorder publishes one batch aggregate per committed batch id: a
retried batch never double-counts, and a chunked stream stays counted once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec
from uuid import UUID

import pytest

from bioetl.application.core.batch_metrics import BatchMetricsRecorderService
from bioetl.application.core.batch_transformer import BatchTransformer
from bioetl.application.core.batch_transformer_streaming import StreamingBatchProcessor
from bioetl.application.core.parent_structure import ParentService
from bioetl.application.core.record_processor_config import RecordProcessorConfig
from bioetl.application.observability.parent_structure_telemetry import (
    PARENT_BATCH_DURATION_METRIC,
    PARENT_RECORDS_METRIC,
    ParentStructureTelemetryRecorder,
)
from bioetl.domain.config import DQConfig
from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.context import PipelineContext
from bioetl.domain.error_classifier import ErrorClassifier
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureResult,
    ParentStructureStatus,
)
from bioetl.domain.ports import LoggerPort, MetricsPort
from bioetl.domain.types import BatchID, RunID, RunType

pytestmark = pytest.mark.unit


class _StubExtractor:
    """Return a prepared parent decision for each known structure."""

    def __init__(self, mapping: dict[str, ParentStructureResult]) -> None:
        """Keep the prepared decisions of the stubbed structures."""
        self._mapping = mapping

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        """Return the prepared decision for one structure."""
        return self._mapping[smiles]


@dataclass(slots=True)
class _ParentHarness:
    """Shared BatchTransformer setup for the parent batch lifecycle."""

    metrics: MagicMock
    transformer: BatchTransformer
    service: ParentService


def _cleaned_result() -> ParentStructureResult:
    """Return a confirmed parent decision with published identifiers."""
    return ParentStructureResult(
        status=ParentStructureStatus.CLEANED,
        policy_version="1.0.0",
        parent_isomeric_smiles="CCO",
        parent_canonical_smiles="CCO",
        was_neutralized=True,
    )


def _build_parent_harness() -> _ParentHarness:
    """Build one chembl BatchTransformer around a stub parent extractor."""
    policy = ParentStructurePolicy(enabled=True)
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl",
        metrics=metrics,
        logger=logger,
        policy=policy,
    )
    service = ParentService(
        policy=policy,
        extractor=_StubExtractor({"CCO": _cleaned_result()}),
        telemetry=telemetry,
    )
    batch_metrics = BatchMetricsRecorderService(
        metrics,
        "chembl_molecule",
        "incremental",
        parent_telemetry=telemetry,
    )
    quarantine_manager = MagicMock()
    quarantine_manager.quarantine_records = AsyncMock(return_value=0)
    quarantine_manager.quarantine_filtered_records = AsyncMock(return_value=0)

    async def _transform(
        _ctx: PipelineContext, record: dict[str, Any], index: int
    ) -> dict[str, Any]:
        fields = service.record_parent_fields(
            standardized=record["smiles"],
            fallback=None,
            fallback_source="canonical_smiles",
            index=index,
        )
        return {"entity_id": record["id"], **fields}

    transformer = BatchTransformer(
        context=PipelineContext(
            run_id=RunID(UUID(int=7)),
            run_type=RunType.INCREMENTAL,
            logger=logger,
            started_at=datetime(2026, 12, 13, tzinfo=UTC),
        ),
        config=RecordProcessorConfig(
            pipeline_name="chembl_molecule",
            provider="chembl",
            entity_type="molecule",
            silver_schema=None,
            gold_schema=None,
            dq_config=DQConfig(soft_fail_threshold=0.05, hard_fail_threshold=0.20),
            normalization_enabled=False,
        ),
        runtime={
            "error_classifier": ErrorClassifier(),
            "quarantine_manager": quarantine_manager,
            "batch_metrics": batch_metrics,
        },
        callbacks={
            "transform_callback": _transform,
            "gold_filter_callback": lambda _ctx, _rec: True,
            "gold_transform_callback": lambda _ctx, rec: rec,
        },
    )
    return _ParentHarness(
        metrics=metrics,
        transformer=transformer,
        service=service,
    )


def _record_calls(metrics: MagicMock) -> list[Any]:
    """Return the published parent record counters of one run."""
    return [
        call
        for call in metrics.increment_counter.call_args_list
        if call.args[0] == PARENT_RECORDS_METRIC
    ]


@pytest.mark.asyncio
async def test_parent_batch_publishes_one_aggregate_per_batch() -> None:
    """A committed batch publishes its parent outcomes exactly once."""
    harness = _build_parent_harness()
    batch_id = BatchID(UUID(int=8))
    records = [{"id": "m1", "smiles": "CCO"}, {"id": "m2", "smiles": "CCO"}]

    result = await harness.transformer.transform_batch(records, batch_id=batch_id)

    assert len(result.silver_records) == 2
    assert len(_record_calls(harness.metrics)) == 1
    harness.metrics.increment_counter.assert_any_call(
        PARENT_RECORDS_METRIC,
        2,
        {"provider": "chembl", "status": "cleaned"},
    )
    durations = harness.metrics.observe_histogram.call_args_list
    assert len(durations) == 1
    assert durations[0].args[0] == PARENT_BATCH_DURATION_METRIC
    assert durations[0].args[2] == {"provider": "chembl"}


@pytest.mark.asyncio
async def test_parent_batch_retry_does_not_double_count() -> None:
    """A repeated batch id keeps the published parent aggregate unchanged."""
    harness = _build_parent_harness()
    batch_id = BatchID(UUID(int=9))
    records = [{"id": "m1", "smiles": "CCO"}]

    await harness.transformer.transform_batch(records, batch_id=batch_id)
    await harness.transformer.transform_batch(records, batch_id=batch_id)

    assert len(_record_calls(harness.metrics)) == 1
    assert len(harness.metrics.observe_histogram.call_args_list) == 1


@pytest.mark.asyncio
async def test_chunked_stream_publishes_parent_outcomes_once() -> None:
    """A chunked stream commits one parent aggregate for the whole batch."""
    harness = _build_parent_harness()
    records = [{"id": "m1", "smiles": "CCO"}, {"id": "m2", "smiles": "CCO"}]

    results = [
        result
        async for result in StreamingBatchProcessor(
            transformer=harness.transformer
        ).process_in_chunks(records, BatchID(UUID(int=10)), chunk_size=1)
    ]

    assert sum(len(result.silver_records) for result in results) == 2
    assert len(_record_calls(harness.metrics)) == 1
    harness.metrics.increment_counter.assert_any_call(
        PARENT_RECORDS_METRIC,
        2,
        {"provider": "chembl", "status": "cleaned"},
    )
    assert len(harness.metrics.observe_histogram.call_args_list) == 1
