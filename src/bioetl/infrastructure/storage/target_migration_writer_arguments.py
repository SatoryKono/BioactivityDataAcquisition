"""Command-line argument vocabulary for target migration writer detection."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path


def _bioetl_arguments(argv: Sequence[str]) -> list[str]:
    for index, arg in enumerate(argv):
        is_cli_module = (
            arg == "bioetl.interfaces.cli" and index > 0 and argv[index - 1] == "-m"
        )
        if is_cli_module or Path(arg).name.lower() in {
            "bioetl",
            "bioetl.exe",
            "bioetl-script.py",
        }:
            args = list(argv[index + 1 :])
            return args[1:] if args[:1] == ["--"] else args
    return []


_WRITER_VALUE_OPTIONS = frozenset(
    [
        "--pipeline",
        "--source",
        "--composite",
        "--run-type",
        "--limit",
        "--start-offset",
        "--input-csv",
        "--filter-column",
        "--filter-field",
        "--vacuum-retention-days",
        "--resume-run-id",
        "--resume-manifest-id",
        "--debug-export-dir",
        "--debug-export-format",
        "--cached-bronze-path",
        "--cached-bronze-date",
        "--required-persistence-profile",
        "--replay-of-run-id",
        "--replay-of-manifest-id",
        "--health-port",
        "--observability-backend-port",
        "--breakpoints",
        "--mode",
        "--seed-limit",
        "--enrich-only",
        "--force-enricher",
        "--only-steps",
        "--reconciliation-mode",
        "--log-level",
        "--execution-context",
        "--force-steps",
        "--repair-steps",
    ]
)
