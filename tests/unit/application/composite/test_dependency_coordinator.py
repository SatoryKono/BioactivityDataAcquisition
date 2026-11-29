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
"""Tests for DependencyCoordinatorService.

Covers chained dependencies where one dependency provides keys for another.
See ADR-026 for architectural context.
"""

from __future__ import annotations

import asyncio
import warnings
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import polars as pl
import pyarrow as pa
import pytest
from bioetl.application.composite.dependency_coordinator import (
    DependencyCoordinatorCollaborators,
    DependencyCoordinatorService,
)
from bioetl.application.composite.dependency_key_resolvers import (
    create_chained_key_resolver,
    create_seed_key_resolver,
)
from bioetl.application.composite.dependency_progress_tracker import (
    DependencyProgressService,
)
from bioetl.application.composite.dependency_result_mapper import (
    DependencyResultService,
)
from bioetl.domain.composite.config import DependencyConfig
from bioetl.domain.composite.result import DependencyResult, DependencyStatus
from bioetl.domain.exceptions.pipeline_shutdown import (
    PipelineShutdownError,
    ShutdownReason,
)
from tests.helpers.clock import FixedClock

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from bioetl.domain.ports import DeltaReaderPort, LoggerPort


def _make_coordinator(
    logger: LoggerPort,
    delta_reader: DeltaReaderPort | None = None,
) -> DependencyCoordinatorService:
    """Build coordinator with explicit resolver injection for tests."""
    return DependencyCoordinatorService(
        logger=logger,
        collaborators=DependencyCoordinatorCollaborators(
            seed_key_resolver=create_seed_key_resolver(logger),
            chained_key_resolver=create_chained_key_resolver(logger),
            progress_service=DependencyProgressService(logger),
            result_service=DependencyResultService(logger),
        ),
        delta_reader=delta_reader,
        clock=FixedClock(datetime(2026, 4, 28, 12, 0, tzinfo=UTC)),
    )


@pytest.fixture
def mock_logger() -> LoggerPort:
    """Create mock logger."""
    logger = MagicMock()
    logger.debug = MagicMock()
    logger.info = MagicMock()
    logger.warning = MagicMock()
    logger.error = MagicMock()
    return logger


@pytest.fixture
def mock_delta_reader() -> DeltaReaderPort:
    """Create mock delta reader."""
    reader = MagicMock()
    reader.read_table = AsyncMock()
    return reader


@pytest.fixture
def seed_keys() -> pl.DataFrame:
    """Create seed keys DataFrame."""
    return pl.DataFrame(
        {
            "target_id": ["CHEMBL1", "CHEMBL2", "CHEMBL3"],
            "component_id": [100, 200, 300],
        }
    )


