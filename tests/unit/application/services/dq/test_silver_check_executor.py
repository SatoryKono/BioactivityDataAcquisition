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
"""Direct unit tests for ``silver_check_executor``."""

from __future__ import annotations

import pytest

from unittest.mock import MagicMock

import polars as pl

from bioetl.application.services.dq.silver_check_executor import SilverCheckExecutor
from bioetl.application.services.dq.silver_statistics import SilverStatisticsCalculator
from bioetl.domain.types import DriftLevel
from bioetl.domain.value_objects.dq_report import (
    ContentHashIntegrityResult,
    DQCheckStatus,
    DeduplicationStatsResult,
    NullRateResult,
    RecordCountResult,
    SchemaDriftResult,
    SilverDQCheckType,
    TypeConformanceResult,
    UniquenessResult,
    ValueDistributionResult,
)


pytestmark = pytest.mark.unit


def _build_executor() -> tuple[SilverCheckExecutor, MagicMock, MagicMock]:
    statistics = MagicMock()
    threshold_checker = MagicMock()
    return (
        SilverCheckExecutor(
            statistics=statistics,
            threshold_checker=threshold_checker,
        ),
        statistics,
        threshold_checker,
    )


class TestSilverCheckExecutorDirect:
    """Direct ownership tests for ``SilverCheckExecutor``."""

    def test_execute_checks_aggregates_standard_and_custom_statuses(self) -> None:
        executor, statistics, threshold_checker = _build_executor()
        df = pl.DataFrame({"id": [1, 2], "_content_hash": ["a", "b"]})

        statistics.check_record_count.return_value = RecordCountResult(
            value=2,
            input_records=3,
            output_records=2,
            quarantined_records=1,
            quarantine_rate=0.3333,
            status=DQCheckStatus.PASS,
        )
        statistics.check_null_rates.return_value = (
            [
                NullRateResult(
                    column_name="id", null_rate=0.4, status=DQCheckStatus.WARN
                )
            ],
            0.4,
        )
        distribution_payload = {"status": "pass", "numeric_columns": {}}
        statistics.check_value_distribution.return_value = ValueDistributionResult(
            numeric_columns={},
            categorical_columns={},
            status=DQCheckStatus.PASS,
        )
        statistics.distribution_to_dict.return_value = distribution_payload
        threshold_checker.check_key_nullability.return_value = {
            "status": DQCheckStatus.WARN.value,
            "violations": [],
        }

        checks, passed, failed, warnings = executor.execute_checks(
            df=df,
            enabled_checks={
                SilverDQCheckType.RECORD_COUNT,
                SilverDQCheckType.NULL_RATE,
                SilverDQCheckType.VALUE_DISTRIBUTION,
                SilverDQCheckType.KEY_NULLABILITY,
            },
            primary_keys=["id"],
            input_record_count=3,
            quarantined_count=1,
            previous_schema={"id": "Int64"},
            key_nullability_rules=[{"column": "id"}],
        )

        assert checks["record_count"]["status"] == DQCheckStatus.PASS.value
        assert checks["null_rate"]["status"] == DQCheckStatus.WARN.value
        assert checks["value_distribution"] == distribution_payload
        assert checks["key_nullability"]["status"] == DQCheckStatus.WARN.value
        assert (passed, failed, warnings) == (2, 0, 2)

    def test_execute_checks_passes_empty_rules_list_when_none_provided(self) -> None:
        executor, _statistics, threshold_checker = _build_executor()
        df = pl.DataFrame({"id": [1]})
        threshold_checker.check_key_nullability.return_value = {
            "status": DQCheckStatus.PASS.value,
            "violations": [],
        }

        checks, passed, failed, warnings = executor.execute_checks(
            df=df,
            enabled_checks={SilverDQCheckType.KEY_NULLABILITY},
            primary_keys=["id"],
            input_record_count=None,
            quarantined_count=0,
            previous_schema=None,
            key_nullability_rules=None,
        )

        threshold_checker.check_key_nullability.assert_called_once_with(df, [])
        assert checks["key_nullability"]["status"] == DQCheckStatus.PASS.value
        assert (passed, failed, warnings) == (1, 0, 0)

    def test_deduplication_uses_dataframe_length_when_input_count_missing(self) -> None:
        executor, statistics, _threshold_checker = _build_executor()
        df = pl.DataFrame({"id": [1, 2, 3]})

        statistics.check_deduplication.return_value = DeduplicationStatsResult(
            input_before_dedupe=3,
            duplicates_by_content_hash=0,
            duplicates_by_business_key=0,
            output_after_dedupe=3,
            status=DQCheckStatus.PASS,
        )

        checks, passed, failed, warnings = executor.execute_checks(
            df=df,
            enabled_checks={SilverDQCheckType.DEDUPLICATION_STATS},
            primary_keys=["id"],
            input_record_count=None,
            quarantined_count=0,
            previous_schema=None,
            key_nullability_rules=None,
        )

        statistics.check_deduplication.assert_called_once_with(df, ["id"], 3)
        assert checks["deduplication_stats"]["status"] == DQCheckStatus.PASS.value
        assert (passed, failed, warnings) == (1, 0, 0)

    def test_report_separates_quarantine_and_hash_repeats(self) -> None:
        executor = SilverCheckExecutor(
            statistics=SilverStatisticsCalculator(), threshold_checker=MagicMock()
        )
        df = pl.DataFrame(
            {"source_record_id": ["r1", "r2"], "content_hash": ["a" * 64] * 2}
        )
        checks, passed, failed, warnings = executor.execute_checks(
            df=df,
            enabled_checks={
                SilverDQCheckType.DEDUPLICATION_STATS,
                SilverDQCheckType.CONTENT_HASH_INTEGRITY,
            },
            primary_keys=["source_record_id"],
            input_record_count=3,
            quarantined_count=1,
            previous_schema=None,
            key_nullability_rules=None,
        )
        assert checks["content_hash_integrity"]["records_checked"] == 2
        assert checks["content_hash_integrity"]["hash_collisions"] == 1
        assert checks["deduplication_stats"]["input_before_dedupe"] == 2
        assert checks["deduplication_stats"]["duplicates_by_business_key"] == 0
        assert (passed, failed, warnings) == (1, 0, 1)

    def test_standard_checks_preserve_fail_and_warn_counts(self) -> None:
        executor, statistics, _threshold_checker = _build_executor()
        df = pl.DataFrame({"id": [1], "_content_hash": ["hash"]})

        statistics.check_uniqueness.return_value = UniquenessResult(
            primary_key="id",
            unique_count=0,
            total_count=1,
            duplicate_rate=1.0,
            status=DQCheckStatus.WARN,
        )
        statistics.check_type_conformance.return_value = TypeConformanceResult(
            schema_version="v1",
            pandera_passed=False,
            errors=("bad type",),
            status=DQCheckStatus.FAIL,
        )
        statistics.check_schema_drift.return_value = SchemaDriftResult(
            drift_level=DriftLevel.INFO,
            status=DQCheckStatus.PASS,
        )
        statistics.check_content_hash_integrity.return_value = (
            ContentHashIntegrityResult(
                records_checked=1,
                hash_collisions=0,
                rehash_mismatches=0,
                status=DQCheckStatus.PASS,
            )
        )

        checks, passed, failed, warnings = executor.execute_checks(
            df=df,
            enabled_checks={
                SilverDQCheckType.UNIQUENESS,
                SilverDQCheckType.TYPE_CONFORMANCE,
                SilverDQCheckType.SCHEMA_DRIFT,
                SilverDQCheckType.CONTENT_HASH_INTEGRITY,
            },
            primary_keys=["id"],
            input_record_count=None,
            quarantined_count=0,
            previous_schema={"id": "Int64"},
            key_nullability_rules=None,
        )

        assert set(checks) == {
            "uniqueness",
            "type_conformance",
            "schema_drift",
            "content_hash_integrity",
        }
        assert checks["uniqueness"]["status"] == DQCheckStatus.WARN.value
        assert checks["type_conformance"]["status"] == DQCheckStatus.FAIL.value
        assert (passed, failed, warnings) == (2, 1, 1)
