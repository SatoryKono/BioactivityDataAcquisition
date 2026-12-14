"""Bounded parent telemetry regressions (PARENT-06).

Metrics carry only the provider and the outcome status, so removal shares,
ambiguity, mixture and error rates can be measured without ever placing a
structure in a label. Batch accounting stays retry-safe.
"""

from __future__ import annotations

from unittest.mock import create_autospec
from uuid import UUID

import pytest

from bioetl.application.observability.parent_structure_telemetry import (
    PARENT_BATCH_DURATION_METRIC,
    PARENT_RECORDS_METRIC,
    PARENT_STATE_EVENTS_METRIC,
    ParentStructureTelemetryRecorder,
    record_parent_mode_state,
)
from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureStatus,
)
from bioetl.domain.ports import LoggerPort, MetricsPort
from bioetl.domain.types import BatchID
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics
from prometheus_client import REGISTRY

pytestmark = pytest.mark.unit

_POLICY = ParentStructurePolicy(enabled=True)


def test_status_vocabulary_matches_domain_enum() -> None:
    """Every published parent status is measurable without new labels."""
    assert {status.value for status in ParentStructureStatus} == {
        "unchanged",
        "cleaned",
        "mixture_preserved",
        "non_pharmaceutical_counterion",
        "invalid_smiles",
        "missing_structure",
        "toolkit_unavailable",
        "invalid_identifier",
    }


def test_records_carry_only_provider_and_status_labels() -> None:
    """Removal, ambiguity, mixture and error shares use bounded labels."""
    metrics = create_autospec(MetricsPort, instance=True)
    telemetry = ParentStructureTelemetryRecorder(provider="chembl", metrics=metrics)
    telemetry.stage_record(index=0, status="cleaned", duration_seconds=0.4)
    telemetry.stage_record(index=1, status="mixture_preserved", duration_seconds=0.6)
    batch_id = BatchID(UUID(int=1))
    telemetry.commit_batch(batch_id)
    telemetry.commit_batch(batch_id)
    assert metrics.increment_counter.call_count == 2
    for status in ("cleaned", "mixture_preserved"):
        metrics.increment_counter.assert_any_call(
            PARENT_RECORDS_METRIC,
            1,
            {"provider": "chembl", "status": status},
        )
    metrics.observe_histogram.assert_called_once_with(
        PARENT_BATCH_DURATION_METRIC,
        1.0,
        {"provider": "chembl"},
    )
    for call in metrics.increment_counter.call_args_list:
        assert "CC(=O)O" not in str(call)


def test_batch_emits_registered_parent_metrics() -> None:
    labels = {"provider": "chembl"}
    records_labels = {**labels, "status": "cleaned"}
    duration_count = f"{PARENT_BATCH_DURATION_METRIC}_count"
    before_records = (
        REGISTRY.get_sample_value(PARENT_RECORDS_METRIC, records_labels) or 0
    )
    before_batches = REGISTRY.get_sample_value(duration_count, labels) or 0
    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl", metrics=PrometheusMetrics()
    )
    telemetry.stage_record(index=0, status="cleaned", duration_seconds=0.25)
    batch_id = BatchID(UUID(int=1))
    telemetry.commit_batch(batch_id)
    telemetry.commit_batch(batch_id)
    assert (
        REGISTRY.get_sample_value(PARENT_RECORDS_METRIC, records_labels)
        == before_records + 1
    )
    assert REGISTRY.get_sample_value(duration_count, labels) == before_batches + 1


def test_mode_states_emit_bounded_events() -> None:
    """Disabled, enabled and unavailable modes emit provider/state events only."""
    metrics = create_autospec(MetricsPort, instance=True)
    record_parent_mode_state(
        provider="pubchem", state="disabled", metrics=metrics, logger=None
    )
    record_parent_mode_state(
        provider="pubchem",
        state="enabled",
        metrics=metrics,
        logger=None,
        policy=_POLICY,
    )
    metrics.increment_counter.assert_any_call(
        PARENT_STATE_EVENTS_METRIC, 1, {"provider": "pubchem", "state": "disabled"}
    )
    metrics.increment_counter.assert_any_call(
        PARENT_STATE_EVENTS_METRIC, 1, {"provider": "pubchem", "state": "enabled"}
    )


def test_warnings_log_provenance_without_structures() -> None:
    """Warning logs carry status and input source, never SMILES payloads."""
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl", metrics=metrics, logger=logger, policy=_POLICY
    )
    telemetry.log_warnings(
        status="non_pharmaceutical_counterion",
        policy_version="1.0.0",
        warnings=("protected_fragment_retained_by_policy",),
        input_source="standardized_isomeric_smiles",
    )
    logger.warning.assert_called_once()
    assert "F[B-](F)(F)F" not in str(logger.warning.call_args)
