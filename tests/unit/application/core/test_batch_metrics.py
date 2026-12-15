# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for BatchMetricsRecorderService (BatchMetricsRecorder).

Tests all metrics recording methods: track_batch_size, track_processed_records,
track_error, track_dq_validation_failure, track_quarantined_records, and
no-op behavior when metrics=None.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from bioetl.application.core.batch_metrics import (
    BatchMetricsRecorder,
    BatchMetricsRecorderService,
)
from bioetl.domain.types import ErrorType

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_metrics() -> MagicMock:
    """Create a mock MetricsPort."""
    metrics = MagicMock()
    metrics.observe_histogram = MagicMock()
    metrics.increment_counter = MagicMock()
    metrics.set_gauge = MagicMock()
    return metrics


@pytest.fixture
def recorder(mock_metrics: MagicMock) -> BatchMetricsRecorderService:
    """Create BatchMetricsRecorderService with a mock metrics port."""
    return BatchMetricsRecorderService(
        metrics=mock_metrics,
        pipeline_label="test_pipeline",
        run_type_label="incremental",
    )


@pytest.fixture
def recorder_no_metrics() -> BatchMetricsRecorderService:
    """Create BatchMetricsRecorderService with metrics=None."""
    return BatchMetricsRecorderService(
        metrics=None,
        pipeline_label="test_pipeline",
        run_type_label="incremental",
    )


# ---------------------------------------------------------------------------
# Tests: Initialization
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBatchMetricsRecorderServiceInit:
    """Tests for BatchMetricsRecorderService initialization."""

    def test_alias_batch_metrics_recorder_is_same_class(self) -> None:
        """Test that BatchMetricsRecorder is an alias for BatchMetricsRecorderService."""
        assert BatchMetricsRecorder is BatchMetricsRecorderService

    def test_stores_pipeline_label(self, mock_metrics: MagicMock) -> None:
        """Test that pipeline_label is stored."""
        recorder = BatchMetricsRecorderService(
            metrics=mock_metrics,
            pipeline_label="chembl_activity",
            run_type_label="rebuild",
        )
        assert recorder._pipeline_label == "chembl_activity"

    def test_stores_run_type_label(self, mock_metrics: MagicMock) -> None:
        """Test that run_type_label is stored."""
        recorder = BatchMetricsRecorderService(
            metrics=mock_metrics,
            pipeline_label="chembl_activity",
            run_type_label="rebuild",
        )
        assert recorder._run_type_label == "rebuild"

    def test_stores_metrics_port(self, mock_metrics: MagicMock) -> None:
        """Test that metrics port is stored."""
        recorder = BatchMetricsRecorderService(
            metrics=mock_metrics,
            pipeline_label="test",
            run_type_label="incremental",
        )
        assert recorder._metrics is mock_metrics

    def test_accepts_none_metrics(self) -> None:
        """Test that None metrics is accepted without error."""
        recorder = BatchMetricsRecorderService(
            metrics=None,
            pipeline_label="test",
            run_type_label="incremental",
        )
        assert recorder._metrics is None


