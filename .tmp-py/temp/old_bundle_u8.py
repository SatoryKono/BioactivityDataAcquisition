"""Workspace path guards, physical copies and journaled pair restoration."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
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
    TargetMigrationJournal,
    TargetMigrationTransition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    _require_disjoint_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    backup_target_dependencies,
    collect_target_candidate_dependencies,
    verify_target_dependencies,
)
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_file

_JOURNAL_JSON = "journal.json"


@dataclass(frozen=True, slots=True)
class TargetMigrationPaths:
    """Explicit approved workspace and disjoint physical table/config paths."""

    workspace: Path
    silver: Path
    gold: Path
    assay: Path
    config: Path
    candidate_silver: Path
    candidate_gold: Path
    candidate_config: Path
    backup: Path
    composite_silver: Path | None = None
    composite_gold: Path | None = None
    candidate_composite_silver: Path | None = None
    candidate_composite_gold: Path | None = None
    composite_config: Path | None = None
    candidate_composite_config: Path | None = None

    def checked(self, *, isolated_rehearsal: bool = False) -> dict[str, Path]:
        composite = {
            "composite_silver": self.composite_silver,
            "composite_gold": self.composite_gold,
            "candidate_composite_silver": self.candidate_composite_silver,
            "candidate_composite_gold": self.candidate_composite_gold,
            "composite_config": self.composite_config,
            "candidate_composite_config": self.candidate_composite_config,
        }
        _check_composite_paths(composite, isolated_rehearsal=isolated_rehearsal)
        root = self.workspace.resolve(strict=True)
        paths = {
            name: getattr(self, name).absolute()
            for name in (
                "silver",
                "gold",
                "assay",
                "config",
                "candidate_silver",
                "candidate_gold",
                "candidate_config",
                "backup",
            )
        }
        paths.update(
            {
                name: path.absolute()
                for name, path in composite.items()
                if path is not None
            }
        )
        for path in paths.values():
            _check_path(path, root)
        # Canonicalize only after inspecting the caller's path and ancestors.
        paths = {name: path.resolve() for name, path in paths.items()}
        _require_disjoint_paths(paths)
        return paths


def _check_composite_paths(
    composite: dict[str, Path | None], *, isolated_rehearsal: bool
) -> None:
    if any(path is not None for path in composite.values()):
        if any(path is None for path in composite.values()):
            raise ValueError(
                "composite migration requires all four table paths and both configs"
            )
        if not isolated_rehearsal:
            raise ValueError(
                "four-table promotion is disabled: composite Delta version, history, "
                "binding and maintenance authority validation are not integrated"
            )
    elif isolated_rehearsal:
        raise ValueError(
            "isolated V33 rehearsal requires all four table paths and both configs"
        )


def _check_path(path: Path, root: Path) -> None:
    if path.resolve() == root or not path.resolve().is_relative_to(root):
        raise ValueError("migration path escapes the approved workspace")
    for part in (path, *path.parents):
        if part == root.parent:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError("migration refuses symlink/junction paths")
    if (
        path.name == ".env"
        or path.name.startswith(".env.")
        or path.name.endswith(".env")
    ):
        raise ValueError("environment files cannot enter a migration bundle")


def _tree_hashes(path: Path) -> dict[str, str]:
    if path.is_file():
        return {".": sha256_file(path)}
    result = {}
    for item in sorted(path.rglob("*")):
        _check_path(item, path.resolve())
        if item.is_file():
            result[item.relative_to(path).as_posix()] = sha256_file(item)
    return result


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
    temporary = backup / "journal.tmp"
    temporary.write_bytes(canonical_json_bytes(state))
    temporary.replace(backup / _JOURNAL_JSON)


def _preserve_displaced(live: Path, displaced: Path) -> None:
    if displaced.exists() or displaced.is_symlink():
        raise ValueError("rollback candidate preservation path already exists")
    live.rename(displaced)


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
