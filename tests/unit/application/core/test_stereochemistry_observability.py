"""Observability, retry-boundary, DQ/quarantine, and null-semantics tests for STEREO-05."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from bioetl.application.core.batch_metrics import BatchMetricsRecorderService
from bioetl.application.core.batch_transformer import (
    BatchTransformer,
    StreamingBatchProcessor,
)
from bioetl.application.core.record_processor_config import RecordProcessorConfig
from bioetl.application.core.stereochemistry import (
    STEREOCHEMISTRY_BATCH_DURATION_METRIC,
    STEREOCHEMISTRY_RECORDS_METRIC,
    STEREOCHEMISTRY_STATE_EVENTS_METRIC,
    StereochemistryBatchMetricsService,
    StereochemistryService,
    record_stereochemistry_mode_state,
)
from bioetl.domain.config import DQConfig
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.domain.context import PipelineContext
from bioetl.domain.error_classifier import ErrorClassifier
from bioetl.domain.exceptions.data_quality import DataQualityThresholdError
from bioetl.domain.normalization.chemical_standardization_contract import (
    EnantiomerCountResult,
    StereochemistryStatus,
)
from bioetl.domain.types import BatchID, RunID, RunType

pytestmark = pytest.mark.unit


@dataclass
class _RecordingMetrics:
    counters: dict[tuple[str, tuple[tuple[str, str], ...]], int] = field(
        default_factory=lambda: defaultdict(int)
    )
    histograms: list[tuple[str, float, dict[str, str]]] = field(default_factory=list)
    gauges: list[tuple[str, float, dict[str, str]]] = field(default_factory=list)

    def increment_counter(self, name: str, value: int, labels: dict[str, str]) -> None:
        key = (name, tuple(sorted(labels.items())))
        self.counters[key] += value

    def observe_histogram(
        self, name: str, value: float, labels: dict[str, str]
    ) -> None:
        self.histograms.append((name, value, dict(labels)))

    def set_gauge(self, name: str, value: float, labels: dict[str, str]) -> None:
        self.gauges.append((name, value, dict(labels)))


@dataclass
class _RecordingLogger:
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


class _StubCalculator:
    def __init__(self, mapping: dict[str, EnantiomerCountResult | Exception]) -> None:
        self._mapping = mapping

    def count_enantiomers(
        self, smiles: str, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        outcome = self._mapping[smiles]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _enabled_policy() -> StereoPolicy:
    return StereoPolicy(enabled=True, policy_version="1.0.0")


def test_exact_status_accounting_warning_logs_and_null_semantics() -> None:
    """Every StereochemistryStatus is accounted accurately with strict null semantics and no SMILES in logs."""
    policy = _enabled_policy()
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = StereochemistryBatchMetricsService(
        provider="chembl",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    telemetry.attach_runtime(logger=logger, metrics=metrics)  # type: ignore[arg-type]

    chiral_smiles = "CC(O)CC"
    achiral_smiles = "CCO"
    limit_smiles = "CC(O)C(O)C(O)C(O)C(O)C(O)C(O)C(O)C"
    invalid_smiles = "NOT_A_VALID_SMILES_TOKEN"
    unavailable_smiles = "C[C@H](F)Cl"

    calc = _StubCalculator(
        {
            chiral_smiles: EnantiomerCountResult(
                status=StereochemistryStatus.COMPUTED,
                policy_version=policy.policy_version,
                enantiomer_pairs=1,
                chiral_isomers=2,
                achiral_isomers=0,
            ),
            achiral_smiles: EnantiomerCountResult(
                status=StereochemistryStatus.ACHIRAL,
                policy_version=policy.policy_version,
                enantiomer_pairs=0,
                chiral_isomers=0,
                achiral_isomers=1,
            ),
            limit_smiles: EnantiomerCountResult(
                status=StereochemistryStatus.LIMIT_EXCEEDED,
                policy_version=policy.policy_version,
                warnings=("enumeration_upper_bound",),
            ),
            invalid_smiles: EnantiomerCountResult(
                status=StereochemistryStatus.INVALID_SMILES,
                policy_version=policy.policy_version,
                warnings=("invalid_smiles",),
            ),
            unavailable_smiles: EnantiomerCountResult(
                status=StereochemistryStatus.TOOLKIT_UNAVAILABLE,
                policy_version=policy.policy_version,
                warnings=("rdkit_unavailable",),
            ),
        }
    )
    service = StereochemistryService(
        policy=policy, calculator=calc, telemetry=telemetry
    )

    inputs: list[tuple[int, str | None]] = [
        (0, chiral_smiles),
        (1, achiral_smiles),
        (2, limit_smiles),
        (3, invalid_smiles),
        (4, None),
        (5, unavailable_smiles),
    ]
    telemetry.begin_batch()
    rows = [
        service.record_fields(
            standardized=smiles,
            fallback=None,
            fallback_source="canonical_smiles",
            index=idx,
        )
        for idx, smiles in inputs
    ]
    telemetry.commit_batch(BatchID(UUID(int=1)))

    # Verify strict null semantics: zero != null; non-computable statuses carry null counts.
    assert rows[0]["enantiomer_pairs"] == 1
    assert rows[0]["achiral_isomers"] == 0
    assert rows[1]["enantiomer_pairs"] == 0
    assert rows[1]["chiral_isomers"] == 0
    assert rows[1]["achiral_isomers"] == 1
    for row, expected_status in (
        (rows[2], "limit_exceeded"),
        (rows[3], "invalid_smiles"),
        (rows[4], "missing_structure"),
        (rows[5], "toolkit_unavailable"),
    ):
        assert row["stereochemistry_status"] == expected_status
        assert row["enantiomer_pairs"] is None
        assert row["chiral_isomers"] is None
        assert row["achiral_isomers"] is None
    assert rows[4]["stereochemistry_input_source"] is None
    assert rows[3]["stereochemistry_input_source"] == "standardized_isomeric_smiles"

    # Verify exact 1:1 status counts for all 6 StereochemistryStatus values.
    for status in StereochemistryStatus:
        key = (
            STEREOCHEMISTRY_RECORDS_METRIC,
            (("provider", "chembl"), ("status", status.value)),
        )
        assert metrics.counters[key] == 1

    # Verify batch duration histogram emitted once with provider label only.
    duration_obs = [
        item
        for item in metrics.histograms
        if item[0] == STEREOCHEMISTRY_BATCH_DURATION_METRIC
    ]
    assert len(duration_obs) == 1
    assert duration_obs[0][2] == {"provider": "chembl"}
    assert duration_obs[0][1] >= 0.0

    # Verify policy and warning logs never leak SMILES payloads.
    serialized_logs = repr(logger.events)
    for raw_smiles in (
        chiral_smiles,
        achiral_smiles,
        limit_smiles,
        invalid_smiles,
        unavailable_smiles,
    ):
        assert raw_smiles not in serialized_logs
    assert any(
        event == "stereochemistry_policy_active" for _, event, _ in logger.events
    )
    assert any(
        event == "stereochemistry_calculation_warning" for _, event, _ in logger.events
    )


def test_distinct_signals_for_disabled_missing_rdkit_and_adapter_failure() -> None:
    """Disabled calculation, missing RDKit, and adapter exceptions emit distinct state signals."""
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    policy = _enabled_policy()

    # 1. Disabled calculation signal
    record_stereochemistry_mode_state(
        provider="pubchem",
        state="disabled",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
    )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", "pubchem"), ("state", "disabled")),
            )
        ]
        == 1
    )

    # 2. Missing RDKit (toolkit_unavailable) signal
    telemetry_unavailable = StereochemistryBatchMetricsService(
        provider="pubchem",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    calc_unavailable = _StubCalculator(
        {
            "CCO": EnantiomerCountResult(
                status=StereochemistryStatus.TOOLKIT_UNAVAILABLE,
                policy_version=policy.policy_version,
                warnings=("rdkit_unavailable",),
            )
        }
    )
    service_unavailable = StereochemistryService(
        policy=policy,
        calculator=calc_unavailable,
        telemetry=telemetry_unavailable,
    )
    telemetry_unavailable.begin_batch()
    service_unavailable.record_fields(
        standardized="CCO", fallback=None, fallback_source="isomeric_smiles", index=0
    )
    telemetry_unavailable.commit_batch(BatchID(UUID(int=1)))
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", "pubchem"), ("state", "toolkit_unavailable")),
            )
        ]
        == 1
    )

    assert (
        "warning",
        "stereochemistry_toolkit_unavailable",
        {
            "provider": "pubchem",
            "state": "toolkit_unavailable",
            "policy_version": policy.policy_version,
        },
    ) in logger.events

    # 3. Adapter crash signal (distinct from toolkit_unavailable, re-raised, no SMILES logged)
    telemetry_error = StereochemistryBatchMetricsService(
        provider="chembl",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    service_error = StereochemistryService(
        policy=policy,
        calculator=_StubCalculator({"C[C@H](O)CC": RuntimeError("native failure")}),
        telemetry=telemetry_error,
    )
    with pytest.raises(RuntimeError, match="native failure"):
        service_error.record_fields(
            standardized="C[C@H](O)CC",
            fallback=None,
            fallback_source="canonical_smiles",
            index=0,
        )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", "chembl"), ("state", "adapter_error")),
            )
        ]
        == 1
    )
    assert "C[C@H](O)CC" not in repr(logger.events)


@pytest.mark.asyncio
@pytest.mark.parametrize("chunked", [False, True], ids=["eager", "streaming"])
async def test_batch_retry_boundary_prevents_double_counting_and_avoids_quarantine_for_limits(
    chunked: bool,
) -> None:
    """Computation limits do not quarantine, and batch/record retries never double-count metrics."""
    policy = _enabled_policy()
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = StereochemistryBatchMetricsService(
        provider="chembl",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    calc = _StubCalculator(
        {
            "LIMIT": EnantiomerCountResult(
                status=StereochemistryStatus.LIMIT_EXCEEDED,
                policy_version=policy.policy_version,
                warnings=("enumeration_limit",),
            ),
            "NO_RDKIT": EnantiomerCountResult(
                status=StereochemistryStatus.TOOLKIT_UNAVAILABLE,
                policy_version=policy.policy_version,
                warnings=("rdkit_unavailable",),
            ),
        }
    )
    service = StereochemistryService(
        policy=policy, calculator=calc, telemetry=telemetry
    )
    batch_metrics = BatchMetricsRecorderService(
        metrics,  # type: ignore[arg-type]
        "chembl_molecule",
        "incremental",
        stereochemistry_telemetry=telemetry,
    )
    quarantine_manager = MagicMock()
    quarantine_manager.quarantine_records = AsyncMock(return_value=0)
    quarantine_manager.quarantine_filtered_records = AsyncMock(return_value=0)

    context = PipelineContext(
        run_id=RunID(UUID(int=1)),
        run_type=RunType.INCREMENTAL,
        logger=logger,  # type: ignore[arg-type]
        started_at=datetime(2026, 12, 10, tzinfo=UTC),
    )
    config = RecordProcessorConfig(
        pipeline_name="chembl_molecule",
        provider="chembl",
        entity_type="molecule",
        silver_schema=None,
        gold_schema=None,
        dq_config=DQConfig(soft_fail_threshold=0.05, hard_fail_threshold=0.20),
        normalization_enabled=False,
    )

    fail_first_attempt = True
    fail_at_index = 3 if chunked else 1

    async def _transform_callback(
        _ctx: PipelineContext, record: dict[str, Any], index: int
    ) -> dict[str, Any]:
        nonlocal fail_first_attempt
        fields = service.record_fields(
            standardized=record["smiles"],
            fallback=None,
            fallback_source="canonical_smiles",
            index=index,
        )
        if fail_first_attempt and index == fail_at_index:
            fail_first_attempt = False
            raise DataQualityThresholdError(error_rate=1.0, threshold=0.2)
        return {"entity_id": record["id"], **fields}

    transformer = BatchTransformer(
        context=context,
        config=config,
        runtime={
            "error_classifier": ErrorClassifier(),
            "quarantine_manager": quarantine_manager,
            "batch_metrics": batch_metrics,
        },
        callbacks={
            "transform_callback": _transform_callback,
            "gold_filter_callback": lambda _ctx, _rec: True,
            "gold_transform_callback": lambda _ctx, rec: rec,
        },
    )

    batch_id = BatchID(UUID(int=1))
    record_count = 5 if chunked else 2
    limit_count = 2 if chunked else 1
    records = [
        {"id": f"m{index}", "smiles": "LIMIT" if index < limit_count else "NO_RDKIT"}
        for index in range(record_count)
    ]

    async def _transform_batch() -> tuple[int, int]:
        if chunked:
            processor = StreamingBatchProcessor(transformer)
            chunks = [
                chunk
                async for chunk in processor.process_in_chunks(
                    records, batch_id, chunk_size=2
                )
            ]
            assert [len(chunk.silver_records) for chunk in chunks] == [2, 2, 1]
        else:
            chunks = [await transformer.transform_batch(records, batch_id=batch_id)]
        return (
            sum(len(chunk.silver_records) for chunk in chunks),
            sum(chunk.quarantined_count for chunk in chunks),
        )

    # The streaming failure occurs after the first chunk has already succeeded.
    with pytest.raises(DataQualityThresholdError):
        await _transform_batch()
    assert not any(
        name == STEREOCHEMISTRY_RECORDS_METRIC for name, _ in metrics.counters
    )

    quarantine_manager.quarantine_records.reset_mock()

    # Retried batch succeeds -> limit_exceeded and toolkit_unavailable pass without quarantine.
    assert await _transform_batch() == (record_count, 0)
    quarantine_manager.quarantine_records.assert_not_awaited()

    # Reprocessing an already committed batch must not double-count any chunk.
    assert await _transform_batch() == (record_count, 0)

    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "limit_exceeded")),
            )
        ]
        == limit_count
    )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "toolkit_unavailable")),
            )
        ]
        == record_count - limit_count
    )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", "chembl"), ("state", "toolkit_unavailable")),
            )
        ]
        == 1
    )
    duration_obs = [
        item
        for item in metrics.histograms
        if item[0] == STEREOCHEMISTRY_BATCH_DURATION_METRIC
    ]
    assert len(duration_obs) == 1
