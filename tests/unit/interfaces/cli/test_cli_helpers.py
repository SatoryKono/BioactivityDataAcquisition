# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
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
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Unit tests for BioETL CLI.

Tests for cli package helper functions and Click commands.
Uses Click's CliRunner for command testing without real bootstrap.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from bioetl.interfaces.cli import cli
from bioetl.interfaces.cli.commands.domains.health.observability_backend_runtime import (
    ObservabilityBackendEnsureResult,
)
from bioetl.interfaces.cli.commands.domains.run.support import (
    get_runner_logger,
    handle_destructive_run_confirmation,
    validate_pipeline_name,
)


@pytest.fixture
def cli_runner() -> CliRunner:
    """Create Click's CliRunner for testing CLI commands."""
    return CliRunner()


@pytest.fixture(autouse=True)
def patch_observability_backend_ensure() -> None:
    """Keep CLI helper unit tests from bootstrapping runtime observability."""
    with (
        patch(
            "bioetl.interfaces.cli.commands.run.ensure_observability_backend_started",
            return_value=ObservabilityBackendEnsureResult(
                status="failed",
                health_url="http://127.0.0.1:8000/health",
            ),
        ),
        patch(
            "bioetl.interfaces.cli.commands.run.publish_metrics_safely",
            return_value=True,
        ),
    ):
        yield


@pytest.fixture
def mock_registry():
    """Mock default registry for validation tests."""
    mock = MagicMock()
    mock.list_pipelines.return_value = [
        "chembl_activity",
        "chembl_molecule",
        "pubchem_compound",
        "uniprot_protein",
    ]
    with patch(
        "bioetl.interfaces.cli.registry_helpers.build_cli_registry",
        return_value=mock,
    ):
        yield mock


# =============================================================================
# validate_pipeline_name tests
# =============================================================================


@pytest.mark.unit
class TestValidatePipelineName:
    """Tests for validate_pipeline_name callback."""

    def test_validate_pipeline_name__returns_value__58a09ff1(self, mock_registry):
        """Test that valid pipeline name is returned."""
        result = validate_pipeline_name(None, None, "chembl_activity")
        assert result == "chembl_activity"

    def test_validate_pipeline_name__raises_bad_parameter__6d32749f(
        self, mock_registry
    ):
        """Test that invalid pipeline raises BadParameter."""
        with pytest.raises(click.BadParameter) as exc_info:
            validate_pipeline_name(None, None, "nonexistent_pipeline")

        assert "Unknown pipeline: nonexistent_pipeline" in str(exc_info.value)
        assert "Available:" in str(exc_info.value)

    def test_shows_available_pipelines_in_error(self, mock_registry):
        """Test that error message includes available pipelines."""
        with pytest.raises(click.BadParameter) as exc_info:
            validate_pipeline_name(None, None, "invalid")

        error_msg = str(exc_info.value)
        assert "chembl_activity" in error_msg or "Available:" in error_msg


# =============================================================================
# handle_destructive_run_confirmation tests
# =============================================================================


