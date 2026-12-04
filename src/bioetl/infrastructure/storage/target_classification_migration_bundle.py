"""Workspace path guards, physical copies and journaled pair restoration."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path

from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _active_contract_version,
    _dependency_schema_versions,
    _public_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal as TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationTransition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    backup_target_dependencies,
    collect_target_candidate_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _JOURNAL_JSON as _JOURNAL_JSON,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _save as _journal_save,
)
from bioetl.infrastructure.storage.target_migration_path_guards import (
    TargetMigrationPaths as TargetMigrationPaths,
)
from bioetl.infrastructure.storage.target_migration_path_guards import (
    _migration_resource_names as _migration_resource_names,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _assert_rollback_renames_supported as _assert_rollback_renames_supported,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _matches_hashes as _matches_hashes,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _preserve_displaced as _preserve_displaced,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _rename_no_replace as _rename_no_replace,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _restore_source as _restore_source,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _tree_hashes as _tree_hashes,
)
from bioetl.infrastructure.storage.target_migration_physical_ops import (
    _verify_restore_pairs as _verify_restore_pairs,
)
from iuphar_target_class.stage0.io import sha256_file

__all__ = [
    "_JOURNAL_JSON",
    "TargetMigrationJournal",
    "TargetMigrationPaths",
    "_assert_rollback_renames_supported",
    "_matches_hashes",
    "_migration_resource_names",
    "_preserve_displaced",
    "_rename_no_replace",
    "_restore_source",
    "_tree_hashes",
    "_verify_restore_pairs",
]


def _backup_canonical_tables(
    checked: dict[str, Path], before: dict[str, dict[str, str]]
) -> None:
    for name in before:
        source = checked[name]
        target = checked["backup"] / ("copy-" + name)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
        if _tree_hashes(target) != before[name]:
            raise ValueError("physical migration backup hash mismatch")
    if any(_tree_hashes(checked[name]) != hashes for name, hashes in before.items()):
        raise ValueError("canonical target changed during backup; refuse promotion")


def _save(backup: Path, state: Mapping[str, object]) -> None:
    """Publish the migration journal through the unique-temp journal writer."""
    _journal_save(backup, state)


def _restore_one_pair(
    name: str, paths: dict[str, Path], state: TargetMigrationJournal
) -> None:
    backup = paths["backup"]
    live = paths[name]
    original = backup / ("original-" + name)
    if not original.exists():
        if not live.exists() or _tree_hashes(live) != state["original_hashes"][name]:
            raise ValueError("cannot identify original tables during recovery")
    else:
        if live.exists():
            _preserve_displaced(live, backup / ("failed-" + name))
        original.rename(live)
    state.setdefault("restored", []).append(name)
    _save(backup, state)


def _restore_pairs(paths: dict[str, Path], state: TargetMigrationJournal) -> None:
    restored = state.setdefault("restored", [])
    for name in reversed(state["moved"]):
        if name not in restored:
            _restore_one_pair(name, paths, state)
    for name, hashes in state["original_hashes"].items():
        if not paths[name].exists() or _tree_hashes(paths[name]) != hashes:
            raise ValueError("original rollback bytes changed")
    state["phase"] = "rolled_back"
    _save(paths["backup"], state)


def _is_promoted_config(paths: TargetMigrationPaths, destination: Path) -> bool:
    return destination == paths.config.resolve() or (
        paths.composite_config is not None
        and destination == paths.composite_config.resolve()
    )


def _restore_external_dependency(workspace: Path, relative: str, digest: str) -> None:
    try:
        verify_target_dependencies(workspace, {relative: digest})
    except FileNotFoundError as error:
        raise ValueError("external rehearsal dependency is missing") from error


def _restore_occurrence_dependency(
    paths: TargetMigrationPaths,
    workspace: Path,
    root: Path | None,
    relative: str,
    digest: str,
    state: TargetMigrationJournal,
) -> None:
    source = paths.backup / "dependencies" / relative
    if (
        state["dependency_backups"].get(source.relative_to(workspace).as_posix())
        != digest
    ):
        raise ValueError("dependency backup identity differs from the original")
    verify_target_dependencies(
        workspace, {source.relative_to(workspace).as_posix(): digest}
    )
    destination = workspace / relative
    if destination.exists() or not publish_bytes_if_absent(
        destination, source.read_bytes(), trusted_base=root or workspace
    ):
        verify_target_dependencies(workspace, {relative: digest})
    restored = state.setdefault("restored_dependencies", [])
    if relative not in restored:
        restored.append(relative)
        _save(paths.backup, state)


def _restore_dependencies(
    paths: TargetMigrationPaths,
    state: TargetMigrationJournal,
    *,
    rehearsal_root: Path | None = None,
) -> None:
    """Restore pinned bytes without writing outside a rehearsal occurrence."""
    workspace = paths.workspace.resolve(strict=True)
    root = rehearsal_root.resolve(strict=True) if rehearsal_root is not None else None
    for relative, digest in state["dependencies"].items():
        destination = workspace / relative
        if _is_promoted_config(paths, destination):
            # Promoted configs differ; their verified originals are restored
            # by the journaled pair operation below.
            continue
        if root is not None and not destination.resolve().is_relative_to(root):
            _restore_external_dependency(workspace, relative, digest)
            continue
        _restore_occurrence_dependency(paths, workspace, root, relative, digest, state)


def _recorded_restoration(
    workspace: Path, state: TargetMigrationJournal
) -> Path | None:
    recorded = state.get("fk_restoration")
    if not isinstance(recorded, dict) or "path" not in recorded:
        return None
    manifest = workspace / str(recorded["path"])
    if sha256_file(manifest) != recorded["sha256"]:
        raise ValueError("target FK restoration digest mismatch")
    return manifest


def _build_prepared_state(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    before: dict[str, dict[str, str]],
    validation: dict[str, object],
    fk_restoration: dict[str, object],
    dependencies: dict[str, str],
    dependency_backups: dict[str, str],
    candidate_profiles: dict[str, str],
    legacy_include_fields: tuple[str, ...],
    deployment: TargetDeploymentBinding | None,
    transition: TargetMigrationTransition,
    pins: dict[str, dict[str, object]] | None,
) -> TargetMigrationJournal:
    """Assemble the prepared migration journal from validated inputs."""
    return {
        "artifact": "bioetl_target_migration",
        "schema_version": 2,
        "phase": "prepared",
        "paths": {k: str(v) for k, v in checked.items()},
        "original_hashes": before,
        "candidate_hashes": {
            name: _tree_hashes(checked["candidate_" + name]) for name in before
        },
        "validation": validation,
        "moved": [],
        "activated": [],
        "legacy_include_fields": list(legacy_include_fields),
        "assay_hashes": _tree_hashes(checked["assay"]),
        "deployment_binding": deployment.document() if deployment else {},
        "dependencies": dependencies,
        "dependency_backups": dependency_backups,
        "source_profile": transition.source_profile,
        "destination_profile": transition.destination_profile,
        "source_contract_version": transition.source_contract_version,
        "destination_contract_version": transition.destination_contract_version,
        "table_versions": _public_pins(pins),
        "candidate_profiles": candidate_profiles,
        "config_contract_version": _active_contract_version(checked["config"]),
        # On-disk YAML active_version. The effective enrich contract is
        # destination_contract_version, not this declared document version.
        "destination_config_contract_version": _active_contract_version(
            checked["candidate_config"]
        ),
        "dependency_schema_versions": _dependency_schema_versions(
            paths.workspace, dependencies
        ),
        "fk_restoration": fk_restoration,
    }


def _add_offline_candidate_dependencies(
    workspace: Path, dependencies: dict[str, str], candidate: tuple[Path, str] | None
) -> dict[str, str]:
    if candidate is None:
        return dependencies
    profile, digest = candidate
    candidate_dependencies = collect_target_candidate_dependencies(
        workspace=workspace, profile=profile, profile_sha256=digest
    )
    for name, candidate_digest in candidate_dependencies.items():
        if name in dependencies and dependencies[name] != candidate_digest:
            raise ValueError("target dependency changed during collection")
        dependencies[name] = candidate_digest
    return dict(sorted(dependencies.items()))


def _backup_bundle(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    dependencies: dict[str, str],
    names: tuple[str, ...],
) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    checked["backup"].mkdir(parents=True, exist_ok=False)
    dependency_backups = backup_target_dependencies(
        workspace=paths.workspace,
        dependencies=dependencies,
        destination=checked["backup"] / "dependencies",
    )
    before = {name: _tree_hashes(checked[name]) for name in names}
    for name in before:
        source = checked[name]
        target = checked["backup"] / ("copy-" + name)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
        if _tree_hashes(target) != before[name]:
            raise ValueError("physical migration backup hash mismatch")
    if any(_tree_hashes(checked[name]) != hashes for name, hashes in before.items()):
        raise ValueError("canonical target changed during backup; refuse promotion")
    return before, dependency_backups


def _record_restoration_manifest(
    state: TargetMigrationJournal, workspace: Path, manifest: Path
) -> None:
    relative = manifest.resolve().relative_to(workspace.resolve())
    state["fk_restoration"].update(
        path=relative.as_posix(), sha256=sha256_file(manifest)
    )


def _assert_prepared_identity(
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    deployment: TargetDeploymentBinding | None,
) -> None:
    if state.get("schema_version") not in {1, 2}:
        raise ValueError("unsupported target migration journal")
    if state["phase"] != "prepared" or state["paths"] != {
        key: str(value) for key, value in checked.items()
    }:
        raise ValueError("migration is not the prepared occurrence")
    if state.get("deployment_binding") != (deployment.document() if deployment else {}):
        raise ValueError("deployment settings/config changed since preparation")


def _assert_rollback_journal(
    state: TargetMigrationJournal, names: tuple[str, ...]
) -> None:
    moved, activated = state["moved"], state["activated"]
    restored = state.get("restored", [])
    if (
        not isinstance(moved, list)
        or not isinstance(activated, list)
        or not isinstance(restored, list)
        or moved != list(names[: len(moved)])
        or activated != list(names[: len(activated)])
        or len(moved) - len(activated) not in (0, 1)
        or restored != list(reversed(moved))[: len(restored)]
        or set(state["original_hashes"]) != set(names)
        or set(state["candidate_hashes"]) != set(names)
        or (
            state["phase"] == "promoted"
            and (tuple(moved) != names or tuple(activated) != names)
        )
    ):
        raise ValueError("rollback journal has an incomplete or invalid bundle")


def _assert_rollback_originals(
    checked: dict[str, Path], state: TargetMigrationJournal
) -> None:
    for name in state["original_hashes"]:
        original = checked[name]
        if name in state["moved"] and name not in state.get("restored", []):
            original = checked["backup"] / ("original-" + name)
        if not original.exists():
            # A retry can follow a completed pair restoration, including a
            # crash before its journal save, or a saved move before rename.
            # Only the verified original bytes at the live path qualify.
            original = checked[name]
        if (
            not original.exists()
            or _tree_hashes(original) != state["original_hashes"][name]
        ):
            raise ValueError("original rollback bytes changed")


def _bundle_names(isolated_rehearsal: bool) -> tuple[str, ...]:
    if isolated_rehearsal:
        return (
            "silver",
            "gold",
            "composite_silver",
            "composite_gold",
            "composite_config",
            "config",
        )
    return ("silver", "gold", "config")
