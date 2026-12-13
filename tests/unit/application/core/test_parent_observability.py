"""Batch lifecycle and observability tests for the parent stage (PARENT-06).

The parent recorder publishes one batch aggregate per committed batch id: a
retried batch never double-counts, and a chunked stream stays counted once.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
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
from bioetl.domain.types import BatchID, RunID, RunType

pytestmark = pytest.mark.unit


def _normalized_labels(name: str, labels: dict[str, str]) -> dict[str, str]:
    """Normalize metric labels through the infrastructure dispatch policy."""
    from bioetl.infrastructure.observability.prometheus_metric_label_dispatch import (
        normalize_metric_dispatch_labels,
    )

    return normalize_metric_dispatch_labels(name, labels)


@dataclass
class _RecordingMetrics:
    """Collect the published counters and histograms of one run."""

    counters: dict[tuple[str, tuple[tuple[str, str], ...]], int] = field(
        default_factory=lambda: defaultdict(int)
    )
    histograms: list[tuple[str, float, dict[str, str]]] = field(default_factory=list)
    gauges: list[tuple[str, float, dict[str, str]]] = field(default_factory=list)

    def increment_counter(self, name: str, value: int, labels: dict[str, str]) -> None:
        normalized = _normalized_labels(name, labels)
        key = (name, tuple(sorted(normalized.items())))
        self.counters[key] += value

    def observe_histogram(
        self, name: str, value: float, labels: dict[str, str]
    ) -> None:
        normalized = _normalized_labels(name, labels)
        self.histograms.append((name, value, dict(normalized)))

    def set_gauge(self, name: str, value: float, labels: dict[str, str]) -> None:
        self.gauges.append((name, value, dict(labels)))


@dataclass
class _RecordingLogger:
    """Collect the emitted log events of one run."""

    events: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)

    def debug(self, event: str, **kwargs: Any) -> None:
        self.events.append(("debug", event, kwargs))

    def info(self, event: str, **kwargs: Any) -> None:
        self.events.append(("info", event, kwargs))

    def warning(self, event: str, **kwargs: Any) -> None:
        self.events.append(("warning", event, kwargs))

    def error(self, event: str, **kwargs: Any) -> None:
        self.events.append(("error", event, kwargs))

    def exception(self, event: str, **kwargs: Any) -> None:
        self.events.append(("exception", event, kwargs))

    def bind(self, **kwargs: Any) -> _RecordingLogger:
        return self


class _StubExtractor:
    """Return a prepared parent decision for each known structure."""

    def __init__(self, mapping: dict[str, ParentStructureResult]) -> None:
        self._mapping = mapping

    def extract_parent(
        self, smiles: str, /, *, policy: ParentStructurePolicy
    ) -> ParentStructureResult:
        return self._mapping[smiles]


@dataclass(slots=True)
class _ParentHarness:
    """Shared BatchTransformer setup for the parent batch lifecycle."""

    metrics: _RecordingMetrics
    quarantine_manager: MagicMock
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
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    service = ParentService(
        policy=policy,
        extractor=_StubExtractor({"CCO": _cleaned_result()}),
        telemetry=telemetry,
    )
    batch_metrics = BatchMetricsRecorderService(
        metrics,  # type: ignore[arg-type]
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
            logger=logger,  # type: ignore[arg-type]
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
        quarantine_manager=quarantine_manager,
        transformer=transformer,
        service=service,
    )


@pytest.mark.asyncio
async def test_parent_batch_publishes_one_aggregate_per_batch() -> None:
    """A committed batch publishes its parent outcomes exactly once."""
    harness = _build_parent_harness()
    batch_id = BatchID(UUID(int=8))
    records = [{"id": "m1", "smiles": "CCO"}, {"id": "m2", "smiles": "CCO"}]

    result = await harness.transformer.transform_batch(records, batch_id=batch_id)

    assert len(result.silver_records) == 2
    assert (
        harness.metrics.counters[
            (
                PARENT_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "cleaned")),
            )
        ]
        == 2
    )
    durations = [
        item
        for item in harness.metrics.histograms
        if item[0] == PARENT_BATCH_DURATION_METRIC
    ]
    assert len(durations) == 1


@pytest.mark.asyncio
async def test_parent_batch_retry_does_not_double_count() -> None:
    """A repeated batch id keeps the published parent aggregate unchanged."""
    harness = _build_parent_harness()
    batch_id = BatchID(UUID(int=9))
    records = [{"id": "m1", "smiles": "CCO"}]

    await harness.transformer.transform_batch(records, batch_id=batch_id)
    await harness.transformer.transform_batch(records, batch_id=batch_id)

    assert (
        harness.metrics.counters[
            (
                PARENT_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "cleaned")),
            )
        ]
        == 1
    )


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
    assert (
        harness.metrics.counters[
            (
                PARENT_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "cleaned")),
            )
        ]
        == 2
    )
    durations = [
        item
        for item in harness.metrics.histograms
        if item[0] == PARENT_BATCH_DURATION_METRIC
    ]
    assert len(durations) == 1