@pytest.mark.unit
class TestHandleDestructiveRunConfirmation:
    """Tests for handle_destructive_run_confirmation helper."""

    def test_incremental_run_returns_true(self):
        """Test that incremental run skips confirmation."""
        result = handle_destructive_run_confirmation(
            pipeline="chembl_activity",
            run_type="incremental",
            dry_run=False,
            yes=False,
        )
        assert result is True

    @patch("bioetl.interfaces.cli.commands.domains.run.support.show_cleanup_preview")
    def test_rebuild_dry_run_shows_preview_returns_false(self, mock_preview):
        """Test that rebuild with dry-run shows preview and returns False."""
        result = handle_destructive_run_confirmation(
            pipeline="chembl_activity",
            run_type="rebuild",
            dry_run=True,
            yes=False,
        )

        assert result is False
        mock_preview.assert_called_once_with("chembl_activity")

    @patch("bioetl.interfaces.cli.commands.domains.run.support.show_cleanup_preview")
    def test_backfill_dry_run_shows_preview_returns_false(self, mock_preview):
        """Test that backfill with dry-run shows preview and returns False."""
        result = handle_destructive_run_confirmation(
            pipeline="pubchem_compound",
            run_type="backfill",
            dry_run=True,
            yes=False,
        )

        assert result is False
        mock_preview.assert_called_once_with("pubchem_compound")

    @patch(
        "bioetl.interfaces.cli.commands.domains.run.support.click.confirm",
        return_value=True,
    )
    def test_rebuild_with_confirmation_returns_true(self, mock_confirm):
        """Test that rebuild with user confirmation returns True."""
        result = handle_destructive_run_confirmation(
            pipeline="chembl_activity",
            run_type="rebuild",
            dry_run=False,
            yes=False,
        )

        assert result is True
        mock_confirm.assert_called_once()

    @patch(
        "bioetl.interfaces.cli.commands.domains.run.support.click.confirm",
        return_value=False,
    )
    @patch("bioetl.interfaces.cli.commands.domains.run.support.sys.exit")
    def test_rebuild_cancelled_exits(self, mock_exit, mock_confirm):
        """Test that cancelled rebuild exits."""
        handle_destructive_run_confirmation(
            pipeline="chembl_activity",
            run_type="rebuild",
            dry_run=False,
            yes=False,
        )

        mock_exit.assert_called_once_with(0)

    def test_rebuild_with_yes_flag_skips_confirmation(self):
        """Test that --yes flag skips confirmation for rebuild."""
        result = handle_destructive_run_confirmation(
            pipeline="chembl_activity",
            run_type="rebuild",
            dry_run=False,
            yes=True,
        )

        assert result is True

    def test_backfill_with_yes_flag_skips_confirmation(self):
        """Test that --yes flag skips confirmation for backfill."""
        result = handle_destructive_run_confirmation(
            pipeline="uniprot_protein",
            run_type="backfill",
            dry_run=False,
            yes=True,
        )

        assert result is True


# =============================================================================
# get_runner_logger tests
# =============================================================================


@pytest.mark.unit
class TestGetRunnerLogger:
    """Tests for get_runner_logger helper."""

    def test_returns_logger_attribute(self):
        """Test that logger attribute is returned if present."""
        mock_runner = MagicMock()
        mock_logger = MagicMock()
        mock_runner.logger = mock_logger

        result = get_runner_logger(mock_runner)
        assert result is mock_logger

    def test_returns_private_logger_fallback(self):
        """Test that _logger is returned as fallback."""
        mock_runner = MagicMock(spec=[])  # No attributes by default
        mock_logger = MagicMock()

        # Remove logger, add _logger
        type(mock_runner).logger = property(lambda s: None)
        mock_runner._logger = mock_logger

        result = get_runner_logger(mock_runner)
        assert result is mock_logger

    def test_returns_none_when_no_logger(self):
        """Test that None is returned when no logger found."""
        mock_runner = MagicMock(spec=[])

        # Make getattr return None for both
        mock_runner.configure_mock(**{"logger": None, "_logger": None})

        # Create object without logger attributes
        class NoLoggerRunner:
            pass

        runner = NoLoggerRunner()
        result = get_runner_logger(runner)
        assert result is None


# =============================================================================
# CLI Command Tests
# =============================================================================


