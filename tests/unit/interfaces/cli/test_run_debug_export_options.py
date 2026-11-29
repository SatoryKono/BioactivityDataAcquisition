"""Regression coverage for run debug-export option forwarding."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from click.testing import CliRunner

from bioetl.application.services.execution.cli_run_orchestration_service import (
    CliRunOrchestrationService,
)
from bioetl.interfaces.cli.commands.domains.run.command_policy import (
    prepare_run_request,
)
from bioetl.interfaces.cli.commands.run import run


@pytest.mark.unit
@pytest.mark.parametrize(
    ("flags", "enabled", "formats", "directory"),
    [
        ([], False, ("csv", "xlsx"), None),
        (
            [
                "--debug-export",
                "--debug-export-format",
                "xlsx",
                "--debug-export-dir",
                "out",
            ],
            True,
            ("xlsx",),
            "out",
        ),
        (
            [
                "--debug-export",
                "--no-debug-export",
                "--debug-export-format",
                "csv",
                "--debug-export-format",
                "xlsx",
            ],
            False,
            ("csv", "xlsx"),
            None,
        ),
    ],
)
def test_run_forwards_debug_export_to_execution_options(
    flags: list[str], enabled: bool, formats: tuple[str, ...], directory: str | None
) -> None:
    """Click values survive command dispatch and real request preparation."""
    with patch(
        "bioetl.interfaces.cli.commands.run._run_command_with_cli_policy"
    ) as dispatch:
        result = CliRunner().invoke(run, ["--pipeline", "chembl_target", *flags])

    assert result.exit_code == 0, result.output
    command_input = dispatch.call_args.args[1]
    request = prepare_run_request(
        service=CliRunOrchestrationService(),
        command_input=command_input,
        exit_func=lambda code: pytest.fail(f"unexpected exit: {code}"),
    )
    assert request.options.debug_export_enabled is enabled
    assert request.options.debug_export_formats == formats
    assert request.options.debug_export_dir == directory