# ---------------------------------------------------------------------------
# Tests: track_batch_size
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTrackBatchSize:
    """Tests for track_batch_size method."""

    def test_calls_observe_histogram(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that observe_histogram is called with correct metric name."""
        recorder.track_batch_size(stage="bronze", size=100)

        mock_metrics.observe_histogram.assert_called_once_with(
            "bioetl_batch_size_records",
            100,
            {"pipeline": "test_pipeline", "stage": "bronze"},
        )

    def test_includes_pipeline_and_stage_labels(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that labels include pipeline and stage."""
        recorder.track_batch_size(stage="silver", size=50)

        call_args = mock_metrics.observe_histogram.call_args
        labels = call_args[0][2]
        assert labels["pipeline"] == "test_pipeline"
        assert labels["stage"] == "silver"

    def test_no_op_when_metrics_none(
        self, recorder_no_metrics: BatchMetricsRecorderService
    ) -> None:
        """Test that track_batch_size is a no-op when metrics is None."""
        assert recorder_no_metrics.track_batch_size(stage="bronze", size=100) is None
        assert recorder_no_metrics._metrics is None

    def test_handles_zero_size(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that size=0 is accepted."""
        recorder.track_batch_size(stage="gold", size=0)
        mock_metrics.observe_histogram.assert_called_once()

    def test_different_stages(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test batch size tracking for multiple stages."""
        for stage in ("bronze", "silver", "gold"):
            recorder.track_batch_size(stage=stage, size=10)

        assert mock_metrics.observe_histogram.call_count == 3


@pytest.mark.unit
class TestTrackBatchLifecycle:
    """Tests for bounded batch lifecycle projections."""

    def test_track_batch_created_records_event_and_record_count(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        recorder.track_batch_created(stage="bronze", count=10)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_events_total",
            1,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "created",
                "stage": "bronze",
                "status": "success",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_records_total",
            10,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "created",
                "stage": "bronze",
                "status": "success",
            },
        )

    def test_track_batch_written_records_event_and_record_count(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        recorder.track_batch_written(stage="silver", count=7)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_events_total",
            1,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "written",
                "stage": "silver",
                "status": "success",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_records_total",
            7,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "written",
                "stage": "silver",
                "status": "success",
            },
        )

    def test_track_batch_failed_records_failed_lifecycle_projection(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        recorder.track_batch_failed(stage="gold", count=3)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_events_total",
            1,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "failed",
                "stage": "gold",
                "status": "failed",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_batch_lifecycle_records_total",
            3,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "event": "failed",
                "stage": "gold",
                "status": "failed",
            },
        )