@pytest.mark.unit
class TestCliCommands:
    """Tests for Click CLI commands using CliRunner."""

    @pytest.mark.parametrize(
        ("flag", "value", "companion"),
        [
            ("--filter-column", "id", "--input-csv"),
            ("--filter-field", "id", "--input-csv"),
            ("--cached-bronze-date", "2026-01-01", "--use-cached-bronze"),
            ("--cached-bronze-path", ".", "--use-cached-bronze"),
            ("--vacuum-retention-days", "3", "--vacuum-after-run"),
        ],
    )
    @pytest.mark.parametrize("enabled", [False, True])
    def test_run_warns_for_ignored_options(
        self, cli_runner, mock_registry, tmp_path, flag, value, companion, enabled
    ):
        csv = tmp_path / "input.csv"
        csv.write_text("id\n1\n")
        args = ["run", "--pipeline", "chembl_activity", flag, value]
        if enabled:
            args.append(companion)
            if companion == "--input-csv":
                args.append(str(csv))
        with (
            patch("bioetl.interfaces.cli.main.register_all_pipelines"),
            patch("bioetl.interfaces.cli.commands.run.dispatch_cli_callback"),
        ):
            result = cli_runner.invoke(cli, args)
        assert result.exit_code == 0, result.output
        warning = f"{flag} is ignored without {companion}"
        assert (warning in result.output) is not enabled

    @pytest.mark.parametrize("cached", [False, True])
    def test_run_warns_when_cached_bronze_bypasses_csv_filter(
        self, cli_runner, mock_registry, tmp_path, cached
    ):
        csv = tmp_path / "input.csv"
        csv.write_text("id\n1\n")
        args = ["run", "--pipeline", "chembl_activity", "--input-csv", str(csv)]
        if cached:
            args.append("--use-cached-bronze")
        with (
            patch("bioetl.interfaces.cli.main.register_all_pipelines"),
            patch("bioetl.interfaces.cli.commands.run.dispatch_cli_callback"),
        ):
            result = cli_runner.invoke(cli, args)
        assert result.exit_code == 0, result.output
        assert ("--input-csv filtering is ignored" in result.output) is cached

    def test_cli_shows_help(self, cli_runner):
        """Test that CLI --help works."""
        result = cli_runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "BioETL - Bioactivity Data ETL Pipeline" in result.output

    def test_cli_version(self, cli_runner):
        """Test that --version shows version."""
        from bioetl import __version__

        result = cli_runner.invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert __version__ in result.output

    def test_helpers_cli_commands__run_help__4b6a5f9c(self, cli_runner):
        """Test that run --help works."""
        result = cli_runner.invoke(cli, ["run", "--help"])
        assert result.exit_code == 0
        assert "--pipeline" in result.output
        assert "--run-type" in result.output
        assert "--resume" in result.output
        assert "--resume-run-id" in result.output
        assert "--resume-manifest-id" in result.output
        assert "--limit" in result.output

    def test_helpers_cli_commands__quarantine_help__12df0561(self, cli_runner):
        """Test that quarantine --help works."""
        result = cli_runner.invoke(cli, ["quarantine", "--help"])
        assert result.exit_code == 0
        assert "Manage quarantine" in result.output

    def test_checkpoint_help__test_cli_commands_interfaces_cli_test_cli_helpers_264(
        self, cli_runner
    ):
        """Test that checkpoint --help works."""
        result = cli_runner.invoke(cli, ["checkpoint", "--help"])
        assert result.exit_code == 0
        assert "Manage checkpoints" in result.output

    def test_maintenance_help(self, cli_runner):
        """Test that maintenance --help works."""
        result = cli_runner.invoke(cli, ["maintenance", "--help"])
        assert result.exit_code == 0
        assert "Maintenance operations" in result.output

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    def test_run_invalid_pipeline_shows_error(
        self, mock_register, cli_runner, mock_registry
    ):
        """Test that invalid pipeline shows error."""
        result = cli_runner.invoke(cli, ["run", "--pipeline", "invalid"])
        assert result.exit_code != 0
        assert "Unknown pipeline" in result.output or "Error" in result.output

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch("bioetl.interfaces.cli.commands.run.asyncio.run")
    def test_run_with_valid_pipeline(
        self, mock_asyncio_run, mock_register, cli_runner, mock_registry
    ):
        """Test that valid pipeline is executed."""
        from bioetl.application.services.execution.pipeline_runner_models import (
            PipelineRunResult,
            RunResult,
        )

        # _run_pipeline_async returns RunResult
        mock_asyncio_run.return_value = RunResult(
            status=PipelineRunResult.SUCCESS,
            pipeline_name="chembl_activity",
            run_id="test-run-id",
            run_type="incremental",
        )

        result = cli_runner.invoke(cli, ["run", "--pipeline", "chembl_activity"])

        # Should have called asyncio.run
        assert result.exit_code == 0, f"Command failed: {result.output}"
        mock_asyncio_run.assert_called_once()

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch(
        "bioetl.interfaces.cli.commands.domains.run.runtime_helpers.get_pipeline_runner_service"
    )
    @patch("bioetl.interfaces.cli.commands.run.ensure_metrics_server_started")
    def test_run_with_limit(
        self,
        mock_ensure_metrics,
        mock_get_service,
        mock_register,
        cli_runner,
        mock_registry,
    ):
        """Test that --limit is passed correctly."""
        from bioetl.application.services.execution.pipeline_runner_models import (
            RunOptions,
            RunResult,
            PipelineRunResult,
        )

        mock_service = MagicMock()
        mock_result = RunResult(
            status=PipelineRunResult.SUCCESS,
            pipeline_name="chembl_activity",
            run_id="test-run-id",
            run_type="incremental",
        )
        mock_service.run = AsyncMock(return_value=mock_result)
        mock_get_service.return_value = mock_service

        # Use patch for asyncio.run that actually runs the coroutine
        with patch(
            "bioetl.interfaces.cli.commands.run.asyncio.run",
            side_effect=lambda coro: asyncio.new_event_loop().run_until_complete(coro),
        ):
            result = cli_runner.invoke(
                cli,
                [
                    "run",
                    "--pipeline",
                    "chembl_activity",
                    "--limit",
                    "100",
                    "--no-health-server",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"

        # Verify limit was passed via RunOptions
        call_args = mock_service.run.call_args
        assert call_args is not None, "service.run was not called"
        pipeline_name = call_args[0][0]
        options = call_args[1]["options"]  # RunOptions
        assert pipeline_name == "chembl_activity"
        assert isinstance(options, RunOptions)
        assert options.limit == 100

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch(
        "bioetl.interfaces.cli.commands.domains.run.runtime_helpers.get_pipeline_runner_service"
    )
    @patch("bioetl.interfaces.cli.commands.run.ensure_metrics_server_started")
    def test_run_with_resume_flag(
        self,
        mock_ensure_metrics,
        mock_get_service,
        mock_register,
        cli_runner,
        mock_registry,
    ):
        """Test that --resume flag is passed correctly."""
        from bioetl.application.services.execution.pipeline_runner_models import (
            RunOptions,
            RunResult,
            PipelineRunResult,
        )

        mock_service = MagicMock()
        mock_result = RunResult(
            status=PipelineRunResult.SUCCESS,
            pipeline_name="chembl_activity",
            run_id="test-run-id",
            run_type="incremental",
        )
        mock_service.run = AsyncMock(return_value=mock_result)
        mock_get_service.return_value = mock_service

        # Use patch for asyncio.run that actually runs the coroutine
        with patch(
            "bioetl.interfaces.cli.commands.run.asyncio.run",
            side_effect=lambda coro: asyncio.new_event_loop().run_until_complete(coro),
        ):
            result = cli_runner.invoke(
                cli,
                [
                    "run",
                    "--pipeline",
                    "chembl_activity",
                    "--resume",
                    "--no-health-server",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"

        # Verify resume was passed via RunOptions
        call_args = mock_service.run.call_args
        assert call_args is not None, "service.run was not called"
        pipeline_name = call_args[0][0]
        options = call_args[1]["options"]  # RunOptions
        assert pipeline_name == "chembl_activity"
        assert isinstance(options, RunOptions)
        assert options.resume is True

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch(
        "bioetl.interfaces.cli.commands.domains.run.runtime_helpers.get_pipeline_runner_service"
    )
    @patch("bioetl.interfaces.cli.commands.run.ensure_metrics_server_started")
    def test_run_with_resume_manifest_id(
        self,
        mock_ensure_metrics,
        mock_get_service,
        mock_register,
        cli_runner,
        mock_registry,
    ):
        """Explicit manifest-pinned resume must be forwarded for ordinary pipelines."""
        from bioetl.application.services.execution.pipeline_runner_models import (
            PipelineRunResult,
            RunOptions,
            RunResult,
        )

        mock_service = MagicMock()
        mock_result = RunResult(
            status=PipelineRunResult.SUCCESS,
            pipeline_name="chembl_activity",
            run_id="test-run-id",
            run_type="incremental",
        )
        mock_service.run = AsyncMock(return_value=mock_result)
        mock_get_service.return_value = mock_service

        with patch(
            "bioetl.interfaces.cli.commands.run.asyncio.run",
            side_effect=lambda coro: asyncio.new_event_loop().run_until_complete(coro),
        ):
            result = cli_runner.invoke(
                cli,
                [
                    "run",
                    "--pipeline",
                    "chembl_activity",
                    "--resume-manifest-id",
                    "manifest-123",
                    "--no-health-server",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        call_args = mock_service.run.call_args
        assert call_args is not None, "service.run was not called"
        options = call_args[1]["options"]
        assert isinstance(options, RunOptions)
        assert options.resume is True
        assert options.resume_manifest_id == "manifest-123"

    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch(
        "bioetl.interfaces.cli.commands.domains.run.runtime_helpers.get_pipeline_runner_service"
    )
    @patch("bioetl.interfaces.cli.commands.run.ensure_metrics_server_started")
    def test_run_with_resume_run_id(
        self,
        mock_ensure_metrics,
        mock_get_service,
        mock_register,
        cli_runner,
        mock_registry,
    ):
        """Explicit run-pinned resume must be forwarded for ordinary pipelines."""
        from bioetl.application.services.execution.pipeline_runner_models import (
            PipelineRunResult,
            RunOptions,
            RunResult,
        )

        mock_service = MagicMock()
        mock_result = RunResult(
            status=PipelineRunResult.SUCCESS,
            pipeline_name="chembl_activity",
            run_id="test-run-id",
            run_type="incremental",
        )
        mock_service.run = AsyncMock(return_value=mock_result)
        mock_get_service.return_value = mock_service

        with patch(
            "bioetl.interfaces.cli.commands.run.asyncio.run",
            side_effect=lambda coro: asyncio.new_event_loop().run_until_complete(coro),
        ):
            result = cli_runner.invoke(
                cli,
                [
                    "run",
                    "--pipeline",
                    "chembl_activity",
                    "--resume-run-id",
                    "12345678-1234-5678-1234-567812345678",
                    "--no-health-server",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        call_args = mock_service.run.call_args
        assert call_args is not None, "service.run was not called"
        options = call_args[1]["options"]
        assert isinstance(options, RunOptions)
        assert options.resume is True
        assert options.resume_run_id == "12345678-1234-5678-1234-567812345678"

    @pytest.mark.parametrize(
        "extra_args", [[], ["--use-cached-bronze"], ["--replay-of-run-id", "parent"]]
    )
    @patch("bioetl.interfaces.cli.main.register_all_pipelines")
    @patch("bioetl.interfaces.cli.commands.run.asyncio.run")
    def test_run_exact_replay_rejected_before_execution(
        self, mock_asyncio_run, mock_register, cli_runner, mock_registry, extra_args
    ):
        """CLI cannot supply the execution run ID, even with replay ancestry."""
        result = cli_runner.invoke(
            cli,
            ["run", "--pipeline", "chembl_activity", "--exact-replay", *extra_args],
        )

        assert result.exit_code == 2
        assert "--exact-replay requires an explicit execution run_id" in result.output
        assert "replay is not available through this CLI" in result.output
        mock_asyncio_run.assert_not_called()


# =============================================================================
# Main entry point test
# =============================================================================


@pytest.mark.unit
class TestMainEntryPoint:
    """Tests for main() entry point."""

    @patch("bioetl.interfaces.cli.main.cli")
    @patch("bioetl.interfaces.cli.main._build_main_registry")
    def test_main_does_not_prebuild_registry(self, mock_build_registry, mock_cli):
        """Main entry point should avoid eager registry construction."""
        from bioetl.interfaces.cli import main

        main()

        mock_build_registry.assert_not_called()
        mock_cli.assert_called_once_with(obj=None)

    @patch("bioetl.interfaces.cli.main.cli")
    @patch("bioetl.interfaces.cli.main._build_main_registry")
    def test_main_calls_cli(self, mock_build_registry, mock_cli):
        """Main entry point should still invoke the CLI group."""
        from bioetl.interfaces.cli import main

        main()

        mock_build_registry.assert_not_called()
        mock_cli.assert_called_once_with(obj=None)

    @patch("bioetl.interfaces.cli.main._build_main_registry")
    def test_help_paths_do_not_build_registry(
        self,
        mock_build_registry,
        cli_runner: CliRunner,
    ) -> None:
        """Help and non-registry commands must stay lightweight."""
        for args in (
            ["health", "--help"],
            ["health", "server", "--help"],
            ["run", "--help"],
        ):
            result = cli_runner.invoke(cli, args)
            assert result.exit_code == 0

        mock_build_registry.assert_not_called()
