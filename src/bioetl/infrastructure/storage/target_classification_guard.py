"""Prevent legacy backfill clear from destroying an enriched target table."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from itertools import combinations
from pathlib import Path
from typing import Literal

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    TARGET_CLASSIFICATION_V36_FIELDS,
    TARGET_CLASSIFICATION_V37_FIELDS,
    TARGET_CLASSIFICATION_V40_FIELDS,
    resolve_physical_table_contract,
)
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_MARKER,
    EFFECTIVE_SUBCLASS_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.infrastructure.storage.target_contract_transition import (
    assert_existing_composite_target_schema,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    assert_target_v40_qualification_pair,
)

_StoredProfile = Literal["V30", "V31", "V32", "V33", "V34", "V35", "V36", "V37", "V40"]
_TargetProfile = Literal["empty"] | _StoredProfile

TARGET_CLASSIFICATION_V32_FIELDS = TARGET_CLASSIFICATION_DETAIL_FIELDS
_PROFILE_CONTRACT_VERSIONS = {
    "V30": "3.0.0",
    "V31": "3.1.0",
    "V32": "3.2.0",
    "V33": "3.3.0",
    "V34": "3.4.0",
    "V35": "3.5.0",
    "V36": "3.6.0",
    "V37": "3.7.0",
    "V40": "4.0.0",
}
_INCOMPLETE_CLASSIFICATION = (
    "incomplete target classification schema; recovery required"
)


_V36_MARKER = TARGET_CLASSIFICATION_V36_FIELDS[0]


@dataclass(frozen=True, slots=True)
class _IsolatedV36Destinations:
    workspace: Path
    root: Path
    standalone: tuple[Path, Path] | None
    composite: tuple[Path, Path] | None
    replay_composite: tuple[Path, Path] | None = None
    reviewed_source_root: Path | None = None


_isolated_v36: ContextVar[_IsolatedV36Destinations | None] = ContextVar(
    "isolated_target_v36_destinations", default=None
)


def _validate_local_paths(
    paths: tuple[Path, ...], *, workspace: Path, root: Path
) -> None:
    for path in paths:
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("V36 requires explicit absolute paths")
        if any(
            part.is_symlink() or part.is_junction() for part in (path, *path.parents)
        ):
            raise ValueError("V36 refuses symlink/junction paths")
    validate_rehearsal_paths(
        {str(index): path for index, path in enumerate(paths)},
        workspace=workspace,
        rehearsal_root=root,
    )


@contextmanager
def isolated_target_v36_destinations(
    *,
    workspace: Path,
    rehearsal_root: Path,
    standalone: tuple[Path, Path] | None = None,
    composite: tuple[Path, Path] | None = None,
) -> Iterator[None]:
    """Authorize exact physical V36 pairs only for one isolated occurrence."""
    paths = (*(standalone or ()), *(composite or ()))
    if not paths:
        raise ValueError("V36 requires at least one isolated destination pair")
    resources = (*paths, rehearsal_root / "reviewed-enzyme-sources")
    _validate_local_paths(resources, workspace=workspace, root=rehearsal_root)
    _require_disjoint_paths(resources)
    token = _isolated_v36.set(
        _IsolatedV36Destinations(workspace, rehearsal_root, standalone, composite)
    )
    try:
        yield
    finally:
        _isolated_v36.reset(token)


def _require_disjoint_paths(paths: tuple[Path, ...]) -> None:
    if any(
        left.is_relative_to(right) or right.is_relative_to(left)
        for left, right in combinations(paths, 2)
    ):
        raise ValueError("V36 requires disjoint destinations and source evidence")


def _require_isolated_v36() -> _IsolatedV36Destinations:
    binding = _isolated_v36.get()
    if binding is None:
        raise ValueError("V36 requires an isolated target destination binding")
    return binding


@contextmanager
def isolated_target_v36_replay_destinations(
    silver_path: Path,
    gold_path: Path,
    *,
    destination: Path,
    reviewed_source_root: Path | None = None,
) -> Iterator[None]:
    """Bind a separate Composite replay pair within the admitted occurrence."""
    binding = _require_isolated_v36()
    if binding.composite is None or binding.replay_composite is not None:
        raise ValueError("V36 replay requires an active parent Composite binding")
    paths = (silver_path, gold_path)
    for layer, path in zip(("silver", "gold"), paths, strict=True):
        layer_root = destination / "output" / layer
        if path == layer_root or not path.is_relative_to(layer_root):
            raise ValueError("V36 replay writer must stay under its output layer")
    if (
        reviewed_source_root is not None
        and reviewed_source_root != destination.parent / "reviewed-enzyme-sources"
    ):
        raise ValueError("V36 replay source evidence must use the replay bundle")
    source = reviewed_source_root or isolated_target_v36_source_root()
    _validate_local_paths(
        (destination, *paths, source), workspace=binding.workspace, root=binding.root
    )
    _require_disjoint_paths(
        (*(binding.standalone or ()), *binding.composite, destination, source)
    )
    token = _isolated_v36.set(
        replace(binding, replay_composite=paths, reviewed_source_root=source)
    )
    try:
        yield
    finally:
        _isolated_v36.reset(token)


def isolated_target_v36_source_root() -> Path:
    """Return the exact directory for optional reviewed raw evidence."""
    binding = _require_isolated_v36()
    path = binding.reviewed_source_root or (binding.root / "reviewed-enzyme-sources")
    _validate_local_paths((path,), workspace=binding.workspace, root=binding.root)
    return path


def _assert_isolated_v36_pair(
    paths: tuple[Path, Path], *, composite: bool = False
) -> None:
    binding = _require_isolated_v36()
    _validate_local_paths(paths, workspace=binding.workspace, root=binding.root)
    expected = binding.composite if composite else binding.standalone
    if binding.replay_composite is not None:
        expected = binding.replay_composite if composite else None
    if paths != expected:
        raise ValueError("V36 writer destinations differ from the bound pair")


def classification_profile_name(fields: frozenset[str]) -> _StoredProfile:
    """Resolve the latest complete additive layer and reject any partial layer."""
    layers: tuple[tuple[_StoredProfile, tuple[str, ...]], ...] = (
        ("V31", TARGET_CLASSIFICATION_FIELDS),
        ("V32", TARGET_CLASSIFICATION_V32_FIELDS),
        ("V33", TARGET_CLASSIFICATION_V33_FIELDS),
        ("V34", TARGET_CLASSIFICATION_V34_FIELDS),
        ("V35", TARGET_CLASSIFICATION_V35_FIELDS),
        ("V36", TARGET_CLASSIFICATION_V36_FIELDS),
    )
    profile: _StoredProfile = "V30"
    required: set[str] = set()
    for version, columns in layers:
        required.update(columns)
        if not fields.isdisjoint(columns):
            if not fields.issuperset(required):
                raise ValueError(_INCOMPLETE_CLASSIFICATION)
            profile = version
    if not fields.isdisjoint(TARGET_CLASSIFICATION_V40_FIELDS):
        if profile != "V35" or not fields.issuperset(
            (*TARGET_CLASSIFICATION_V37_FIELDS, *TARGET_CLASSIFICATION_V40_FIELDS)
        ):
            raise ValueError(_INCOMPLETE_CLASSIFICATION)
        return "V40"
    if not fields.isdisjoint(TARGET_CLASSIFICATION_V37_FIELDS):
        if profile != "V35" or not fields.issuperset(TARGET_CLASSIFICATION_V37_FIELDS):
            raise ValueError(_INCOMPLETE_CLASSIFICATION)
        return "V37"
    return profile


def contract_version_for_profile(profile: str) -> str:
    """Return the hash/table contract bound to one physical profile name."""
    try:
        return _PROFILE_CONTRACT_VERSIONS[profile]
    except KeyError as error:
        raise ValueError("unsupported target table profile") from error


def get_target_table_profile(*, silver_path: Path, gold_path: Path) -> _TargetProfile:
    """Inspect both destinations without constructing or mutating writers."""
    profiles: set[_StoredProfile] = set()
    for path in (silver_path, gold_path):
        table = _open_target_table(path)
        if table is None:
            continue
        profile = classification_profile_name(table.fields)
        if profile == "V36":
            table.validate_projection_version()
        if profile == "V37":
            table.validate_effective_projection_version()
        if profile == "V40":
            table.validate_v40_projection()
        profiles.add(profile)
    if len(profiles) > 1:
        if profiles == {"V30", "V31"}:
            raise ValueError("mixed V30/V31 target destinations; recovery required")
        joined = "/".join(sorted(profiles))
        raise ValueError(f"mixed {joined} target destinations; recovery required")
    return next(iter(profiles), "empty")


def assert_target_table_compatibility(
    *,
    silver_path: Path,
    gold_path: Path,
    mode: str,
    destructive: bool = False,
    table_contract: str | None = None,
) -> None:
    """Check both existing tables before the runner can clear either one.

    Empty candidate destinations are allowed. Contract changes require migration.
    off/shadow against an enriched table requires a real rollback.
    """
    contract = resolve_physical_table_contract(mode, table_contract)
    paths = (silver_path, gold_path)
    if contract == "3.6.0":
        _assert_isolated_v36_pair(paths)
    if contract == "4.0.0":
        assert_target_v40_qualification_pair(paths, composite=False)
    for path in paths:
        table = _open_target_table(path)
        if table is not None:
            _assert_target_schema_compatibility(table.fields, contract, destructive)
            if contract == "3.6.0":
                table.validate_projection_version()
            if contract == "3.7.0":
                table.validate_effective_projection_version()
            if contract == "4.0.0":
                table.validate_v40_projection()


def assert_composite_target_table_compatibility(
    *, silver_path: Path, gold_path: Path, gold_contract_version: str
) -> None:
    """Validate both real merged outputs before a target pair can be written."""
    if gold_contract_version == "1.6.0":
        _assert_isolated_v36_pair((silver_path, gold_path), composite=True)
    if gold_contract_version == "2.0.0":
        assert_target_v40_qualification_pair((silver_path, gold_path), composite=True)
    validate_unlogged_paths = gold_contract_version in {"1.6.0", "1.7.0", "2.0.0"}
    existing_layers: list[str] = []
    for layer, path in (("Silver", silver_path), ("Gold", gold_path)):
        if not validate_unlogged_paths and not (path / "_delta_log").is_dir():
            continue
        try:
            table = _open_target_table(path)
            if table is not None:
                assert_existing_composite_target_schema(
                    table.fields, gold_contract_version
                )
                table.validate_composite_projection_version(gold_contract_version)
                existing_layers.append(layer)
        except ValueError as error:
            error.add_note(f"Composite target {layer} destination: {path}")
            raise
    if gold_contract_version in {"1.7.0", "2.0.0"} and len(existing_layers) == 1:
        raise ValueError(
            f"Composite target {gold_contract_version} requires a complete Silver/Gold destination pair; "
            f"only {existing_layers[0]} exists"
        )


@dataclass(frozen=True, slots=True)
class _OpenedTargetTable:
    fields: frozenset[str]
    validate_projection_version: Callable[[], None]
    validate_effective_projection_version: Callable[[], None]
    validate_v40_projection: Callable[[], None]

    def validate_composite_projection_version(self, contract: str) -> None:
        if contract == "2.0.0":
            self.validate_v40_projection()
        elif contract == "1.7.0":
            self.validate_effective_projection_version()
        elif contract == "1.6.0":
            self.validate_projection_version()


def _open_target_table(path: Path) -> _OpenedTargetTable | None:
    """Read the schema and defer the projection-value check until needed."""
    if not path.exists() or (path.is_dir() and not any(path.iterdir())):
        return None
    if not (path / "_delta_log").is_dir():
        raise ValueError("unrecognised target directory; refusing pre-backfill clear")

    from deltalake import DeltaTable
    from deltalake.exceptions import DeltaError

    try:
        table = DeltaTable(str(path))
    except DeltaError as error:
        raise ValueError(f"unreadable Delta target directory: {error}") from error

    def validate_marker(column: str, version: str, profile: str) -> None:
        from pyarrow import types
        from pyarrow.dataset import field

        dataset = table.to_pyarrow_dataset()
        dtype = dataset.schema.field(column).type
        if not (types.is_string(dtype) or types.is_large_string(dtype)):
            raise ValueError(
                f"{profile} projection version column must contain strings"
            )
        marker = field(column)
        invalid = marker.is_null() | (marker != version)
        if dataset.count_rows(filter=invalid):
            raise ValueError(
                f"{profile} target table contains an unknown projection version"
            )

    def validate_v40() -> None:
        validate_marker(EFFECTIVE_SUBCLASS_MARKER, EFFECTIVE_SUBCLASS_V4_VERSION, "V40")
        validate_marker(
            EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
            EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
            "V40",
        )

    fields = frozenset(field.name for field in table.schema().fields)
    return _OpenedTargetTable(
        fields,
        lambda: validate_marker(_V36_MARKER, ENZYME_SUBCLASS_PROJECTION_VERSION, "V36"),
        lambda: validate_marker(
            EFFECTIVE_SUBCLASS_MARKER, EFFECTIVE_SUBCLASS_VERSION, "V37"
        ),
        validate_v40,
    )


def _assert_legacy_contract(profile: str, table_contract: str) -> None:
    if table_contract == "3.0.0" and profile != "V30":
        raise ValueError(
            f"{profile} target requires physical rollback before legacy writes"
        )
    if table_contract == "3.1.0" and profile == "V30":
        raise ValueError("V30 target requires complete-cohort migration before enrich")
    if table_contract == "3.1.0" and profile in {"V32", "V33"}:
        raise ValueError(
            f"physical table contract 3.1.0 cannot write an existing {profile} target table"
        )


def _assert_v32_contract(profile: str, table_contract: str) -> None:
    if table_contract != "3.2.0":
        return
    if profile in {"V30", "V31"}:
        raise ValueError(
            "physical table contract 3.2.0 requires an empty destination or an existing "
            "V32 table; migration is a later task"
        )
    if profile == "V33":
        raise ValueError(
            "physical table contract 3.2.0 cannot write an existing V33 target table"
        )


def _assert_scoped_contract(profile: str, table_contract: str) -> None:
    expected = {
        "3.3.0": "V33",
        "3.4.0": "V34",
        "3.5.0": "V35",
        "3.6.0": "V36",
        "3.7.0": "V37",
        "4.0.0": "V40",
    }.get(table_contract)
    if expected is not None and profile != expected:
        raise ValueError(
            f"physical table contract {table_contract} requires an empty destination or an existing "
            f"{expected} table; migration is a later task"
        )


def _assert_destructive_profile(profile: str, destructive: bool) -> None:
    if destructive and profile != "V30":
        raise ValueError(
            f"{profile} target requires staged complete-cohort migration before destructive writes"
        )


def _assert_target_schema_compatibility(
    fields: frozenset[str], table_contract: str, destructive: bool
) -> None:
    """Require one coherent contract and preserve existing enriched tables."""
    profile = classification_profile_name(fields)
    if (
        profile in {"V37", "V40"}
        and table_contract != _PROFILE_CONTRACT_VERSIONS[profile]
    ):
        raise ValueError(
            f"{profile} target requires physical rollback before writing contract {table_contract}"
        )
    if profile == "V36" and table_contract != "3.6.0":
        raise ValueError(
            f"V36 target requires physical rollback before writing contract {table_contract}"
        )
    if profile in {"V34", "V35"} and table_contract not in {
        contract_version_for_profile(profile),
        "3.5.0",
        "3.6.0",
    }:
        raise ValueError(
            f"{profile} target requires physical rollback before writing contract {table_contract}"
        )
    _assert_legacy_contract(profile, table_contract)
    _assert_v32_contract(profile, table_contract)
    _assert_scoped_contract(profile, table_contract)
    _assert_destructive_profile(profile, destructive)


__all__ = [
    "TARGET_CLASSIFICATION_FIELDS",
    "TARGET_CLASSIFICATION_V32_FIELDS",
    "assert_composite_target_table_compatibility",
    "assert_target_table_compatibility",
    "classification_profile_name",
    "contract_version_for_profile",
    "get_target_table_profile",
    "isolated_target_v36_destinations",
    "isolated_target_v36_replay_destinations",
    "isolated_target_v36_source_root",
]