# ---------------------------------------------------------------------------
# Tests: track_processed_records
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTrackProcessedRecords:
    """Tests for track_processed_records method."""

    def test_track_processed_records_calls_stage_and_flow_counters(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that increment_counter is called with correct metric name."""
        recorder.track_processed_records(stage="bronze", count=200)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_records_processed_total",
            200,
            {
                "pipeline": "test_pipeline",
                "stage": "bronze",
                "run_type": "incremental",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_record_flow_records_total",
            200,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "flow_stage": "bronze",
            },
        )

    def test_includes_run_type_label(self, mock_metrics: MagicMock) -> None:
        """Test that run_type label is included in counter call."""
        recorder = BatchMetricsRecorderService(
            metrics=mock_metrics,
            pipeline_label="pubchem",
            run_type_label="rebuild",
        )
        recorder.track_processed_records(stage="silver", count=5)

        call_labels = mock_metrics.increment_counter.call_args[0][2]
        assert call_labels["run_type"] == "rebuild"

    def test_processed_records__op_when_metrics_none__fda62443(
        self, recorder_no_metrics: BatchMetricsRecorderService
    ) -> None:
        """Test that track_processed_records is no-op when metrics is None."""
        recorder_no_metrics.track_processed_records(stage="gold", count=50)
        assert recorder_no_metrics._metrics is None

    def test_handles_quarantined_stage(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test tracking quarantined stage."""
        recorder.track_processed_records(stage="quarantined", count=3)

        legacy_calls = [
            call
            for call in mock_metrics.increment_counter.call_args_list
            if call.args and call.args[0] == "bioetl_records_processed_total"
        ]
        assert legacy_calls
        call_labels = legacy_calls[0].args[2]
        assert call_labels["stage"] == "quarantined"
        assert not any(
            call.args and call.args[0] == "bioetl_record_flow_records_total"
            for call in mock_metrics.increment_counter.call_args_list
        )

    def test_filtered_out_stage_projects_into_stage_model(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Filtered-out counts should project into transform-stage accounting."""
        recorder.track_processed_records(stage="filtered_out", count=3)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_stage_records_total",
            3,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "stage": "transform",
                "outcome": "filtered_out",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_stage_records_total",
            3,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "stage": "silver",
                "outcome": "filtered_out",
            },
        )

    def test_track_records_fetched_uses_record_flow_counter(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Fetched counts should be emitted through the canonical flow family."""
        recorder.track_records_fetched(12)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_record_flow_records_total",
            12,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "flow_stage": "fetched",
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_stage_records_total",
            12,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "stage": "input",
                "outcome": "fetched",
            },
        )

    def test_track_stage_records_uses_stage_model_counter(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Explicit stage-model outcomes should use the canonical counter."""
        recorder.track_stage_records(
            stage="storage",
            outcome="silver_written",
            count=7,
        )

        mock_metrics.increment_counter.assert_called_once_with(
            "bioetl_stage_records_total",
            7,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "stage": "storage",
                "outcome": "silver_written",
            },
        )


# ---------------------------------------------------------------------------
# Tests: track_error
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTrackError:
    """Tests for track_error method."""

    def test_calls_increment_counter_with_error_code(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that error tracking uses error_type.value as error_code label."""
        recorder.track_error(stage="transform", error_type=ErrorType.SCHEMA_VIOLATION)

        mock_metrics.increment_counter.assert_called_once_with(
            "bioetl_errors_total",
            1,
            {
                "pipeline": "test_pipeline",
                "stage": "transform",
                "error_code": ErrorType.SCHEMA_VIOLATION.value,
            },
        )


@pytest.mark.unit
class TestTrackSilverFilterRejection:
    """Tests for bounded Silver reject breakdown tracking."""

    def test_tracks_structured_silver_filter_labels(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Structured semantic filter details should be forwarded as labels."""
        recorder.track_silver_filter_rejection(
            {
                "reason_code": "required_field_missing",
                "rule_type": "required_fields",
                "field": "publication_year",
                "message": "display only",
            }
        )

        mock_metrics.increment_counter.assert_called_once_with(
            "bioetl_silver_filter_rejections_total",
            1,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "reason_code": "required_field_missing",
                "rule_type": "required_fields",
                "field": "publication_year",
            },
        )

    def test_structural_rejects_use_structural_policy_rule_type(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Structural rejects should map missing rule_type to structural_policy."""
        recorder.track_silver_filter_rejection(
            {
                "reason_code": "structural_policy_null_optional_forbidden",
                "field": "title",
                "policy_stage": "structural",
            }
        )

        mock_metrics.increment_counter.assert_called_once_with(
            "bioetl_silver_filter_rejections_total",
            1,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "reason_code": "structural_policy_null_optional_forbidden",
                "rule_type": "structural_policy",
                "field": "title",
            },
        )

    def test_filter_rejection__op_when_metrics_none__a2073d7f(
        self,
        recorder_no_metrics: BatchMetricsRecorderService,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Prometheus is skipped when metrics are unset; accounting opt-in only."""
        accounting_calls: list[dict[str, object]] = []

        def _capture_accounting(**kwargs: object) -> None:
            accounting_calls.append(dict(kwargs))

        monkeypatch.setattr(
            "bioetl.application.core._quarantine_metrics_support._record_silver_removal_accounting",
            _capture_accounting,
        )
        recorder_no_metrics.track_silver_filter_rejection(
            {"reason_code": "required_field_missing"}
        )
        assert recorder_no_metrics._metrics is None
        assert accounting_calls == []

        recorder_no_metrics.track_silver_filter_rejection(
            {"reason_code": "required_field_missing"},
            account=True,
        )
        assert accounting_calls == [
            {
                "outcome": "filtered_out",
                "reason_code": "required_field_missing",
                "count": 1,
            }
        ]

    def test_increments_by_one(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that error counter always increments by exactly 1."""
        recorder.track_error(stage="write", error_type=ErrorType.NETWORK_ERROR)

        increment_amount = mock_metrics.increment_counter.call_args[0][1]
        assert increment_amount == 1

    def test_track_error_no_op_when_metrics_none(
        self, recorder_no_metrics: BatchMetricsRecorderService
    ) -> None:
        """Test that track_error is no-op when metrics is None."""
        assert (
            recorder_no_metrics.track_error(
                stage="transform", error_type=ErrorType.INVALID_DATA
            )
            is None
        )
        assert recorder_no_metrics._metrics is None

    def test_different_error_types(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test tracking multiple different error types."""
        error_types = [
            ErrorType.AUTH_FAILURE,
            ErrorType.RATE_LIMIT,
            ErrorType.TIMEOUT,
            ErrorType.SCHEMA_MISMATCH_GOLD,
        ]
        for error_type in error_types:
            recorder.track_error(stage="api", error_type=error_type)

        assert mock_metrics.increment_counter.call_count == 4


# ---------------------------------------------------------------------------
# Tests: track_dq_validation_failure
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTrackDQValidationFailure:
    """Tests for track_dq_validation_failure method."""

    def test_records_dq_validation_failures_via_generic_counter(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that DQ failures use the generic counter contract."""
        recorder.track_dq_validation_failure(
            stage="silver", severity="soft_fail", count=5
        )

        mock_metrics.increment_counter.assert_called_once_with(
            "bioetl_dq_validation_failures_total",
            5,
            {
                "pipeline": "test_pipeline",
                "stage": "silver",
                "severity": "soft_fail",
            },
        )

    def test_default_count_is_one(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that default count=1 is used when not specified."""
        recorder.track_dq_validation_failure(stage="gold", severity="hard_fail")

        call_args = mock_metrics.increment_counter.call_args
        assert call_args.args[1] == 1

    def test_d_q_validation_failure__op_when_metrics_none__93d0677a(
        self, recorder_no_metrics: BatchMetricsRecorderService
    ) -> None:
        """Test that track_dq_validation_failure is no-op when metrics is None."""
        assert (
            recorder_no_metrics.track_dq_validation_failure(
                stage="silver", severity="soft_fail"
            )
            is None
        )
        assert recorder_no_metrics._metrics is None

    def test_includes_pipeline_label(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that pipeline label is passed to metrics."""
        recorder.track_dq_validation_failure(stage="bronze", severity="soft_fail")

        call_labels = mock_metrics.increment_counter.call_args.args[2]
        assert call_labels["pipeline"] == "test_pipeline"


# ---------------------------------------------------------------------------
# Tests: track_quarantined_records
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTrackQuarantinedRecords:
    """Tests for track_quarantined_records method."""

    def test_track_quarantined_records_calls_legacy_quarantine_counter(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that dq_records_quarantined_total counter is incremented."""
        recorder.track_quarantined_records(
            error_type=ErrorType.SCHEMA_VIOLATION, count=10
        )

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_dq_records_quarantined_total",
            10,
            {
                "pipeline": "test_pipeline",
                "error_type": ErrorType.SCHEMA_VIOLATION.value,
                "run_type": "incremental",
            },
        )

    def test_records_quarantine_records_via_generic_counter(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that quarantine counters use the generic metric API."""
        recorder.track_quarantined_records(error_type=ErrorType.INVALID_DATA, count=3)

        mock_metrics.increment_counter.assert_any_call(
            "bioetl_quarantine_records_total",
            3,
            {
                "pipeline": "test_pipeline",
                "reason": ErrorType.INVALID_DATA.value,
            },
        )
        mock_metrics.increment_counter.assert_any_call(
            "bioetl_record_flow_records_total",
            3,
            {
                "pipeline": "test_pipeline",
                "run_type": "incremental",
                "flow_stage": "quarantined",
            },
        )

    def test_quarantined_records__op_when_metrics_none__a7a3626d(
        self, recorder_no_metrics: BatchMetricsRecorderService
    ) -> None:
        """Test that track_quarantined_records is no-op when metrics is None."""
        recorder_no_metrics.track_quarantined_records(
            error_type=ErrorType.MISSING_REQUIRED_FIELD, count=2
        )
        assert recorder_no_metrics._metrics is None

    def test_uses_error_type_value_as_reason(
        self, recorder: BatchMetricsRecorderService, mock_metrics: MagicMock
    ) -> None:
        """Test that the error_type.value is used as reason label."""
        recorder.track_quarantined_records(error_type=ErrorType.DATA_QUALITY, count=1)

        quarantine_calls = [
            call
            for call in mock_metrics.increment_counter.call_args_list
            if call.args and call.args[0] == "bioetl_quarantine_records_total"
        ]
        assert quarantine_calls
        assert quarantine_calls[0].args[2]["reason"] == ErrorType.DATA_QUALITY.value

    def test_quarantine_reason_is_catalog_code_not_unknown(
        self, recorder: BatchMetricsRecorderService
    ) -> None:
        """Schema and DQ quarantine must keep ErrorType codes in stage accounting."""
        from bioetl.domain.run_reports.accounting import StageAccountingAccumulator
        from bioetl.domain.run_reports.context import (
            bind_stage_accounting,
            reset_stage_accounting,
        )

        accounting = StageAccountingAccumulator()
        token = bind_stage_accounting(accounting)
        try:
            recorder.track_quarantined_records(
                error_type=ErrorType.DATA_QUALITY, count=1
            )
            recorder.track_quarantined_records(
                error_type=ErrorType.SCHEMA_VIOLATION, count=2, stage="gold"
            )
        finally:
            reset_stage_accounting(token)
        codes = {str(item["reason_code"]) for item in accounting.top_reasons()}
        assert codes == {"SCHEMA_VIOLATION", "DATA_QUALITY"}
        assert "UNKNOWN_REASON" not in codes
        assert accounting.sum_outcome("gold", "quarantined") == 2
        assert accounting.sum_outcome("silver", "quarantined") == 1

    def test_quarantine_reason_code_overrides_error_type(
        self, recorder: BatchMetricsRecorderService
    ) -> None:
        """A catalog reason code is what the run report records."""
        from bioetl.domain.run_reports.accounting import StageAccountingAccumulator
        from bioetl.domain.run_reports.context import (
            bind_stage_accounting,
            reset_stage_accounting,
        )

        accounting = StageAccountingAccumulator()
        token = bind_stage_accounting(accounting)
        try:
            recorder.track_quarantined_records(
                error_type=ErrorType.INVALID_DATA,
                count=1,
                reason_code="missing_compound_identifier",
            )
            recorder.track_quarantined_records(
                error_type=ErrorType.INVALID_DATA,
                count=2,
                reason_code="INVALID_DATA:max_phase",
            )
        finally:
            reset_stage_accounting(token)
        codes = {str(item["reason_code"]) for item in accounting.top_reasons()}
        assert codes == {"missing_compound_identifier", "INVALID_DATA:max_phase"}

    def test_includes_run_type_label_in_counter(
        self,
        mock_metrics: MagicMock,
    ) -> None:
        """Test that run_type label is included in the quarantine counter."""
        recorder = BatchMetricsRecorderService(
            metrics=mock_metrics,
            pipeline_label="pubchem",
            run_type_label="backfill",
        )
        recorder.track_quarantined_records(
            error_type=ErrorType.SCHEMA_VIOLATION, count=5
        )

        legacy_calls = [
            call
            for call in mock_metrics.increment_counter.call_args_list
            if call.args and call.args[0] == "bioetl_dq_records_quarantined_total"
        ]
        assert legacy_calls
        counter_labels = legacy_calls[0].args[2]
        assert counter_labels["run_type"] == "backfill"


# ---------------------------------------------------------------------------
# Tests: All methods are no-ops with None metrics
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestNoOpWithNoneMetrics:
    """Parameterized tests confirming all methods are safe with metrics=None."""

    def test_all_track_methods_safe_with_none_metrics(self) -> None:
        """Test all public track_* methods do not raise when metrics=None."""
        recorder = BatchMetricsRecorderService(
            metrics=None,
            pipeline_label="safe_test",
            run_type_label="incremental",
        )

        results = (
            recorder.track_batch_size(stage="bronze", size=10),
            recorder.track_processed_records(stage="silver", count=5),
            recorder.track_error(stage="transform", error_type=ErrorType.TIMEOUT),
            recorder.track_dq_validation_failure(stage="gold", severity="soft_fail"),
            recorder.track_quarantined_records(
                error_type=ErrorType.INVALID_DATA,
                count=1,
            ),
        )

        assert recorder._metrics is None
        assert results == (None, None, None, None, None)


def test_batch_start_publishes_measured_quarantine_zero_without_reset(monkeypatch):
    from prometheus_client import CollectorRegistry, Counter
    from bioetl.infrastructure.observability.prometheus_metrics import (
        COUNTERS,
        PrometheusMetrics,
    )

    registry = CollectorRegistry()
    metric = Counter(
        "bioetl_dq_records_quarantined_total",
        "Quarantine observations",
        ["pipeline", "error_type", "run_type"],
        registry=registry,
    )
    monkeypatch.setitem(COUNTERS, "bioetl_dq_records_quarantined_total", metric)
    recorder = BatchMetricsRecorderService(
        PrometheusMetrics(), "chembl_assay", "incremental"
    )
    recorder.begin_batch()
    values = [
        s.value
        for family in registry.collect()
        for s in family.samples
        if s.name.endswith("_total")
    ]
    assert values and sum(values) == 0
    assert {
        sample.labels["error_type"]
        for family in registry.collect()
        for sample in family.samples
        if sample.name.endswith("_total")
    } == {error.value for error in ErrorType if error.is_data_quality()}
    recorder.track_quarantined_records(ErrorType.DATA_QUALITY, 3)
    recorder.begin_batch()
    assert (
        sum(
            s.value
            for family in registry.collect()
            for s in family.samples
            if s.name.endswith("_total")
        )
        == 3
    )


def test_terminal_exposure_pairs_equal_bronze_from_separate_runs(mock_metrics) -> None:
    """Terminal snapshots keep each run's real errors rather than a delta."""
    first = BatchMetricsRecorderService(mock_metrics, "chembl_activity", "incremental")
    second = BatchMetricsRecorderService(mock_metrics, "chembl_activity", "incremental")
    for recorder, errors in ((first, 5), (second, 15)):
        recorder.track_processed_records("bronze", 50)
        recorder.track_processed_records("silver", 41)
        for _ in range(errors):
            recorder.track_error("extraction", next(iter(ErrorType)))
    assert first.terminal_exposure() == (5, 50)
    assert second.terminal_exposure() == (15, 50)
    second.record_terminal_exposure(1500)
    labels = {"pipeline": "chembl_activity", "run_type": "incremental"}
    mock_metrics.set_gauge.assert_any_call(
        "bioetl_terminal_run_error_events", 15, labels
    )
    mock_metrics.set_gauge.assert_any_call(
        "bioetl_terminal_run_bronze_records", 50, labels
    )
    mock_metrics.set_gauge.assert_any_call(
        "bioetl_terminal_run_exposure_timestamp_seconds", 1500, labels
    )
    mock_metrics.set_gauge.reset_mock()
    second.record_terminal_exposure(0.0)
    assert [entry.args for entry in mock_metrics.set_gauge.call_args_list] == [
        ("bioetl_terminal_run_error_events", 15, labels),
        ("bioetl_terminal_run_bronze_records", 50, labels),
        ("bioetl_terminal_run_exposure_timestamp_seconds", 0.0, labels),
    ]


def test_terminal_exposure_can_be_recorded_without_a_metrics_port() -> None:
    recorder = BatchMetricsRecorderService(None, "chembl_activity", "incremental")
    recorder.track_processed_records("bronze", 4)
    recorder.track_error("extraction", ErrorType.DATA_QUALITY)

    recorder.record_terminal_exposure(1500.0)

    assert recorder.terminal_exposure() == (1, 4)
