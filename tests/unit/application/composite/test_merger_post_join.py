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
"""Unit tests for merger_post_join — finalization and persist helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from unittest.mock import patch

import polars as pl
import pytest

from bioetl.application.composite.helpers.merger_post_join_persist import (
    persist_and_build_result,
)
from bioetl.application.composite.merger_post_join import (
    MergePostJoinContext,
    finalize_merged_dataframe,
    finalize_post_join_context,
)
from bioetl.application.services.target_runtime.post_join_classification import (
    apply_post_join_classification,
    attach_post_join_target_classifier,
    project_enriched_features,
)
from bioetl.domain.composite.config import EnricherConfig
from bioetl.domain.composite.result import EnrichmentResult, EnrichmentStatus

pytestmark = pytest.mark.unit


def _enricher_config(pipeline: str) -> EnricherConfig:
    return EnricherConfig(pipeline=pipeline, join_keys=("doi",))


def test_qualified_target_features_reach_classifier_without_unlisted_columns() -> None:
    row = {
        "chembl.target.component_accessions": ["P00734"],
        "chembl.target.taxonomy_id": "9606",
        "chembl.target_component.protein_classifications": '[{"name":"Enzyme"}]',
        "chembl.target.effective_class": "untrusted",
    }
    expected = {
        "component_accessions": ["P00734"],
        "taxonomy_id": "9606",
        "protein_classifications": '[{"name":"Enzyme"}]',
    }
    seen = []

    def classify(features, run_id, index):
        seen.append((features, run_id, index))
        return {"classification": "ok"}

    result = apply_post_join_classification(pl.DataFrame([row]), "run-1", classify)
    assert seen == [(expected, "run-1", 0)]
    assert result["classification"].to_list() == ["ok"]


def test_projection_prefers_unqualified_non_null_and_preserves_absence() -> None:
    assert project_enriched_features(
        {
            "taxonomy_id": "10090",
            "chembl.target.taxonomy_id": "9606",
            "component_accessions": None,
            "chembl.target.component_accessions": ["P00734"],
        }
    ) == {
        "features": {"taxonomy_id": "10090", "component_accessions": ["P00734"]},
        "feature_provenance": "post_join",
    }
    assert project_enriched_features({"chembl.target.taxonomy_id": None}) == {
        "features": {},
        "feature_provenance": "absent",
    }


def _enrichment_result(
    name: str, status: EnrichmentStatus = EnrichmentStatus.SUCCESS
) -> EnrichmentResult:
    return EnrichmentResult(enricher_name=name, status=status)


def _make_host() -> MagicMock:
    """Build a mock host implementing MergePostJoinWorkflowContext."""
    host = MagicMock()
    host._logger = MagicMock()
    host._conflict_resolver = MagicMock()
    host._conflict_resolver.resolve_conflicts.side_effect = lambda df, **kw: df
    host._order_service = MagicMock()
    host._order_service.order_columns.side_effect = lambda df: df
    host._run_cross_validation = MagicMock(
        return_value=(pl.DataFrame({"doi": ["10.1/a"]}), None, [])
    )
    host._apply_field_mappings = MagicMock(side_effect=lambda df: df)
    host._add_lineage = MagicMock(side_effect=lambda df, **kw: df)
    host._drop_excluded_fields = MagicMock(side_effect=lambda df: df)
    host.target_post_join_classifier = None
    host._count_enriched_records = MagicMock(return_value=1)
    host._write_outputs = AsyncMock()
    host._build_merge_result = MagicMock()
    return host


@pytest.mark.unit
class TestMergePostJoinContext:
    """Test MergePostJoinContext dataclass."""

    def test_post_join_context__fields_accessible__9387ba1a(self) -> None:
        ctx = MergePostJoinContext(
            merged_df=pl.DataFrame(),
            records_merged=0,
            records_enriched=0,
            cv_stats=None,
            quarantine_payloads=[],
        )
        assert ctx.records_merged == 0
        assert ctx.quarantine_payloads == []


@pytest.mark.unit
class TestFinalizeMergedDataframe:
    """Test finalize_merged_dataframe pipeline."""

    def test_calls_all_finalization_steps(self) -> None:
        host = _make_host()
        df = pl.DataFrame({"doi": ["10.1/a"]})
        enrichers = [_enricher_config("e1")]
        enrichment_results = {"e1": _enrichment_result("e1")}

        result = finalize_merged_dataframe(
            host,
            merged_df=df,
            enrichers=enrichers,
            enrichment_results=enrichment_results,
            effective_seed_pipeline="seed_pub",
            run_id="run-1",
            metadata_timestamp=None,
            sources_used=["seed"],
            dependency_results=None,
            enricher_dfs={"e1": pl.DataFrame()},
        )

        host._conflict_resolver.resolve_conflicts.assert_called_once()
        host._apply_field_mappings.assert_called_once()
        host._add_lineage.assert_called_once()
        host._drop_excluded_fields.assert_called_once()
        host._order_service.order_columns.assert_called_once()
        assert isinstance(result, pl.DataFrame)

    def test_attached_classifier_runs_after_final_ordering(self) -> None:
        host = _make_host()
        observed: dict[str, bool] = {}

        def classify(frame: pl.DataFrame, run_id: str) -> pl.DataFrame:
            observed["after_conflicts"] = (
                host._conflict_resolver.resolve_conflicts.called
            )
            observed["after_order"] = host._order_service.order_columns.called
            return frame.with_columns(pl.lit(run_id).alias("effective_class"))

        attach_post_join_target_classifier(host, classify)
        result = finalize_merged_dataframe(
            host,
            merged_df=pl.DataFrame(
                {"seed_priority": ["old"], "target_ec_numbers": ["1.1.1.1"]}
            ),
            enrichers=[_enricher_config("e1")],
            enrichment_results={"e1": _enrichment_result("e1")},
            effective_seed_pipeline="seed_target",
            run_id="run-1",
            metadata_timestamp=None,
            sources_used=["seed"],
            dependency_results=None,
            enricher_dfs={"e1": pl.DataFrame()},
        )

        assert observed == {"after_conflicts": True, "after_order": True}
        assert result["effective_class"].to_list() == ["run-1"]
        assert result["seed_priority"].to_list() == ["old"]


@pytest.mark.unit
class TestFinalizePostJoinContext:
    """Test finalize_post_join_context."""

    def test_produces_context_with_counts(self) -> None:
        host = _make_host()
        df = pl.DataFrame({"doi": ["10.1/a"]})
        enrichers = [_enricher_config("e1")]
        enrichment_results = {"e1": _enrichment_result("e1")}

        ctx = finalize_post_join_context(
            host,
            merged_df=df,
            enrichers=enrichers,
            enrichment_results=enrichment_results,
            effective_seed_pipeline="seed_pub",
            run_id="run-1",
            metadata_timestamp=None,
            sources_used=["seed"],
            dependency_results=None,
            enricher_dfs={},
        )

        assert isinstance(ctx, MergePostJoinContext)
        assert ctx.records_merged >= 0
        assert ctx.cv_stats is None


@pytest.mark.unit
class TestPersistAndBuildResult:
    """Test persist_and_build_result writes and builds result."""

    @pytest.mark.asyncio
    async def test_seal_identity_reaches_output_before_commit(
        self, tmp_path: Path
    ) -> None:
        from bioetl.application.composite.helpers.target_classification_stage import (
            CompositeTargetClassification,
        )

        host = _make_host()
        host._config.output_silver_path = "silver/target"
        host._config.output_gold_path = "gold/target"
        host._storage.get_table_path.side_effect = lambda table, layer: (
            tmp_path / layer / table
        )
        session = MagicMock()
        identity = MagicMock()
        session.seal_detached.return_value = identity
        host._target_classification_stage = CompositeTargetClassification(session)

        async def write(*args, **kwargs):
            assert kwargs["seal_identity"] is identity
            session.commit_detached.assert_not_called()

        host._write_outputs.side_effect = write
        await persist_and_build_result(
            host,
            merged_df=pl.DataFrame({"doi": ["10.1/a"]}),
            enrichers=[],
            records_merged=1,
            records_from_seed=1,
            records_enriched=0,
            sources_used=["seed"],
            cv_stats=None,
            quarantine_payloads=[],
            metadata_timestamp=None,
            run_id="run-1",
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            started_monotonic=10.0,
        )
        session.seal_detached.assert_called_once()
        session.commit_detached.assert_called_once()

    @pytest.mark.asyncio
    async def test_classified_empty_output_cannot_commit_evidence(self) -> None:
        from bioetl.application.composite.helpers.target_classification_stage import (
            CompositeTargetClassification,
        )

        host = _make_host()
        session = MagicMock()
        host._target_classification_stage = CompositeTargetClassification(session)
        with pytest.raises(ValueError, match="classified merge cannot commit"):
            await persist_and_build_result(
                host,
                merged_df=pl.DataFrame({"doi": []}, schema={"doi": pl.String}),
                enrichers=[],
                records_merged=0,
                records_from_seed=0,
                records_enriched=0,
                sources_used=[],
                cv_stats=None,
                quarantine_payloads=[],
                metadata_timestamp=None,
                run_id="run-1",
                started_at=datetime(2026, 1, 1, tzinfo=UTC),
                started_monotonic=10.0,
            )
        host._write_outputs.assert_not_awaited()
        session.commit_detached.assert_not_called()

    @pytest.mark.asyncio
    async def test_writes_outputs_and_returns_result(self) -> None:
        host = _make_host()
        host._build_merge_result.return_value = MagicMock(records_merged=1)
        df = pl.DataFrame({"doi": ["10.1/a"]})
        enrichers = [_enricher_config("e1")]
        metadata_timestamp = datetime(2026, 4, 10, tzinfo=UTC)

        result = await persist_and_build_result(
            host,
            merged_df=df,
            enrichers=enrichers,
            records_merged=1,
            records_from_seed=1,
            records_enriched=0,
            sources_used=["seed"],
            cv_stats=None,
            quarantine_payloads=[],
            metadata_timestamp=metadata_timestamp,
            run_id="run-1",
            started_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
            started_monotonic=10.0,
        )

        host._write_outputs.assert_awaited_once()
        assert host._write_outputs.await_args.kwargs["metadata_timestamp"] == (
            metadata_timestamp
        )
        host._build_merge_result.assert_called_once()
        assert result.records_merged == 1

    @pytest.mark.asyncio
    async def test_duration_is_positive(self) -> None:
        host = _make_host()
        host._build_merge_result.return_value = MagicMock()
        df = pl.DataFrame({"doi": ["10.1/a"]})
        started_at = datetime(2020, 1, 1, tzinfo=UTC)

        with patch(
            "bioetl.application.composite.helpers.merger_post_join_persist.derive_completion_timestamp",
            return_value=(started_at, 3.5),
        ):
            await persist_and_build_result(
                host,
                merged_df=df,
                enrichers=[],
                records_merged=0,
                records_from_seed=0,
                records_enriched=0,
                sources_used=[],
                cv_stats=None,
                quarantine_payloads=[],
                metadata_timestamp=None,
                run_id="run-1",
                started_at=started_at,
                started_monotonic=5.0,
            )

        call_kwargs = host._build_merge_result.call_args[1]
        assert call_kwargs["duration_seconds"] == pytest.approx(3.5)
