#!/usr/bin/env python3
"""Shared path helpers for BioETL scripts."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING

_TOOLKIT_PILOT = os.environ.get("BIOETL_RF002_TOOLKIT") == "1"


def resolve_repo_root() -> Path:
    """Resolve the repository root directory."""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").exists() and (parent / "scripts").exists():
            return parent
    return current.parents[0]


REPO_ROOT = resolve_repo_root()


def ensure_path_within_root(path: Path, root: Path) -> Path:
    """Resolve ``path`` and refuse values that escape ``root``.

    Used at filesystem write/read sinks so static path-injection analyzers can
    see an explicit containment check before I/O.

    Callers that intentionally write outside the repository (CLI ``--root``,
    unit-test fixtures) must pass that directory as ``root``.
    """
    resolved_root = root.resolve()
    resolved_path = path.expanduser().resolve(strict=False)
    if resolved_root != resolved_path and resolved_root not in resolved_path.parents:
        raise ValueError(
            f"refusing path outside {resolved_root.as_posix()}: {resolved_path.as_posix()}"
        )
    return resolved_path


def ensure_repo_path(path: Path, *, root: Path | None = None) -> Path:
    """Resolve ``path`` and require it to stay under the repository root."""
    return ensure_path_within_root(path, root or REPO_ROOT)


def resolve_cli_path(
    path: str | Path,
    *,
    root: Path | None = None,
) -> Path:
    """Resolve a CLI path argument relative to ``root`` and confine it.

    Relative values are joined under ``root`` (default: repository root) before
    the containment check. Use this as the standard sink-side guard for
    Sonar pythonsecurity:S8707 (CLI path taint / filesystem escape).
    """
    if _TOOLKIT_PILOT:
        from bioetl_engineering.context import toolkit_context

        return toolkit_context(root or REPO_ROOT, repo_root=REPO_ROOT).input_path(path)
    base = (root or REPO_ROOT).expanduser().resolve(strict=False)
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    return ensure_path_within_root(candidate, base)


def resolve_output_path(
    path: str | Path,
    *,
    root: Path | None = None,
) -> Path:
    """Resolve a write/read path that may intentionally leave the repository.

    Relative paths are confined under ``root`` (default: repository root).
    Absolute paths under that root stay confined. Absolute paths outside the
    default repository root are accepted as explicit external destinations
    (pytest fixtures, operator ``--output`` / evidence directories), even when
    callers pass ``root=REPO_ROOT`` for relative-path resolution. Prefer
    ``resolve_cli_path`` when the surface must stay strictly in-repo.
    """
    base = (root or REPO_ROOT).expanduser().resolve(strict=False)
    if _TOOLKIT_PILOT:
        from bioetl_engineering.context import toolkit_context

        return toolkit_context(base, repo_root=REPO_ROOT, outputs=(path,)).output_path(
            path
        )
    candidate = Path(path).expanduser()
    was_absolute = candidate.is_absolute()
    if not was_absolute:
        candidate = base / candidate
    resolved = candidate.resolve(strict=False)
    try:
        return ensure_path_within_root(resolved, base)
    except ValueError:
        # Explicit absolute destinations outside the default repo are allowed.
        # Custom non-repo roots still fail closed so fixtures stay confined.
        default_root = REPO_ROOT.expanduser().resolve(strict=False)
        if was_absolute and base == default_root:
            return resolved
        raise


def rebuild_confined_path(path: Path, *, root: Path) -> Path:
    """Rebuild *path* from trusted *root* plus relative parts (S8707).

    ``ensure_path_within_root`` / ``resolve_cli_path`` still leave a tainted
    Path object. Joining the confined relative parts onto the resolved root
    produces a new path that static analyzers treat as sanitized.
    """
    base = root.expanduser().resolve(strict=False)
    confined = ensure_path_within_root(path, base)
    relative = confined.relative_to(base)
    if str(relative) in {"", "."}:
        return base
    return base.joinpath(*relative.parts)


def confined_io_path(
    path: str | Path,
    *,
    root: Path | None = None,
    allow_external_absolute: bool = False,
) -> Path:
    """Sanitize a CLI/LLM path, then rebuild it under *root* for I/O (S8707).

    ``allow_external_absolute=True`` keeps ``resolve_output_path`` semantics
    for pytest fixtures and operator ``--output`` directories.
    """
    base = (root or REPO_ROOT).expanduser().resolve(strict=False)
    resolved = (
        resolve_output_path(path, root=base)
        if allow_external_absolute
        else resolve_cli_path(path, root=base)
    )
    try:
        return rebuild_confined_path(resolved, root=base)
    except ValueError:
        if allow_external_absolute:
            return resolved
        raise


def read_text_confined(
    path: str | Path,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
    allow_external_absolute: bool = False,
) -> str:
    """Read UTF-8 text after confining *path* under *root* (S8707).

    The filesystem sink stays inside this helper so tainted CLI/LLM paths
    never reach ``Path.read_text`` at call sites.
    """
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    return resolved.read_text(encoding=encoding)  # NOSONAR - confined path


def read_text_confined_or_none(
    path: str | Path,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
    allow_external_absolute: bool = False,
) -> str | None:
    """Like :func:`read_text_confined` but return ``None`` for missing files."""
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    if not resolved.is_file():  # NOSONAR - confined path
        return None
    return resolved.read_text(encoding=encoding)  # NOSONAR - confined path


@dataclass(frozen=True)
class StagedTextOutput:
    """A prepared text file whose publication is explicitly deferred."""

    destination: Path
    temporary: Path

    def publish(self) -> Path:
        """Atomically replace the destination with the prepared contents."""
        os.replace(self.temporary, self.destination)
        return self.destination


@contextmanager
def stage_text_confined(
    path: str | Path,
    data: str,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
    allow_external_absolute: bool = False,
) -> Iterator[StagedTextOutput]:
    """Prepare a confined output and clean its temporary file on context exit."""
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    if _TOOLKIT_PILOT:
        with _toolkit_stage_text(
            resolved, data, root=resolved.parent, encoding=encoding
        ) as staged:
            yield staged
        return
    resolved.parent.mkdir(parents=True, exist_ok=True)  # NOSONAR - confined path
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".bioetl-", suffix=".tmp", dir=resolved.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            handle.write(data)  # NOSONAR - confined parent of rebuilt path
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            try:
                mode = resolved.stat().st_mode & 0o777
            except FileNotFoundError:
                pass
            else:
                os.chmod(temporary, mode)
        yield StagedTextOutput(resolved, temporary)
    finally:
        temporary.unlink(missing_ok=True)


def write_text_confined(
    path: str | Path,
    data: str,
    *,
    root: Path | None = None,
    encoding: str = "utf-8",
    allow_external_absolute: bool = False,
) -> Path:
    """Atomically publish text after confining its path and preparing parents."""
    with stage_text_confined(
        path,
        data,
        root=root,
        encoding=encoding,
        allow_external_absolute=allow_external_absolute,
    ) as output:
        return output.publish()


def read_bytes_confined(
    path: str | Path,
    *,
    root: Path | None = None,
    allow_external_absolute: bool = False,
) -> bytes:
    """Read raw bytes after confining *path* under *root*."""
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    return resolved.read_bytes()  # NOSONAR - confined path


def write_bytes_confined(
    path: str | Path,
    data: bytes,
    *,
    root: Path | None = None,
    allow_external_absolute: bool = False,
) -> Path:
    """Write raw bytes after confining *path* under *root*."""
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    if _TOOLKIT_PILOT:
        return _toolkit_write_bytes(resolved, data, root=resolved.parent)
    resolved.parent.mkdir(parents=True, exist_ok=True)  # NOSONAR - confined path
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".bioetl-", suffix=".tmp", dir=resolved.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)  # NOSONAR - confined parent of rebuilt path
        os.replace(temporary, resolved)  # NOSONAR - confined parent of rebuilt path
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return resolved


def open_confined(
    path: str | Path,
    mode: str = "r",
    *,
    root: Path | None = None,
    encoding: str | None = None,
    newline: str | None = None,
    allow_external_absolute: bool = False,
) -> IO[str] | IO[bytes]:
    """Open *path* after confining it under *root* (S8707).

    Write/append/create modes create parent directories inside the helper.
    The file object is opened on the rebuilt confined path; tainted inputs
    never reach ``Path.open`` at call sites.
    """
    resolved = confined_io_path(
        path, root=root, allow_external_absolute=allow_external_absolute
    )
    if any(flag in mode for flag in ("w", "a", "x", "+")):
        resolved.parent.mkdir(  # NOSONAR - confined path
            parents=True, exist_ok=True
        )
    return resolved.open(  # NOSONAR - confined path
        mode, encoding=encoding, newline=newline
    )


def argparse_repo_path(value: str) -> Path:
    """``argparse`` ``type=`` callback that confines paths to the repo root."""
    return resolve_cli_path(value)


def ensure_local_http_url(url: str) -> str:
    """Validate a CLI HTTP(S) base URL for local operator tooling (S8703 SSRF).

    Allows only loopback / docker-internal hostnames commonly used by BioETL
    observability probes. Refuses arbitrary remote hosts.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"unsupported URL scheme for local probe: {url!r}")
    host = (parsed.hostname or "").lower()
    allowed = {
        "localhost",
        "127.0.0.1",
        "::1",
        "prometheus",
        "pushgateway",
        "grafana",
        "host.docker.internal",
        "bioetl",
    }
    if host not in allowed and not host.endswith(".localhost"):
        raise ValueError(
            f"refusing non-local URL host for operator probe: {host or url!r}"
        )
    return url.strip().rstrip("/")


