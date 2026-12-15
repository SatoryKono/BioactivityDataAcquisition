"""Retry-window and runtime attachment regressions for STEREO-05."""

from unittest.mock import create_autospec
from uuid import UUID

import pytest

from bioetl.application.core.stereochemistry import StereochemistryService
from bioetl.application.observability.stereochemistry_telemetry import (
    STEREOCHEMISTRY_BATCH_DURATION_METRIC,
    STEREOCHEMISTRY_RECORDS_METRIC,
    TOOLKIT_UNAVAILABLE_STATUS,
    StereochemistryTelemetryRecorder,
    record_stereochemistry_mode_state,
)
from bioetl.domain.config.runtime import StereoPolicy
from bioetl.domain.normalization.chemical_standardization_contract import (
    StereochemistryStatus,
)
from bioetl.domain.ports import LoggerPort, MetricsPort, StereochemistryPort
from bioetl.domain.types import BatchID

pytestmark = pytest.mark.unit


def test_toolkit_unavailable_status_matches_domain_enum() -> None:
    """The telemetry status vocabulary must stay aligned with the domain enum."""
    assert TOOLKIT_UNAVAILABLE_STATUS == StereochemistryStatus.TOOLKIT_UNAVAILABLE.value


def test_record_retry_keeps_last_status_and_duration() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="chembl", metrics=metrics)
    telemetry.stage_record(index=0, status="invalid_smiles", duration_seconds=10.0)
    telemetry.begin_batch()
    telemetry.stage_record(index=0, status="limit_exceeded", duration_seconds=3.0)
    telemetry.stage_record(index=0, status="computed", duration_seconds=0.25)
    telemetry.stage_record(index=1, status="achiral", duration_seconds=0.5)
    batch_id = BatchID(UUID(int=1))
    telemetry.commit_batch(batch_id)
    telemetry.commit_batch(batch_id)
    assert metrics.increment_counter.call_count == 2
    for status in ("computed", "achiral"):
        metrics.increment_counter.assert_any_call(
            STEREOCHEMISTRY_RECORDS_METRIC,
            1,
            {"provider": "chembl", "status": status},
        )
    metrics.observe_histogram.assert_called_once_with(
        STEREOCHEMISTRY_BATCH_DURATION_METRIC,
        0.75,
        {"provider": "chembl"},
    )


def test_collect_batch_keeps_chunk_observations_until_outer_scope() -> None:
    """Shared batch_id chunk finalizations must accumulate, then flush once."""
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="chembl", metrics=metrics)
    batch_id = BatchID(UUID(int=2))
    with telemetry.collect_batch(batch_id):
        telemetry.begin_batch()
        telemetry.stage_record(index=0, status="limit_exceeded", duration_seconds=0.4)
        telemetry.commit_batch(batch_id)
        telemetry.begin_batch()
        telemetry.stage_record(
            index=1, status="toolkit_unavailable", duration_seconds=0.6
        )
        telemetry.commit_batch(batch_id)
        metrics.increment_counter.assert_not_called()
        metrics.observe_histogram.assert_not_called()
    metrics.increment_counter.assert_any_call(
        STEREOCHEMISTRY_RECORDS_METRIC,
        1,
        {"provider": "chembl", "status": "limit_exceeded"},
    )
    metrics.increment_counter.assert_any_call(
        STEREOCHEMISTRY_RECORDS_METRIC,
        1,
        {"provider": "chembl", "status": "toolkit_unavailable"},
    )
    metrics.observe_histogram.assert_called_once_with(
        STEREOCHEMISTRY_BATCH_DURATION_METRIC,
        1.0,
        {"provider": "chembl"},
    )


def test_nested_collection_leaves_the_outer_batch_intact() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="chembl", metrics=metrics)
    batch_id = BatchID(UUID(int=10))

    with telemetry.collect_batch(batch_id):
        telemetry.stage_record(index=0, status="computed", duration_seconds=0.25)
        with pytest.raises(
            RuntimeError, match="Stereochemistry batch collection is already active"
        ):
            with telemetry.collect_batch(batch_id):
                pytest.fail("nested collection must fail before starting")

    metrics.increment_counter.assert_called_once_with(
        STEREOCHEMISTRY_RECORDS_METRIC, 1, {"provider": "chembl", "status": "computed"}
    )
    metrics.observe_histogram.assert_called_once_with(
        STEREOCHEMISTRY_BATCH_DURATION_METRIC, 0.25, {"provider": "chembl"}
    )


