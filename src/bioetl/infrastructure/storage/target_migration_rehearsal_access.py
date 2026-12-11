"""Cooperative reader fencing for an isolated four-table V33 rehearsal."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import meteorjson as orjson

from bioetl.infrastructure.storage.target_classification_migration import _lock
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _migration_resource_names,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    migration_lock_root,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _reject_links,
    verify_target_dependencies,
)


def _reader_state(
    checked: dict[str, Path], deployment: TargetDeploymentBinding
) -> dict[str, object]:
    journal = checked["backup"] / "journal.json"
    _reject_links(journal)
    state = orjson.loads(journal.read_bytes())
    if (
        not isinstance(state, dict)
        or state.get("artifact") != "bioetl_target_migration"
        or state.get("schema_version") != 2
        or state.get("source_profile") not in {"V31", "V32"}
        or state.get("destination_profile") != "V33"
        or state.get("deployment_binding") != deployment.document()
        or state.get("paths") != {name: str(path) for name, path in checked.items()}
    ):
        raise ValueError("reader requires the bound V33 rehearsal journal")
    return state


def _verify_reader_state(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    names: tuple[str, ...],
    deployment: TargetDeploymentBinding,
    state: dict[str, object],
) -> None:
    phase = state.get("phase")
    if phase not in {"prepared", "promoted", "rolled_back"}:
        raise ValueError("rehearsal bundle is incomplete; recovery required")
    expected = state.get(
        "candidate_hashes" if phase == "promoted" else "original_hashes"
    )
    if not isinstance(expected, dict) or any(
        _tree_hashes(checked[name]) != expected.get(name) for name in names
    ):
        raise ValueError("rehearsal bundle differs from its journal")
    dependencies = state.get("dependencies")
    if not isinstance(dependencies, dict):
        raise ValueError("rehearsal dependency closure is missing")
    validate_rehearsal_dependencies(
        checked, dependencies, workspace=paths.workspace, binding=deployment.document()
    )
    if phase == "promoted":
        # Config bytes were checked above; other pinned files must remain put.
        moved_configs = {
            checked[name].relative_to(paths.workspace.resolve()).as_posix()
            for name in ("config", "candidate_config")
        }
        dependencies = {
            name: digest
            for name, digest in dependencies.items()
            if name not in moved_configs
        }
    verify_target_dependencies(paths.workspace, dependencies)


@contextmanager
def read_synthetic_v33_rehearsal(
    paths: TargetMigrationPaths, *, deployment: TargetDeploymentBinding
) -> Iterator[Mapping[str, Path]]:
    """Hold the migration lock while reading one complete synthetic bundle.

    An interrupted promotion is not readable until rollback has completed.
    This guard applies only to readers that enter the context; it does not
    fence uncooperative readers or confer authority for a live cutover.
    """
    if not is_synthetic_rehearsal(deployment):
        raise ValueError("reader fencing is restricted to synthetic rehearsal")
    checked = paths.checked(allow_composite=True)
    names = _migration_resource_names(checked)
    if names != ("silver", "gold", "composite_silver", "composite_gold", "config"):
        raise ValueError("reader fencing requires the complete four-table bundle")
    root = migration_lock_root(checked, workspace=paths.workspace, binding=deployment)
    with _lock(root):
        state = _reader_state(checked, deployment)
        _verify_reader_state(paths, checked, names, deployment, state)
        yield {name: checked[name] for name in names}


__all__ = ["read_synthetic_v33_rehearsal"]