class TestDependencyCoordinatorInitialization:
    """Tests for initialization logic and backward compatibility."""

    def test_dependency_coordinator_legacy_kwargs_deprecation(
        self,
        mock_logger: LoggerPort,
    ) -> None:
        """Test that legacy kwargs trigger a DeprecationWarning but still initialize correctly."""
        seed_key_resolver = create_seed_key_resolver(mock_logger)
        chained_key_resolver = create_chained_key_resolver(mock_logger)
        progress_service = DependencyProgressService(mock_logger)
        result_service = DependencyResultService(mock_logger)

        with pytest.warns(DeprecationWarning, match="deprecated") as recorded:
            coordinator = DependencyCoordinatorService(
                logger=mock_logger,
                seed_key_resolver=seed_key_resolver,
                chained_key_resolver=chained_key_resolver,
                progress_service=progress_service,
                result_service=result_service,
                clock=FixedClock(datetime(2026, 4, 28, 12, 0, tzinfo=UTC)),
            )

        warning_path = recorded[0].filename.replace("\\", "/")
        assert warning_path.endswith(
            "tests/unit/application/composite/test_dependency_coordinator.py"
        )
        assert coordinator._seed_key_resolver is seed_key_resolver
        assert coordinator._chained_key_resolver is chained_key_resolver
        assert coordinator._progress_service is progress_service
        assert coordinator._result_service is result_service

    def test_collaborators_bundle_does_not_warn(self, mock_logger: LoggerPort) -> None:
        """The current collaborators argument must not emit the legacy warning."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            coordinator = _make_coordinator(mock_logger)

        assert isinstance(coordinator._progress_service, DependencyProgressService)

    def test_coordinator_requires_collaborators_or_complete_legacy_arguments(
        self,
        mock_logger: LoggerPort,
    ) -> None:
        """Missing collaborator inputs fail before any dependency is executed."""
        with pytest.raises(TypeError, match="must be provided"):
            DependencyCoordinatorService(logger=mock_logger)
        with pytest.raises(TypeError, match="must be provided"):
            DependencyCoordinatorService(
                logger=mock_logger,
                seed_key_resolver=create_seed_key_resolver(mock_logger),
            )


@pytest.mark.parametrize(
    "legacy_argument",
    ["seed_key_resolver", "chained_key_resolver", "progress_service", "result_service"],
)
def test_coordinator_rejects_mixed_collaborator_arguments(mock_logger, legacy_argument):
    """A supplied legacy dependency must never be silently ignored by the bundle."""
    collaborators = DependencyCoordinatorCollaborators(
        seed_key_resolver=create_seed_key_resolver(mock_logger),
        chained_key_resolver=create_chained_key_resolver(mock_logger),
        progress_service=DependencyProgressService(mock_logger),
        result_service=DependencyResultService(mock_logger),
    )
    with pytest.raises(TypeError, match="Cannot combine"):
        DependencyCoordinatorService(
            logger=mock_logger,
            collaborators=collaborators,
            **{legacy_argument: MagicMock()},
        )


class TestGetEffectiveKeys:
    """Tests for _get_effective_keys method."""

    async def test_standard_dependency_uses_seed_keys(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Standard dependency (uses_seed_keys=True) should return seed keys."""
        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            key_source=None,  # uses seed keys
        )

        result = await coordinator._get_effective_keys(
            dependency=config,
            seed_keys=seed_keys,
            dep_config_lookup={config.pipeline: config},
        )

        assert result is seed_keys
        mock_delta_reader.read_table.assert_not_called()

    async def test_chained_dependency_reads_from_silver(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should read keys from source Silver table."""
        # Setup mock to return PyArrow table
        source_data = pa.table(
            {
                "component_id": [100, 200],
                "protein_classification_id": [1, 2],
            }
        )
        mock_delta_reader.read_table.return_value = source_data

        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        source_config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            silver_table="silver/chembl/target_component",
        )

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="chembl_target_component",  # chained!
            silver_table="silver/chembl/protein_class",
        )

        result = await coordinator._get_effective_keys(
            dependency=chained_config,
            seed_keys=seed_keys,
            dep_config_lookup={
                source_config.pipeline: source_config,
                chained_config.pipeline: chained_config,
            },
        )

        # Should have read from Silver
        mock_delta_reader.read_table.assert_called_once_with(
            "silver/chembl/target_component"
        )

        # Result should be Polars DataFrame
        assert isinstance(result, pl.DataFrame)
        assert "protein_classification_id" in result.columns
        assert len(result) == 2

    async def test_chained_dependency_validates_join_key_column(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should raise if join key column missing."""
        # Source table missing the required column
        source_data = pa.table(
            {
                "component_id": [100, 200],
                "wrong_column": ["a", "b"],
            }
        )
        mock_delta_reader.read_table.return_value = source_data

        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        source_config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            silver_table="silver/chembl/target_component",
        )

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),  # Not in source!
            key_source="chembl_target_component",
            silver_table="silver/chembl/protein_class",
        )

        with pytest.raises(ValueError, match=r"protein_classification_id.*not found"):
            await coordinator._get_effective_keys(
                dependency=chained_config,
                seed_keys=seed_keys,
                dep_config_lookup={
                    source_config.pipeline: source_config,
                    chained_config.pipeline: chained_config,
                },
            )

    async def test_chained_dependency_requires_delta_reader(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should raise if no delta_reader."""
        coordinator = _make_coordinator(mock_logger, None)  # No reader!

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="chembl_target_component",
            silver_table="silver/chembl/protein_class",
        )

        with pytest.raises(ValueError, match="requires delta_reader"):
            await coordinator._get_effective_keys(
                dependency=chained_config,
                seed_keys=seed_keys,
                dep_config_lookup={chained_config.pipeline: chained_config},
            )

    async def test_chained_dependency_requires_valid_key_source(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should raise if key_source not found."""
        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="nonexistent_pipeline",  # Invalid!
            silver_table="silver/chembl/protein_class",
        )

        with pytest.raises(ValueError, match="unknown key_source"):
            await coordinator._get_effective_keys(
                dependency=chained_config,
                seed_keys=seed_keys,
                dep_config_lookup={chained_config.pipeline: chained_config},
            )

    async def test_chained_dependency_fallback_on_file_not_found(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should fallback to seed if table not found (first run)."""
        mock_delta_reader.read_table.side_effect = FileNotFoundError("Table not found")

        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        source_config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            silver_table="silver/chembl/target_component",
        )

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="chembl_target_component",
            silver_table="silver/chembl/protein_class",
        )

        result = await coordinator._get_effective_keys(
            dependency=chained_config,
            seed_keys=seed_keys,
            dep_config_lookup={
                source_config.pipeline: source_config,
                chained_config.pipeline: chained_config,
            },
        )

        # Should fallback to seed keys
        assert result is seed_keys
        mock_logger.warning.assert_called()

    async def test_chained_dependency_empty_source_fallback_to_seed(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should fallback to seed if source table empty."""
        # Empty table
        mock_delta_reader.read_table.return_value = pa.table(
            {
                "protein_classification_id": pa.array([], type=pa.int64()),
            }
        )

        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        source_config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            silver_table="silver/chembl/target_component",
        )

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="chembl_target_component",
            silver_table="silver/chembl/protein_class",
        )

        result = await coordinator._get_effective_keys(
            dependency=chained_config,
            seed_keys=seed_keys,
            dep_config_lookup={
                source_config.pipeline: source_config,
                chained_config.pipeline: chained_config,
            },
        )

        # Should fallback to seed keys
        assert result is seed_keys
        mock_logger.warning.assert_called()

    async def test_chained_dependency_raises_on_other_errors(
        self,
        mock_logger: LoggerPort,
        mock_delta_reader: DeltaReaderPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        """Chained dependency should raise on unexpected errors (not silent fallback)."""
        mock_delta_reader.read_table.side_effect = RuntimeError("Unexpected error")

        coordinator = _make_coordinator(mock_logger, mock_delta_reader)

        source_config = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("component_id",),
            silver_table="silver/chembl/target_component",
        )

        chained_config = DependencyConfig(
            pipeline="chembl_protein_class",
            join_keys=("protein_classification_id",),
            key_source="chembl_target_component",
            silver_table="silver/chembl/protein_class",
        )

        with pytest.raises(ValueError, match="Failed to read keys"):
            await coordinator._get_effective_keys(
                dependency=chained_config,
                seed_keys=seed_keys,
                dep_config_lookup={
                    source_config.pipeline: source_config,
                    chained_config.pipeline: chained_config,
                },
            )

        mock_logger.error.assert_called()


