"""Project-owned path policy for the explicitly selected RF-002 wheel pilot."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Protocol


class _ConsumerPaths(Protocol):
    def input_path(self, path: str | Path) -> Path: ...

    def output_path(self, path: str | Path) -> Path: ...


def toolkit_context(
    root: Path,
    *,
    repo_root: Path,
    outputs: tuple[str | Path, ...] = (),
) -> _ConsumerPaths:
    """Allow only requested external absolute destinations under the default root."""
    base = root.expanduser().resolve()
    write_roots: list[Path] = []
    if base == repo_root.expanduser().resolve():
        for value in outputs:
            path = Path(value).expanduser()
            if path.is_absolute():
                destination = path.resolve()
                if not destination.is_relative_to(base):
                    write_roots.append(destination.parent)
    context: _ConsumerPaths = import_module("research_devkit").ProjectContext(
        base, write_roots=tuple(write_roots)
    )
    return context
