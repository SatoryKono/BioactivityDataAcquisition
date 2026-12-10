"""Observability, retry-boundary, DQ/quarantine, and null-semantics tests for STEREO-05."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from bioetl.application.core.batch_metrics import BatchMetricsRecorderService
from bioetl.application.core.batch_transformer import BatchTransformer
from bioetl.application.core.batch_transformer_streaming import StreamingBatchProcessor
from bioetl.application.core.record_processor_config import RecordProcessorConfig
from bioetl.application.core.stereochemistry import StereochemistryService
from bioetl.application.observability.stereochemistry_telemetry import (
    STEREOCHEMISTRY_BATCH_DURATION_METRIC,
    STEREOCHEMISTRY_RECORDS_METRIC,
    STEREOCHEMISTRY_STATE_EVENTS_METRIC,
    StereochemistryTelemetryRecorder,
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


def _normalized_labels(name: str, labels: dict[str, str]) -> dict[str, str]:
    """Normalize metric labels through the infrastructure dispatch policy."""
    from bioetl.infrastructure.observability.prometheus_metric_label_dispatch import (
        normalize_metric_dispatch_labels,
    )

    return normalize_metric_dispatch_labels(name, labels)


@dataclass
class _RecordingMetrics:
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
        normalized = _normalized_labels(name, labels)
        self.gauges.append((name, value, dict(normalized)))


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


def test_stereochemistry_metrics_registered_and_bounded_without_smiles_labels() -> None:
    """All stereochemistry metrics exist in registry, collapse unknown labels, and forbid SMILES."""
    from bioetl.infrastructure.observability.prometheus_metric_label_dispatch import (
        normalize_metric_dispatch_labels,
    )
    from bioetl.infrastructure.observability.prometheus_metric_registries import (
        COUNTERS,
        HISTOGRAMS,
        REGISTERED_PROMETHEUS_METRIC_NAMES,
    )

    assert STEREOCHEMISTRY_RECORDS_METRIC in REGISTERED_PROMETHEUS_METRIC_NAMES
    assert STEREOCHEMISTRY_BATCH_DURATION_METRIC in REGISTERED_PROMETHEUS_METRIC_NAMES
    assert STEREOCHEMISTRY_STATE_EVENTS_METRIC in REGISTERED_PROMETHEUS_METRIC_NAMES
    assert STEREOCHEMISTRY_RECORDS_METRIC in COUNTERS
    assert STEREOCHEMISTRY_STATE_EVENTS_METRIC in COUNTERS
    assert STEREOCHEMISTRY_BATCH_DURATION_METRIC in HISTOGRAMS

    normalized = normalize_metric_dispatch_labels(
        STEREOCHEMISTRY_RECORDS_METRIC,
        {"provider": "untrusted_provider", "status": "CC(O)CC"},
    )
    assert normalized == {"provider": "other", "status": "other"}

    state_normalized = normalize_metric_dispatch_labels(
        STEREOCHEMISTRY_STATE_EVENTS_METRIC,
        {"provider": "CHEMBL", "state": "raw_exception_detail"},
    )
    assert state_normalized == {"provider": "chembl", "state": "other"}

    for forbidden_label in (
        "smiles",
        "canonical_smiles",
        "isomeric_smiles",
        "standardized_canonical_smiles",
        "standardized_isomeric_smiles",
    ):
        with pytest.raises(ValueError, match="Forbidden high-cardinality"):
            normalize_metric_dispatch_labels(
                STEREOCHEMISTRY_RECORDS_METRIC,
                {
                    "provider": "chembl",
                    "status": "computed",
                    forbidden_label: "C[C@H](O)CC",
                },
            )


def test_exact_status_accounting_warning_logs_and_null_semantics() -> None:
    """Every StereochemistryStatus is accounted accurately with strict null semantics and no SMILES in logs."""
    policy = _enabled_policy()
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = StereochemistryTelemetryRecorder(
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
    telemetry.commit_batch(BatchID(uuid4()))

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
    telemetry_unavailable = StereochemistryTelemetryRecorder(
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
    telemetry_unavailable.commit_batch(BatchID(uuid4()))
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", "pubchem"), ("state", "toolkit_unavailable")),
            )
        ]
        == 1
    )

    # 3. Adapter crash signal (distinct from toolkit_unavailable, re-raised, no SMILES logged)
    telemetry_error = StereochemistryTelemetryRecorder(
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
async def test_batch_retry_boundary_prevents_double_counting_and_avoids_quarantine_for_limits() -> (
    None
):
    """Computation limits do not quarantine, and batch/record retries never double-count metrics."""
    policy = _enabled_policy()
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = StereochemistryTelemetryRecorder(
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
        run_id=RunID(uuid4()),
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
        if fail_first_attempt and index == 1:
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

    batch_id = BatchID(uuid4())
    records = [{"id": "m1", "smiles": "LIMIT"}, {"id": "m2", "smiles": "NO_RDKIT"}]

    # First batch attempt aborts mid-batch before finalization -> must NOT commit metrics.
    with pytest.raises(DataQualityThresholdError):
        await transformer.transform_batch(records, batch_id=batch_id)
    assert not any(
        name == STEREOCHEMISTRY_RECORDS_METRIC for name, _ in metrics.counters
    )

    quarantine_manager.quarantine_records.reset_mock()

    # Retried batch succeeds -> limit_exceeded and toolkit_unavailable pass without quarantine.
    result = await transformer.transform_batch(records, batch_id=batch_id)
    assert len(result.silver_records) == 2
    assert result.quarantined_count == 0
    quarantine_manager.quarantine_records.assert_not_awaited()

    # Outer retry of the already-committed batch_id -> MUST NOT double-count.
    await transformer.transform_batch(records, batch_id=batch_id)

    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "limit_exceeded")),
            )
        ]
        == 1
    )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "toolkit_unavailable")),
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


@pytest.mark.asyncio
async def test_chunked_stream_counts_each_chunk_once() -> None:
    """Chunked streaming must count every chunk once and aggregate chunk durations."""
    policy = _enabled_policy()
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    telemetry = StereochemistryTelemetryRecorder(
        provider="chembl",
        metrics=metrics,  # type: ignore[arg-type]
        logger=logger,  # type: ignore[arg-type]
        policy=policy,
    )
    calc = _StubCalculator(
        {
            "CC(O)CC": EnantiomerCountResult(
                status=StereochemistryStatus.COMPUTED,
                policy_version=policy.policy_version,
                enantiomer_pairs=1,
                chiral_isomers=2,
                achiral_isomers=0,
            )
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
        run_id=RunID(uuid4()),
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

    async def _transform_callback(
        _ctx: PipelineContext, record: dict[str, Any], index: int
    ) -> dict[str, Any]:
        fields = service.record_fields(
            standardized=record["smiles"],
            fallback=None,
            fallback_source="canonical_smiles",
            index=index,
        )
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

    processor = StreamingBatchProcessor(transformer=transformer)
    records = [
        {"id": "m1", "smiles": "CC(O)CC"},
        {"id": "m2", "smiles": "CC(O)CC"},
    ]
    results = [
        result
        async for result in processor.process_in_chunks(
            records, BatchID(uuid4()), chunk_size=1
        )
    ]

    assert sum(len(result.silver_records) for result in results) == 2
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_RECORDS_METRIC,
                (("provider", "chembl"), ("status", "computed")),
            )
        ]
        == 2
    )
    durations = [
        item
        for item in metrics.histograms
        if item[0] == STEREOCHEMISTRY_BATCH_DURATION_METRIC
    ]
    assert len(durations) == 1
    assert durations[0][1] > 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "entity", "pipeline_name", "transformer_cls", "records"),
    [
        (
            "chembl",
            "molecule",
            "chembl_molecule",
            "chembl",
            [
                {
                    "molecule_chembl_id": "CHEMBL1",
                    "molecule_type": "Small molecule",
                    "molecule_structures": {"standard_inchi": "InChI=1S/CH4/h1H4"},
                },
                {
                    "molecule_chembl_id": "CHEMBL2",
                    "molecule_type": "Small molecule",
                    "molecule_structures": {"canonical_smiles": "C(C)(C)(C)(C)C"},
                },
                {
                    "molecule_chembl_id": "CHEMBL3",
                    "molecule_type": "Small molecule",
                    "molecule_structures": {"canonical_smiles": "CC(O)C(O)CC"},
                },
                {
                    "molecule_chembl_id": "CHEMBL4",
                    "molecule_type": "Small molecule",
                    "molecule_structures": {"canonical_smiles": "C[C@H](O)CC"},
                },
            ],
        ),
        (
            "pubchem",
            "compound",
            "pubchem_compound",
            "pubchem",
            [
                {
                    "cid": "1001",
                    "inchi": "InChI=1S/CH4/h1H4",
                    "molecular_formula": "CH4",
                },
                {
                    "cid": "1002",
                    "isomeric_smiles": "C(C)(C)(C)(C)C",
                    "canonical_smiles": "C(C)(C)(C)(C)C",
                },
                {
                    "cid": "1003",
                    "isomeric_smiles": "CC(O)C(O)CC",
                    "canonical_smiles": "CC(O)C(O)CC",
                },
                {
                    "cid": "1004",
                    "isomeric_smiles": "C[C@H](O)CC",
                    "canonical_smiles": "C[C@H](O)CC",
                },
            ],
        ),
    ],
)
async def test_compound_pipelines_classify_missing_vs_invalid_without_new_quarantine_reasons(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    entity: str,
    pipeline_name: str,
    transformer_cls: str,
    records: list[dict[str, Any]],
) -> None:
    """Both compound pipelines separate missing_structure vs invalid_smiles and never quarantine limits."""
    from pathlib import Path
    from bioetl.application.pipelines.chembl.molecule_transformer import (
        MoleculeTransformer,
    )
    from bioetl.application.pipelines.pubchem.transformer import (
        PubChemCompoundTransformer,
    )
    from bioetl.composition.factories.pipeline.transformer_builder import (
        TransformerBuilder,
    )
    from bioetl.domain.config.runtime import StereoExecutionConfig
    from bioetl.infrastructure.adapters import stereochemistry as rdkit_adapter
    from bioetl.infrastructure.config.pipeline_config_api import (
        load_pipeline_config_from_root,
    )
    from bioetl.infrastructure.config.domain_config_resolver import (
        resolve_domain_pipeline_config,
    )

    policy = _enabled_policy()

    def _fake_count(
        _self: Any, smiles: str, *, policy: StereoPolicy
    ) -> EnantiomerCountResult:
        if smiles == "C(C)(C)(C)(C)C":
            return EnantiomerCountResult(
                status=StereochemistryStatus.INVALID_SMILES,
                policy_version=policy.policy_version,
                warnings=("invalid_smiles",),
            )
        if smiles == "CC(O)C(O)CC":
            return EnantiomerCountResult(
                status=StereochemistryStatus.LIMIT_EXCEEDED,
                policy_version=policy.policy_version,
                warnings=("enumeration_upper_bound",),
            )
        return EnantiomerCountResult(
            status=StereochemistryStatus.TOOLKIT_UNAVAILABLE,
            policy_version=policy.policy_version,
            warnings=("rdkit_unavailable",),
        )

    monkeypatch.setattr(
        rdkit_adapter.RdkitStereochemistry, "count_enantiomers", _fake_count
    )

    configs_root = Path(__file__).resolve().parents[4] / "configs"
    yaml_cfg = load_pipeline_config_from_root(pipeline_name, configs_root=configs_root)
    domain_cfg = resolve_domain_pipeline_config(yaml_cfg, configs_root=configs_root)
    cls = (
        MoleculeTransformer
        if transformer_cls == "chembl"
        else PubChemCompoundTransformer
    )

    # Disabled pipeline emits state="disabled" and does not attach stereochemistry telemetry
    _assert_disabled_pipeline_state(
        provider=provider,
        entity=entity,
        pipeline_name=pipeline_name,
        transformer_cls=transformer_cls,
        yaml_cfg=yaml_cfg,
        domain_cfg=domain_cfg,
    )

    # Enabled pipeline emits state="enabled", separates missing_structure vs invalid_smiles,
    # and keeps limit_exceeded/toolkit_unavailable out of quarantine.
    metrics = _RecordingMetrics()
    logger = _RecordingLogger()
    execution = StereoExecutionConfig(policy=policy, rdkit_version="test-rdkit")
    active_transformer = TransformerBuilder(
        provider, pipeline_name, lambda _: entity, stereochemistry=execution
    ).build(
        transformer_class=cls,
        yaml_config=yaml_cfg,
        domain_config=domain_cfg,
        pandera_silver_schema=None,
        tracer=None,
        metrics=metrics,  # type: ignore[arg-type]
    )
    assert active_transformer is not None
    telemetry = active_transformer.stereochemistry_telemetry
    assert telemetry is not None
    telemetry.attach_runtime(logger=logger, metrics=metrics)  # type: ignore[arg-type]

    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", provider), ("state", "enabled")),
            )
        ]
        == 1
    )

    batch_metrics = BatchMetricsRecorderService(
        metrics,  # type: ignore[arg-type]
        pipeline_name,
        "incremental",
        stereochemistry_telemetry=telemetry,
    )
    quarantine_manager = MagicMock()
    quarantine_manager.quarantine_records = AsyncMock(return_value=0)
    quarantine_manager.quarantine_filtered_records = AsyncMock(return_value=0)

    context = PipelineContext(
        run_id=RunID(uuid4()),
        run_type=RunType.INCREMENTAL,
        logger=logger,  # type: ignore[arg-type]
        started_at=datetime(2026, 12, 10, tzinfo=UTC),
    )
    config = RecordProcessorConfig(
        pipeline_name=pipeline_name,
        provider=provider,
        entity_type=entity,
        silver_schema=None,
        gold_schema=None,
        dq_config=domain_cfg.dq,
        normalization_enabled=False,
    )
    batch_transformer = BatchTransformer(
        context=context,
        config=config,
        runtime={
            "error_classifier": ErrorClassifier(),
            "quarantine_manager": quarantine_manager,
            "batch_metrics": batch_metrics,
        },
        callbacks={
            "transform_callback": active_transformer.transform,
            "gold_filter_callback": lambda _ctx, _rec: True,
            "gold_transform_callback": lambda _ctx, rec: rec,
        },
    )

    result = await batch_transformer.transform_batch(records, batch_id=BatchID(uuid4()))
    assert len(result.silver_records) == 4
    assert result.quarantined_count == 0
    quarantine_manager.quarantine_records.assert_not_awaited()

    statuses = [row["stereochemistry_status"] for row in result.silver_records]
    assert statuses == [
        "missing_structure",
        "invalid_smiles",
        "limit_exceeded",
        "toolkit_unavailable",
    ]
    for row in result.silver_records:
        assert row["enantiomer_pairs"] is None
        assert row["chiral_isomers"] is None
        assert row["achiral_isomers"] is None

    for expected_status in (
        "missing_structure",
        "invalid_smiles",
        "limit_exceeded",
        "toolkit_unavailable",
    ):
        assert (
            metrics.counters[
                (
                    STEREOCHEMISTRY_RECORDS_METRIC,
                    (("provider", provider), ("status", expected_status)),
                )
            ]
            == 1
        )
    assert (
        metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", provider), ("state", "toolkit_unavailable")),
            )
        ]
        == 1
    )
    assert "C(C)(C)(C)(C)C" not in repr(logger.events)
    assert "CC(O)C(O)CC" not in repr(logger.events)
    assert "C[C@H](O)CC" not in repr(logger.events)


def _assert_disabled_pipeline_state(
    *,
    provider: str,
    entity: str,
    pipeline_name: str,
    transformer_cls: str,
    yaml_cfg: Any,
    domain_cfg: Any,
) -> None:
    """Disabled policy emits the disabled state and attaches no batch telemetry."""
    from bioetl.application.pipelines.chembl.molecule_transformer import (
        MoleculeTransformer,
    )
    from bioetl.application.pipelines.pubchem.transformer import (
        PubChemCompoundTransformer,
    )
    from bioetl.composition.factories.pipeline.transformer_builder import (
        TransformerBuilder,
    )

    cls = (
        MoleculeTransformer
        if transformer_cls == "chembl"
        else PubChemCompoundTransformer
    )
    disabled_metrics = _RecordingMetrics()
    disabled_transformer = TransformerBuilder(
        provider, pipeline_name, lambda _: entity
    ).build(
        transformer_class=cls,
        yaml_config=yaml_cfg,
        domain_config=domain_cfg,
        pandera_silver_schema=None,
        tracer=None,
        metrics=disabled_metrics,  # type: ignore[arg-type]
    )
    assert disabled_transformer is not None
    assert (
        disabled_metrics.counters[
            (
                STEREOCHEMISTRY_STATE_EVENTS_METRIC,
                (("provider", provider), ("state", "disabled")),
            )
        ]
        == 1
    )
