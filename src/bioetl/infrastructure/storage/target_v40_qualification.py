"""Physical target destinations for one isolated target qualification."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_classification_correction_contract import (
    CandidatePolicy,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile


@dataclass(frozen=True, slots=True)
class _Qualification:
    workspace: Path
    root: Path
    standalone: tuple[Path, Path]
    composite: tuple[Path, Path] | None
    table_contract: str
    replay_composite: tuple[Path, Path] | None = None


_binding: ContextVar[_Qualification | None] = ContextVar(
    "isolated_target_qualification", default=None
)


def _verify_paths(binding: _Qualification) -> None:
    destinations = (
        *binding.standalone,
        *(binding.composite or ()),
        *(binding.replay_composite or ()),
    )
    # Reject relative and `..` segments before nesting checks so
    # Path.is_relative_to cannot mis-order unresolved destinations.
    if any(not path.is_absolute() or ".." in path.parts for path in destinations):
        raise ValueError(
            "Target qualification requires absolute destinations without '..'"
        )
    if any(
        a.is_relative_to(b) or b.is_relative_to(a)
        for a, b in combinations(destinations, 2)
    ):
        raise ValueError("Target qualification requires disjoint target destinations")
    if any(
        part.is_symlink() or part.is_junction()
        for path in destinations
        for part in (path, *path.parents)
    ):
        raise ValueError("Target qualification refuses redirected table destinations")
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(destinations)},
        workspace=binding.workspace,
        rehearsal_root=binding.root,
    )


@contextmanager
def isolated_target_qualification_destinations(
    *,
    workspace: Path,
    rehearsal_root: Path,
    standalone: tuple[Path, Path],
    composite: tuple[Path, Path] | None = None,
    table_contract: str = "4.0.0",
) -> Iterator[None]:
    """Fence the qualification subprocess to explicitly named candidate sinks."""
    if table_contract not in {"3.7.0", "4.0.0"}:
        raise ValueError("Unsupported target qualification contract")
    binding = _Qualification(
        workspace, rehearsal_root, standalone, composite, table_contract
    )
    _verify_paths(binding)
    token = _binding.set(binding)
    try:
        yield
    finally:
        _binding.reset(token)


@contextmanager
def isolated_target_qualification_replay_destinations(
    silver_path: Path, gold_path: Path, *, destination: Path, table_contract: str
) -> Iterator[None]:
    """Rebind only the verified replay outputs inside the qualification root."""
    binding = _binding.get()
    if binding is None:
        if table_contract == "4.0.0":
            raise ValueError("V40 replay requires an isolated qualification root")
        yield
        return
    _verify_contract(binding, table_contract)
    composite = binding.composite
    if composite is None or binding.replay_composite is not None:
        raise ValueError("Target replay requires a parent Composite qualification pair")
    replay = (silver_path, gold_path)
    for layer, path in zip(("silver", "gold"), replay, strict=True):
        layer_root = destination / "output" / layer
        if path == layer_root or not path.is_relative_to(layer_root):
            raise ValueError("Target replay writer must stay under its output layer")
    replacement: _Qualification = _Qualification(
        binding.workspace,
        binding.root,
        binding.standalone,
        composite,
        binding.table_contract,
        replay,
    )
    _verify_paths(replacement)
    token = _binding.set(replacement)
    try:
        yield
    finally:
        _binding.reset(token)


def target_qualification_active(*, table_contract: str, composite: bool) -> bool:
    """Check if this writer has an admitted local qualification pair."""
    binding = _binding.get()
    if binding is None:
        return False
    _verify_contract(binding, table_contract)
    _verify_paths(binding)
    if composite and binding.composite is None:
        raise ValueError("Target qualification has no approved Composite pair")
    return True


def assert_target_qualification_pair(
    paths: tuple[Path, Path], *, table_contract: str, composite: bool
) -> None:
    """Enforce the bound physical sinks whenever the local context is active."""
    binding = _binding.get()
    if binding is None:
        if table_contract == "4.0.0":
            raise ValueError("V40 writer requires an isolated qualification root")
        return
    _verify_contract(binding, table_contract)
    _verify_paths(binding)
    expected = (
        (binding.replay_composite or binding.composite)
        if composite
        else binding.standalone
    )
    if paths != expected:
        raise ValueError(
            "Target qualification writer destinations differ from the bound pair"
        )


def _verify_contract(binding: _Qualification, table_contract: str) -> None:
    if binding.table_contract != table_contract:
        raise ValueError(
            "Target writer contract differs from the qualification contract"
        )


def load_candidate_policy(root: Path, profile: LoadedIupharProfile) -> CandidatePolicy:
    """Bind the isolated V40 qualification to its exact source receipt."""
    path = root / "candidate-v4" / "admission-v1.json"
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError("Missing target candidate admission") from exc
    policy = CandidatePolicy(data)
    if (
        policy.profile_sha256 != profile.profile_sha256
        or policy.acceptance_sha256 != profile.acceptance_sha256
        or policy.snapshot_sha256 != profile.snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("Target candidate admission differs from the source receipt")
    return policy