@pytest.mark.unit
class TestDependencyExecution:
    """Tests for dependency execution and orchestration paths."""

    @pytest.mark.parametrize("required", [False, True])
    async def test_shutdown_propagates_and_stops_dependency_batch(
        self, mock_logger: LoggerPort, seed_keys: pl.DataFrame, required: bool
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        first = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("target_id",),
            required=required,
        )
        second = DependencyConfig(
            pipeline="chembl_target_component", join_keys=("target_id",), required=False
        )
        error = PipelineShutdownError("stop", reason=ShutdownReason.USER_REQUESTED)
        runner = MagicMock()
        runner.run = AsyncMock(side_effect=error)
        factory = MagicMock(return_value=runner)

        with pytest.raises(PipelineShutdownError) as caught:
            await coordinator.run_dependencies(
                keys=seed_keys,
                dependencies=[first, second],
                completed=frozenset(),
                runner_factory=factory,
            )

        assert caught.value is error
        factory.assert_called_once()
        assert factory.call_args.args[0] == first.pipeline
        runner.run.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_run_dependencies_returns_empty_when_no_dependencies(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)

        result = await coordinator.run_dependencies(
            keys=seed_keys,
            dependencies=[],
            completed=frozenset(),
            runner_factory=lambda _name, _keys: MagicMock(),
        )

        assert result == {}
        mock_logger.debug.assert_called()

    @pytest.mark.asyncio
    async def test_run_dependencies_marks_completed_dependency_as_skipped(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=False,
        )

        result = await coordinator.run_dependencies(
            keys=seed_keys,
            dependencies=[dependency],
            completed=frozenset({dependency.pipeline}),
            runner_factory=lambda _name, _keys: MagicMock(),
        )

        assert dependency.pipeline in result
        assert result[dependency.pipeline].status == DependencyStatus.SKIPPED
        # Successful skip is not an error path; reason is not stored as error_message.
        assert result[dependency.pipeline].error_message is None

    @pytest.mark.asyncio
    async def test_run_dependencies_stops_after_required_failure(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dep_a = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=True,
        )
        dep_b = DependencyConfig(
            pipeline="chembl_target_component",
            join_keys=("target_chembl_id",),
            required=False,
        )

        get_keys_mock = AsyncMock(return_value=seed_keys)
        run_single_mock = AsyncMock(
            side_effect=[
                DependencyResult.failed(dep_a.pipeline, "required failed"),
                DependencyResult.success(
                    dep_b.pipeline, records_extracted=1, records_silver=1
                ),
            ]
        )
        monkeypatch.setattr(coordinator, "_get_effective_keys", get_keys_mock)
        monkeypatch.setattr(coordinator, "_run_single_dependency", run_single_mock)

        result = await coordinator.run_dependencies(
            keys=seed_keys,
            dependencies=[dep_a, dep_b],
            completed=frozenset(),
            runner_factory=lambda _name, _keys: MagicMock(),
        )

        assert dep_a.pipeline in result
        assert dep_b.pipeline not in result
        assert run_single_mock.await_count == 1
        mock_logger.error.assert_called()

    @pytest.mark.asyncio
    async def test_run_single_dependency_success_uses_runner_execution_metrics(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=False,
            timeout_seconds=30,
        )

        runner = MagicMock()
        runner.run = AsyncMock(return_value=None)
        runner.execution_metrics = {
            "records_fetched": 7,
            "records_silver": 5,
        }

        result = await coordinator._run_single_dependency(
            dependency=dependency,
            keys=seed_keys,
            runner_factory=lambda _pipeline, _keys: runner,
        )

        assert result.status == DependencyStatus.SUCCESS
        assert result.records_extracted == 7
        assert result.records_silver == 5
        assert result.duration_seconds >= 0.0
        assert result.started_at is not None
        assert result.completed_at is not None
        assert result.duration_seconds == pytest.approx(
            (result.completed_at - result.started_at).total_seconds(),
            abs=1e-6,
        )

    @pytest.mark.asyncio
    async def test_run_single_dependency_timeout_returns_timeout_result(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=False,
            timeout_seconds=5,
        )

        class _ImmediateTimeout:
            async def __aenter__(self) -> None:
                await asyncio.sleep(0)
                raise TimeoutError

            async def __aexit__(self, *_args: object) -> bool:
                await asyncio.sleep(0)
                return False

        monkeypatch.setattr(
            "bioetl.application.composite.helpers.dependency_coordinator_execution.asyncio.timeout",
            lambda _seconds: _ImmediateTimeout(),
        )

        result = await coordinator._run_single_dependency(
            dependency=dependency,
            keys=seed_keys,
            runner_factory=lambda _pipeline, _keys: MagicMock(),
        )

        assert result.status == DependencyStatus.TIMEOUT
        assert result.started_at is not None
        assert result.completed_at is not None
        assert result.duration_seconds == pytest.approx(
            (result.completed_at - result.started_at).total_seconds(),
            abs=1e-6,
        )
        mock_logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_run_single_dependency_optional_failure_returns_failed(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=False,
        )

        runner = MagicMock()
        runner.run = AsyncMock(side_effect=RuntimeError("boom"))

        result = await coordinator._run_single_dependency(
            dependency=dependency,
            keys=seed_keys,
            runner_factory=lambda _pipeline, _keys: runner,
        )

        assert result.status == DependencyStatus.FAILED
        assert "boom" in (result.error_message or "")
        assert result.started_at is not None
        assert result.completed_at is not None
        assert result.duration_seconds == pytest.approx(
            (result.completed_at - result.started_at).total_seconds(),
            abs=1e-6,
        )
        mock_logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_run_single_dependency_optional_http_error_returns_failed(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        import httpx

        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="uniprot_idmapping",
            join_keys=("target_id",),
            required=False,
        )
        request = httpx.Request("GET", "https://rest.uniprot.org/idmapping/status/job")
        response = httpx.Response(400, request=request)
        runner = MagicMock()
        runner.run = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "400",
                request=request,
                response=response,
            )
        )

        result = await coordinator._run_single_dependency(
            dependency=dependency,
            keys=seed_keys,
            runner_factory=lambda _pipeline, _keys: runner,
        )

        assert result.status == DependencyStatus.FAILED
        mock_logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_run_single_dependency_required_failure_returns_failed_with_error_log(
        self,
        mock_logger: LoggerPort,
        seed_keys: pl.DataFrame,
    ) -> None:
        coordinator = _make_coordinator(mock_logger)
        dependency = DependencyConfig(
            pipeline="chembl_publication_term",
            join_keys=("document_chembl_id",),
            required=True,
        )

        runner = MagicMock()
        runner.run = AsyncMock(side_effect=RuntimeError("required boom"))

        result = await coordinator._run_single_dependency(
            dependency=dependency,
            keys=seed_keys,
            runner_factory=lambda _pipeline, _keys: runner,
        )

        assert result.status == DependencyStatus.FAILED
        assert "required boom" in (result.error_message or "")
        assert result.started_at is not None
        assert result.completed_at is not None
        assert result.duration_seconds == pytest.approx(
            (result.completed_at - result.started_at).total_seconds(),
            abs=1e-6,
        )
        mock_logger.error.assert_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("required", [False, True])
