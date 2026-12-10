"""Physical target destinations for one local V4 qualification."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)


@dataclass(frozen=True, slots=True)
class _Qualification:
    workspace: Path
    root: Path
    standalone: tuple[Path, Path]
    composite: tuple[Path, Path] | None


_binding: ContextVar[_Qualification | None] = ContextVar(
    "v40_target_qualification", default=None
)


def _verify_paths(binding: _Qualification) -> None:
    destinations = (*binding.standalone, *(binding.composite or ()))
    if len(set(destinations)) != len(destinations):
        raise ValueError("V4 qualification requires distinct target destinations")
    if any(
        part.is_symlink() or part.is_junction()
        for path in destinations
        for part in (path, *path.parents)
    ):
        raise ValueError("V4 qualification refuses redirected table destinations")
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(destinations)},
        workspace=binding.workspace,
        rehearsal_root=binding.root,
    )


@contextmanager
def isolated_target_v40_destinations(
    *,
    workspace: Path,
    rehearsal_root: Path,
    standalone: tuple[Path, Path],
    composite: tuple[Path, Path] | None = None,
) -> Iterator[None]:
    """Fence the qualification subprocess to explicitly named candidate sinks."""
    binding = _Qualification(workspace, rehearsal_root, standalone, composite)
    _verify_paths(binding)
    token = _binding.set(binding)
    try:
        yield
    finally:
        _binding.reset(token)


def target_v40_qualification_active(*, composite: bool) -> bool:
    """Check if this writer has an admitted local qualification pair."""
    binding = _binding.get()
    if binding is None:
        return False
    _verify_paths(binding)
    if composite and binding.composite is None:
        raise ValueError("V4 qualification has no approved Composite pair")
    return True


def assert_target_v40_qualification_pair(
    paths: tuple[Path, Path], *, composite: bool
) -> None:
    """Enforce the bound physical sinks whenever the local context is active."""
    binding = _binding.get()
    if binding is None:
        return
    _verify_paths(binding)
    expected = binding.composite if composite else binding.standalone
    if paths != expected:
        raise ValueError(
            "V4 qualification writer destinations differ from the bound pair"
        )
