#!/usr/bin/env python3
"""Shared CLI dispatch helpers for repository script routers."""

from __future__ import annotations

import importlib
import inspect
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_TOOLKIT_PILOT = os.environ.get("BIOETL_RF002_TOOLKIT") == "1"


@dataclass(frozen=True)
class CommandSpec:
    """Describe how a router command should be executed."""

    runner: str
    target: str
    prefix_args: tuple[str, ...] = ()


def module_command(module_name: str, *prefix_args: str) -> CommandSpec:
    """Dispatch to a Python module via ``python -m``."""
    return CommandSpec("module", module_name, tuple(prefix_args))


def python_command(script_name: str, *prefix_args: str) -> CommandSpec:
    """Dispatch to a Python script relative to the router directory."""
    return CommandSpec("python", script_name, tuple(prefix_args))


def shell_command(script_name: str, *prefix_args: str) -> CommandSpec:
    """Dispatch to a shell script relative to the router directory."""
    return CommandSpec("shell", script_name, tuple(prefix_args))


def _run_module_command_in_process(spec: CommandSpec, argv: list[str]) -> int:
    """Run a module command in-process to avoid nested subprocess transport hangs."""
    module = importlib.import_module(spec.target)
    main = getattr(module, "main", None)
    if not callable(main):
        raise AttributeError(f"{spec.target} does not expose a callable main()")

    forwarded_argv = [*spec.prefix_args, *argv]
    original_argv = sys.argv
    try:
        sys.argv = [spec.target, *forwarded_argv]
        try:
            parameter_count = len(inspect.signature(main).parameters)
        except (TypeError, ValueError):
            parameter_count = 0

        if parameter_count == 0 and forwarded_argv:
            print(
                f"{spec.target}.main() does not accept command arguments",
                file=sys.stderr,
            )
            return 2
        result = main(forwarded_argv) if parameter_count else main()
    except SystemExit as exc:  # NOSONAR - intentional CLI exit-code bridge
        # Intentional in-process CLI dispatch: convert SystemExit to a return
        # code so module runners do not tear down the parent process (S5754).
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        # Non-integer SystemExit payloads are unexpected; re-raise for operators.
        raise
    finally:
        sys.argv = original_argv

    if result is None:
        return 0
    if isinstance(result, int):
        return result
    raise TypeError(f"{spec.target}.main() returned non-integer result: {result!r}")


def _python_runner_env() -> dict[str, str]:
    """Build child env for ``python`` runners with repo root on ``PYTHONPATH``.

    Direct script execution sets ``sys.path[0]`` to the target file's directory,
    so ``scripts`` (excluded from the editable package) is not importable unless
    the repository root precedes inherited ``PYTHONPATH`` entries.
    """
    from scripts.engineering.common.repo_paths import resolve_repo_root

    child_env = os.environ.copy()
    inherited = [
        part for part in child_env.get("PYTHONPATH", "").split(os.pathsep) if part
    ]
    child_env["PYTHONPATH"] = os.pathsep.join([str(resolve_repo_root()), *inherited])
    return child_env


def run_command(
    spec: CommandSpec,
    argv: list[str],
    *,
    base_dir: Path | None = None,
) -> int:
    """Execute a command spec and return its process exit code."""
    if _TOOLKIT_PILOT and not (spec.runner == "shell" and os.name == "nt"):
        from research_devkit.cli_dispatch import run_command as toolkit_run

        child_environment = _python_runner_env() if spec.runner == "python" else None
        return toolkit_run(spec, argv, base_dir=base_dir, env=child_environment)

    command: list[str]
    child_env: dict[str, str] | None = None

    if spec.runner == "module":
        return _run_module_command_in_process(spec, argv)
    elif spec.runner == "python":
        if base_dir is None:
            raise ValueError("base_dir is required for python command specs")
        command = [
            sys.executable,
            str((base_dir / spec.target).resolve()),
            *spec.prefix_args,
            *argv,
        ]
        child_env = _python_runner_env()
    elif spec.runner == "shell":
        if base_dir is None:
            raise ValueError("base_dir is required for shell command specs")
        script_path = (base_dir / spec.target).resolve()
        if os.name == "nt":
            # #10641: native Windows bash (WSL bash.exe) mangles
            # Windows paths (backslashes become escapes) and cannot run
            # these POSIX scripts against a Windows checkout. Fail closed
            # with actionable guidance instead of a cryptic bash error.
            print(
                f"Shell script '{spec.target}' requires a POSIX bash "
                "(Git Bash or WSL); refusing to run it under native Windows.",
                file=sys.stderr,
            )
            print(
                "On native Windows PowerShell use the OS-specific wrapper "
                "documented in README.md (Mixed Windows + WSL Development), "
                "e.g. .\\scripts\\engineering\\dev\\setup_env_windows.ps1, "
                "or run this command from Git Bash/WSL.",
                file=sys.stderr,
            )
            return 2
        command = [
            "bash",
            str(script_path),
            *spec.prefix_args,
            *argv,
        ]
    else:  # pragma: no cover - defensive guard for invalid local usage
        raise ValueError(f"Unsupported command runner: {spec.runner}")

    from scripts.engineering.common.repo_paths import ensure_safe_cli_argv

    command = ensure_safe_cli_argv([str(token) for token in command])
    return subprocess.run(  # NOSONAR - argv via ensure_safe_cli_argv
        command, check=False, env=child_env
    ).returncode


def print_help(help_text: str) -> None:
    """Print router help text without adding extra newlines."""
    print(help_text, end="")


def print_unknown_command(
    command_name: str,
    available: Mapping[str, CommandSpec],
    *,
    extra_available: tuple[str, ...] = (),
    sort_available: bool = False,
) -> int:
    """Print a consistent unknown-command message and return exit code 2."""
    names = [*available.keys(), *extra_available]
    if sort_available:
        names = sorted(names)
    print(f"Unknown command: {command_name}", file=sys.stderr)
    print(f"Available: {', '.join(names)}", file=sys.stderr)
    return 2


def dispatch_cli(
    argv: list[str] | None,
    *,
    help_text: str,
    commands: Mapping[str, CommandSpec],
    base_dir: Path | None = None,
    extra_available: tuple[str, ...] = (),
    sort_available: bool = False,
) -> int:
    """Run a standard router main function."""
    args = argv if argv is not None else sys.argv[1:]

    if not args or args[0] in {"--help", "-h"}:
        print_help(help_text)
        return 0

    command_name, rest = args[0], args[1:]
    spec = commands.get(command_name)
    if spec is None:
        return print_unknown_command(
            command_name,
            commands,
            extra_available=extra_available,
            sort_available=sort_available,
        )

    return run_command(spec, rest, base_dir=base_dir)


if _TOOLKIT_PILOT:
    from research_devkit.cli_dispatch import (
        CommandSpec as CommandSpec,
        module_command as module_command,
        python_command as python_command,
        shell_command as shell_command,
        print_help as print_help,
        print_unknown_command as print_unknown_command,
    )