def test_failed_collection_discards_staged_metrics_before_retry() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="chembl", metrics=metrics)
    batch_id = BatchID(UUID(int=11))

    with pytest.raises(OSError, match="chunk failed"):
        with telemetry.collect_batch(batch_id):
            telemetry.stage_record(index=0, status="invalid_smiles", duration_seconds=2)
            raise OSError("chunk failed")

    telemetry.commit_batch(batch_id)
    metrics.increment_counter.assert_not_called()
    metrics.observe_histogram.assert_not_called()

    with telemetry.collect_batch(batch_id):
        telemetry.stage_record(index=0, status="computed", duration_seconds=0.25)

    metrics.increment_counter.assert_called_once_with(
        STEREOCHEMISTRY_RECORDS_METRIC, 1, {"provider": "chembl", "status": "computed"}
    )
    metrics.observe_histogram.assert_called_once_with(
        STEREOCHEMISTRY_BATCH_DURATION_METRIC, 0.25, {"provider": "chembl"}
    )


def test_recent_batches_deduplicate_and_old_ids_expire() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="pubchem", metrics=metrics)
    telemetry.commit_batch(BatchID(UUID(int=0)))
    metrics.increment_counter.assert_not_called()
    batches = [BatchID(UUID(int=value)) for value in range(1, 1026)]
    for batch_id in batches:
        telemetry.stage_record(index=0, status="computed", duration_seconds=-1.0)
        telemetry.commit_batch(batch_id)
    telemetry.stage_record(index=0, status="computed", duration_seconds=1.0)
    telemetry.commit_batch(batches[-1])
    assert metrics.increment_counter.call_count == 1025
    assert metrics.observe_histogram.call_count == 1025
    telemetry.stage_record(index=0, status="computed", duration_seconds=1.0)
    telemetry.commit_batch(batches[0])
    assert metrics.increment_counter.call_count == 1026
    assert metrics.observe_histogram.call_count == 1026


def test_late_runtime_attachment_preserves_bindings_and_policy() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    policy = StereoPolicy(enabled=True)
    telemetry = StereochemistryTelemetryRecorder(provider="pubchem", policy=policy)
    telemetry.log_warnings(
        status="invalid_smiles",
        policy_version=policy.policy_version,
        warnings=("invalid_smiles",),
        input_source=None,
    )
    telemetry.stage_record(index=0, status="computed", duration_seconds=0.1)
    telemetry.commit_batch(BatchID(UUID(int=3)))
    telemetry.attach_runtime(logger=logger, metrics=metrics)
    telemetry.attach_runtime(
        logger=create_autospec(LoggerPort, instance=True),
        metrics=create_autospec(MetricsPort, instance=True),
    )
    assert telemetry.metrics is metrics
    assert telemetry.logger is logger
    logger.info.assert_called_once()
    telemetry.stage_record(index=0, status="toolkit_unavailable", duration_seconds=0.1)
    telemetry.commit_batch(BatchID(UUID(int=4)))
    assert logger.warning.call_args.kwargs["policy_version"] == policy.policy_version
    record_stereochemistry_mode_state(
        provider="pubchem",
        state="enabled",
        metrics=None,
        logger=logger,
        policy=policy,
    )
    record_stereochemistry_mode_state(
        provider="pubchem",
        state="adapter_error",
        metrics=None,
        logger=logger,
    )
    logger.error.assert_called_once_with(
        "stereochemistry_adapter_failure",
        provider="pubchem",
        state="adapter_error",
        policy_version=None,
        error_type="unknown",
    )


def test_metrics_attachment_waits_for_logger_before_reporting_policy() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    policy = StereoPolicy(enabled=True)
    telemetry = StereochemistryTelemetryRecorder(provider="pubchem", policy=policy)

    telemetry.attach_runtime(metrics=metrics)
    assert telemetry.metrics is metrics
    assert telemetry.logger is None

    telemetry.attach_runtime(logger=logger)
    telemetry.attach_runtime(logger=logger, metrics=metrics)
    assert telemetry.metrics is metrics
    assert telemetry.logger is logger
    logger.info.assert_called_once()
    assert logger.info.call_args.args == ("stereochemistry_policy_active",)
    assert logger.info.call_args.kwargs["policy_version"] == policy.policy_version


def test_disabled_service_does_not_call_adapter_or_stage_metrics() -> None:
    calculator = create_autospec(StereochemistryPort, instance=True)
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = StereochemistryTelemetryRecorder(provider="chembl", metrics=metrics)
    service = StereochemistryService(
        policy=StereoPolicy(enabled=False),
        calculator=calculator,
        telemetry=telemetry,
    )
    assert (
        service.record_fields(
            standardized="CCO",
            fallback=None,
            fallback_source="canonical_smiles",
        )
        == {}
    )
    telemetry.commit_batch(BatchID(UUID(int=5)))
    calculator.count_enantiomers.assert_not_called()
    metrics.increment_counter.assert_not_called()
    metrics.observe_histogram.assert_not_called()