@pytest.mark.parametrize("status", [DependencyStatus.FAILED, DependencyStatus.TIMEOUT])
async def test_failed_key_source_blocks_downstream_without_read_or_runner(
    mock_logger, seed_keys, monkeypatch, required, status
):
    coordinator = _make_coordinator(mock_logger)
    source = DependencyConfig(
        pipeline="uniprot_idmapping", join_keys=("target_id",), required=False
    )
    child = DependencyConfig(
        pipeline="uniprot_protein",
        join_keys=("uniprot_accession",),
        key_source=source.pipeline,
        required=required,
    )
    tail = DependencyConfig(
        pipeline="chembl_target_component", join_keys=("target_id",), required=False
    )
    keys = AsyncMock(return_value=seed_keys)
    execute = AsyncMock(
        side_effect=[
            DependencyResult(source.pipeline, status),
            DependencyResult.success(tail.pipeline, 1, 1),
        ]
    )
    monkeypatch.setattr(coordinator, "_get_effective_keys", keys)
    monkeypatch.setattr(coordinator, "_run_single_dependency", execute)
    results = await coordinator.run_dependencies(
        keys=seed_keys,
        dependencies=(source, child, tail),
        completed=frozenset(),
        runner_factory=MagicMock(),
    )
    assert results[child.pipeline].status == DependencyStatus.FAILED
    assert source.pipeline in results[child.pipeline].error_message
    assert (tail.pipeline in results) is (not required)
    assert execute.await_count == (1 if required else 2)
    assert all(
        call.kwargs["dependency"].pipeline != child.pipeline
        for call in keys.await_args_list
    )
    assert all(
        call.kwargs["dependency"].pipeline != child.pipeline
        for call in execute.await_args_list
    )
