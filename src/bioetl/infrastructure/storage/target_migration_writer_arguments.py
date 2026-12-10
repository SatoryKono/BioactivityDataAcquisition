"""Command-line argument vocabulary for target migration writer detection."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

import psutil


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
        "--max-isomers-limit",
        "--try-embedding-mode",
        "--stereo-random-seed",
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


def assert_no_managed_writers() -> None:
    """Refuse migration while known pipeline or orchestrated writers live."""
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        if process.info["pid"] == os.getpid():
            continue
        if _managed_writer_command(process.info.get("cmdline") or ()):
            raise RuntimeError(
                f"managed writer is still active: PID {process.info['pid']}"
            )


def _writer_options(args: list[str]) -> list[str]:
    """Keep option values from masquerading as read-only flags or commands."""
    options, remaining = [], iter(args)
    for argument in remaining:
        if argument == "--":
            break
        if argument in _WRITER_VALUE_OPTIONS:
            argument = f"{argument}={next(remaining, '')}"
        options.append(argument)
    return options


def _managed_batch_writer(command: str, options: list[str]) -> bool:
    """Classify composite writers and last-source ChEMBL batches."""
    if command == "run-composite":
        return True
    if "--list-only" in options:
        return False
    for index in range(len(options) - 1, -1, -1):
        option = options[index]
        if option.startswith("--source="):
            return option == "--source=chembl"
    return False


def _managed_writer_command(argv: Sequence[str]) -> bool:
    """Recognize maintained pipeline and orchestrator writer commands."""
    if any("workflow-campaigns" in arg.replace("\\", "/").split("/") for arg in argv):
        return True
    args = _writer_options(_bioetl_arguments(argv))
    if any(flag in args for flag in ("--dry-run", "--help", "-h")):
        return False
    if any(
        args[index : index + 2] == ["workflow", "run"] for index in range(len(args) - 1)
    ):
        return True
    if args[:1] in (["run-all"], ["run-composite"]):
        return _managed_batch_writer(args[0], args[1:])
    return bool({"run", "debug"}.intersection(args)) and (
        "chembl_target" in args or "--pipeline=chembl_target" in args
    )
