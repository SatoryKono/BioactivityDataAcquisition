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
    ParentModeState,
    ParentStructureTelemetryRecorder,
    record_parent_mode_state,
)
from bioetl.domain.config.runtime import ParentStructurePolicy
from bioetl.domain.normalization.parent_structure_contract import (
    ParentStructureStatus,
)
from bioetl.domain.ports import LoggerPort, MetricsPort
from bioetl.domain.types import BatchID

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


@pytest.mark.parametrize(
    ("state", "policy", "level", "event", "fields"),
    (
        ("disabled", None, "debug", "parent_policy_disabled", {}),
        (
            "enabled",
            _POLICY,
            "info",
            "parent_policy_active",
            {"policy_version": _POLICY.policy_version},
        ),
        (
            "toolkit_unavailable",
            None,
            "warning",
            "parent_toolkit_unavailable",
            {"policy_version": None},
        ),
        (
            "adapter_error",
            _POLICY,
            "error",
            "parent_adapter_failure",
            {"policy_version": _POLICY.policy_version, "error_type": "unknown"},
        ),
    ),
)
def test_parent_mode_state_emits_the_operator_diagnostic(
    state: ParentModeState,
    policy: ParentStructurePolicy | None,
    level: str,
    event: str,
    fields: dict[str, object],
) -> None:
    logger = create_autospec(LoggerPort, instance=True)
    record_parent_mode_state(
        provider="chembl", state=state, metrics=None, logger=logger, policy=policy
    )

    getattr(logger, level).assert_called_once_with(
        event, provider="chembl", state=state, **fields
    )


def test_parent_policy_logs_once_after_logger_attachment() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    telemetry = ParentStructureTelemetryRecorder(provider="chembl", policy=_POLICY)

    telemetry.attach_runtime(metrics=metrics)
    telemetry.attach_runtime(logger=logger)
    telemetry.attach_runtime(logger=logger, metrics=metrics)

    assert telemetry.metrics is metrics
    logger.info.assert_called_once_with(
        "parent_policy_active",
        provider="chembl",
        state="enabled",
        policy_version=_POLICY.policy_version,
    )


def test_parent_adapter_error_increments_the_bounded_state_counter() -> None:
    metrics = create_autospec(MetricsPort, instance=True)
    logger = create_autospec(LoggerPort, instance=True)
    telemetry = ParentStructureTelemetryRecorder(
        provider="chembl", metrics=metrics, logger=logger
    )

    telemetry.emit_adapter_error(policy=_POLICY, error_type="RuntimeError")

    metrics.increment_counter.assert_called_once_with(
        PARENT_STATE_EVENTS_METRIC, 1, {"provider": "chembl", "state": "adapter_error"}
    )
    assert logger.mock_calls == []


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