def ensure_safe_cli_argv(command: list[str]) -> list[str]:
    """Reject shell metacharacters in argv tokens (pythonsecurity:S8705).

    Callers must still invoke subprocesses with a list form (never
    ``shell=True``). This check blocks accidental injection via CLI-derived
    tokens before the process is spawned.
    """
    # Backslashes are ordinary characters in list-form subprocess arguments and
    # are required as path separators on Windows.  They only gain shell escape
    # semantics when a command string is parsed by a shell, which callers of
    # this guard explicitly must not use.
    forbidden = set(";&|><`$\n\r")
    cleaned: list[str] = []
    for token in command:
        if not isinstance(token, str) or not token:
            raise ValueError(f"invalid argv token: {token!r}")
        if any(ch in forbidden for ch in token):
            raise ValueError(
                f"refusing argv token with shell metacharacters: {token!r}"
            )
        # Rebuild a fresh string so static command-injection analyzers treat
        # the returned argv as sanitized (pythonsecurity:S8701).
        cleaned.append("".join(token))
    return list(cleaned)


def confine_cli_paths(
    namespace: object,
    *attr_names: str,
    root: Path | None = None,
) -> object:
    """Resolve and confine path-like attributes on an argparse namespace.

    Attributes set to ``None`` are skipped. Non-path values are coerced via
    ``Path`` before confinement. Intended for CLI entrypoints so Sonar
    pythonsecurity:S8707 sees a sanitizer before filesystem sinks.
    """
    base = root or REPO_ROOT
    for name in attr_names:
        value = getattr(namespace, name, None)
        if value is None:
            continue
        setattr(namespace, name, resolve_cli_path(value, root=base))
    return namespace


if TYPE_CHECKING:
    # Both backends accept the arguments used by the two I/O adapters above.
    _toolkit_stage_text = stage_text_confined
    _toolkit_write_bytes = write_bytes_confined
elif _TOOLKIT_PILOT:
    from research_devkit.paths import (
        StagedTextOutput as StagedTextOutput,
        ensure_safe_cli_argv as ensure_safe_cli_argv,
        ensure_path_within_root as ensure_path_within_root,
        rebuild_confined_path as rebuild_confined_path,
        stage_text_confined as _toolkit_stage_text,
        write_bytes_confined as _toolkit_write_bytes,
    )
