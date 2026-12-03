"""Journaled, paired target-table promotion; no Delta-version-only rollback.

The caller must hold the deployment maintenance window across all old writers.
This module additionally refuses active managed writers and preserves physical
tables/configuration. It never promotes an unvalidated limit-1000 subset.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import orjson

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationInput,
    add_candidate_qualification,
    qualification_from_record,
    verify_candidate_qualification,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _JOURNAL_JSON,
    TargetMigrationPaths,
    _restore_dependencies,
    _restore_pairs,
    _save,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _active_contract_version,
    _assert_plan_profiles,
    _assert_recorded_candidates,
    _assert_recorded_contracts,
    _assert_recorded_versions,
    _assert_source_profiles,
    _candidate_profiles,
    _dependency_schema_versions,
    _fk_restoration,
    _public_pins,
    _rehearsal_table_pins,
    _source_pins,
    _target_ids,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    TargetMigrationTransition,
    _assert_canonical_cutover,
    migration_status,
    require_rf009_fk_restoration,
    resolve_target_migration_transition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_deployment_binding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    backup_target_dependencies,
    collect_target_candidate_dependencies,
    collect_target_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    assert_no_managed_writers,
    validate_target_candidate,
)
from iuphar_target_class.stage0.io import sha256_file

# Re-exported for the existing caller and test surface.
__all__ = [
    "TargetMigrationJournal",
    "TargetMigrationPaths",
    "_lock",
    "_target_ids",
    "_tree_hashes",
    "assert_no_managed_writers",
    "migration_status",
    "prepare_target_migration",
    "promote_target_migration",
    "require_rf009_fk_restoration",
    "resolve_target_migration_transition",
    "rollback_target_migration",
    "sha256_file",
]


@contextmanager
def _lock(root: Path) -> Iterator[None]:
    assert_no_managed_writers()
    path = root.resolve(strict=True) / ".bioetl-target-migration.lock"
    # Keep the inode stable: closing the descriptor releases the kernel lock,
    # including after process termination. A leftover file is not a live owner.
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        handle = os.fdopen(descriptor, "r+b")
    except BaseException:
        os.close(descriptor)
        raise
    with handle:
        opened, entry = os.fstat(handle.fileno()), path.lstat()
        if (
            not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(entry.st_mode)
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (entry.st_dev, entry.st_ino)
        ):
            raise ValueError("migration lock must be an unshared regular file")
        if not opened.st_size:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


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


def prepare_target_migration(
    paths: TargetMigrationPaths,
    *,
    legacy_include_fields: tuple[str, ...],
    deployment: TargetDeploymentBinding | None = None,
    source_profile: str = "V30",
    destination_profile: str = "V31",
    restoration_manifest: Path | None = None,
    offline_candidate: tuple[Path, str] | None = None,
    candidate_qualification: CandidateQualificationInput | None = None,
) -> TargetMigrationJournal:
    """Back up the deployment and an optional externally pinned offline candidate.

    The candidate is preservation-only; it does not grant runtime acceptance.
    """
    isolated_rehearsal = (
        deployment is not None
        and deployment.role == "rehearsal"
        and destination_profile == "V33"
    )
    transition = resolve_target_migration_transition(
        source_profile, destination_profile, isolated_rehearsal=isolated_rehearsal
    )
    checked = paths.checked(isolated_rehearsal=isolated_rehearsal)
    validate_deployment_binding(checked, deployment)
    if isolated_rehearsal:
        _assert_rehearsal_workspace(paths, checked, deployment)
    with _lock(paths.workspace):
        rehearsal_pins = _rehearsal_table_pins(checked) if isolated_rehearsal else {}
        rehearsal_hashes = {
            name: _tree_hashes(checked[name]) for name in rehearsal_pins
        }
        pins = _source_pins(checked)
        if isolated_rehearsal and pins is None:
            raise ValueError("rehearsal source and assay Delta tables must be readable")
        _assert_source_profiles(pins, transition)
        candidate_profiles = _candidate_profiles(checked, transition)
        if isolated_rehearsal and set(candidate_profiles) != {"silver", "gold"}:
            raise ValueError("rehearsal candidate profiles must be readable")
        validation = validate_target_candidate(
            checked,
            legacy_include_fields,
            workspace=paths.workspace,
            restoration_manifest=restoration_manifest,
            source_profile=transition.source_profile,
        )
        if isolated_rehearsal:
            _validate_rehearsal_bindings(checked, deployment, validation)
        fk_restoration = _fk_restoration(
            pins,
            restored_gold=checked["candidate_gold"] if restoration_manifest else None,
        )
        dependencies = collect_target_dependencies(
            workspace=paths.workspace,
            configs=(checked["config"], checked["candidate_config"]),
            restoration_manifest=restoration_manifest,
        )
        dependencies = _add_offline_candidate_dependencies(
            paths.workspace, dependencies, offline_candidate
        )
        if isolated_rehearsal and deployment is not None:
            composite_config = Path(deployment.composite_config_path)
            composite_relative = composite_config.relative_to(
                paths.workspace.resolve()
            ).as_posix()
            if (
                composite_relative in dependencies
                and dependencies[composite_relative]
                != deployment.composite_config_sha256
            ):
                raise ValueError("composite configuration dependency changed")
            dependencies[composite_relative] = deployment.composite_config_sha256
            verify_target_dependencies(
                paths.workspace,
                {composite_relative: deployment.composite_config_sha256},
            )
        qualification = add_candidate_qualification(
            paths.workspace, dependencies, candidate_qualification
        )
        checked["backup"].mkdir(parents=True, exist_ok=False)
        dependency_backups = backup_target_dependencies(
            workspace=paths.workspace,
            dependencies=dependencies,
            destination=checked["backup"] / "dependencies",
        )
        names = _bundle_names(isolated_rehearsal)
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
        if any(
            _tree_hashes(checked[name]) != hashes for name, hashes in before.items()
        ):
            raise ValueError("canonical target changed during backup; refuse promotion")
        if isolated_rehearsal and (
            _rehearsal_table_pins(checked) != rehearsal_pins
            or any(
                _tree_hashes(checked[name]) != hashes
                for name, hashes in rehearsal_hashes.items()
            )
        ):
            raise ValueError("rehearsal tables changed during validation or backup")
        validate_deployment_binding(checked, deployment)
        state = _build_prepared_state(
            paths,
            checked,
            before,
            validation,
            fk_restoration,
            dependencies,
            dependency_backups,
            candidate_profiles,
            legacy_include_fields,
            deployment,
            transition,
            pins,
        )
        if isolated_rehearsal and any(
            state["original_hashes"][name] != rehearsal_hashes[name]
            or state["candidate_hashes"][name] != rehearsal_hashes["candidate_" + name]
            for name in names
            if name != "config"
        ):
            raise ValueError("rehearsal tables changed after candidate validation")
        if qualification is not None:
            state["candidate_qualification"] = qualification
        if isolated_rehearsal:
            state["rehearsal_table_pins"] = rehearsal_pins
        if restoration_manifest is not None:
            relative = restoration_manifest.resolve().relative_to(
                paths.workspace.resolve()
            )
            state["fk_restoration"].update(
                path=relative.as_posix(), sha256=sha256_file(restoration_manifest)
            )
        _save(checked["backup"], state)
        return state


def promote_target_migration(
    paths: TargetMigrationPaths,
    *,
    deployment: TargetDeploymentBinding | None = None,
    source_profile: str | None = None,
    destination_profile: str | None = None,
    cutover_authority: str = "",
) -> TargetMigrationJournal:
    """Cut over a validated complete bundle, retaining originals for rollback."""
    _assert_canonical_cutover(deployment, cutover_authority)
    isolated_rehearsal = (
        deployment is not None
        and deployment.role == "rehearsal"
        and paths.composite_silver is not None
    )
    checked = paths.checked(isolated_rehearsal=isolated_rehearsal)
    validate_deployment_binding(checked, deployment)
    if isolated_rehearsal:
        _assert_rehearsal_workspace(paths, checked, deployment)
    with _lock(paths.workspace):
        state = cast(
            "TargetMigrationJournal",
            orjson.loads((checked["backup"] / _JOURNAL_JSON).read_bytes()),
        )
        _assert_prepared_identity(checked, state, deployment)
        _assert_plan_profiles(state, source_profile, destination_profile)
        transition = resolve_target_migration_transition(
            str(state.get("source_profile", "V30")),
            str(state.get("destination_profile", "V31")),
            isolated_rehearsal=isolated_rehearsal,
        )
        if isolated_rehearsal and transition.destination_profile != "V33":
            raise ValueError("four-table rehearsal requires a V33 destination")
        restoration_manifest = _recorded_restoration(paths.workspace, state)
        _assert_recorded_versions(
            checked, state, restoration_manifest=restoration_manifest
        )
        _assert_recorded_contracts(checked, state, paths.workspace)
        _assert_recorded_candidates(checked, transition, state)
        verify_target_dependencies(paths.workspace, state["dependencies"])
        verify_target_dependencies(paths.workspace, state["dependency_backups"])
        qualification = state.get("candidate_qualification")
        if qualification is not None:
            replayed, _ = verify_candidate_qualification(
                paths.workspace, qualification_from_record(qualification)
            )
            if replayed != qualification:
                raise ValueError("candidate qualification journal changed")
        _verify_prepared_bytes(checked, state, isolated_rehearsal=isolated_rehearsal)
        if isolated_rehearsal and (
            not state.get("rehearsal_table_pins")
            or _rehearsal_table_pins(checked) != state["rehearsal_table_pins"]
        ):
            raise ValueError("rehearsal table identities or versions changed")
        if _tree_hashes(checked["assay"]) != state["assay_hashes"]:
            raise ValueError("assay reference cohort changed since preparation")
        validation = validate_target_candidate(
            checked,
            tuple(state["legacy_include_fields"]),
            workspace=paths.workspace,
            restoration_manifest=restoration_manifest,
            source_profile=transition.source_profile,
        )
        if isolated_rehearsal:
            _validate_rehearsal_bindings(checked, deployment, validation)
        from bioetl.infrastructure.storage.target_contract_transition import (
            assert_live_promotion_allowed,
        )
        from bioetl.infrastructure.storage.target_migration_validation import (
            _candidate_table_contract,
        )

        plan = dict(state)
        plan["table_contract"] = _candidate_table_contract(checked)
        if isolated_rehearsal:
            if plan["table_contract"] != "3.3.0":
                raise ValueError("V33 rehearsal requires contract 3.3.0")
        else:
            assert_live_promotion_allowed(plan)
        _verify_prepared_bytes(checked, state, isolated_rehearsal=isolated_rehearsal)
        if isolated_rehearsal and _rehearsal_table_pins(checked) != state.get(
            "rehearsal_table_pins"
        ):
            raise ValueError("rehearsal table identities or versions changed")
        if isolated_rehearsal:
            backup_device = checked["backup"].stat().st_dev
            if any(
                checked[name].stat().st_dev != backup_device
                or checked["candidate_" + name].stat().st_dev != backup_device
                for name in _bundle_names(True)
            ):
                raise ValueError("rehearsal bundle must use one filesystem")
        state["phase"] = "promoting"
        _save(checked["backup"], state)
        try:
            for name in _bundle_names(isolated_rehearsal):
                state["moved"].append(name)
                _save(checked["backup"], state)
                checked[name].rename(checked["backup"] / ("original-" + name))
                checked["candidate_" + name].rename(checked[name])
                state["activated"].append(name)
                _save(checked["backup"], state)
            for name in _bundle_names(isolated_rehearsal):
                if _tree_hashes(checked[name]) != state["candidate_hashes"][name]:
                    raise ValueError(
                        "activated target bundle differs from validated bytes"
                    )
        except Exception:
            _restore_pairs(checked, state)
            raise
        state["phase"] = "promoted"
        _save(checked["backup"], state)
        return state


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


def _verify_prepared_bytes(
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    *,
    isolated_rehearsal: bool = False,
) -> None:
    names = _bundle_names(isolated_rehearsal)
    if set(state["original_hashes"]) != set(names) or set(
        state["candidate_hashes"]
    ) != set(names):
        raise ValueError("migration journal has an incomplete bundle")
    for name in names:
        if _tree_hashes(checked[name]) != state["original_hashes"][name]:
            raise ValueError("canonical bytes changed since preparation")
        if (
            _tree_hashes(checked["candidate_" + name])
            != state["candidate_hashes"][name]
        ):
            raise ValueError("candidate bytes changed since validation")


def rollback_target_migration(
    paths: TargetMigrationPaths,
    *,
    deployment: TargetDeploymentBinding | None = None,
    source_profile: str | None = None,
    destination_profile: str | None = None,
) -> TargetMigrationJournal:
    """Restore paired physical tables plus original configuration, never clear."""
    isolated_rehearsal = (
        deployment is not None
        and deployment.role == "rehearsal"
        and paths.composite_silver is not None
    )
    checked = paths.checked(isolated_rehearsal=isolated_rehearsal)
    if isolated_rehearsal:
        _assert_rehearsal_workspace(paths, checked, deployment)
    with _lock(paths.workspace):
        state = cast(
            "TargetMigrationJournal",
            orjson.loads((checked["backup"] / _JOURNAL_JSON).read_bytes()),
        )
        _assert_plan_profiles(state, source_profile, destination_profile)
        if state["phase"] not in {"promoted", "promoting"}:
            raise ValueError("migration has no activated bundle to restore")
        if state["paths"] != {k: str(v) for k, v in checked.items()}:
            raise ValueError("rollback paths differ from the prepared bundle")
        if isolated_rehearsal and (
            deployment is None
            or state.get("deployment_binding") != deployment.document()
        ):
            raise ValueError("rollback binding differs from the prepared bundle")
        _assert_rollback_journal(state, _bundle_names(isolated_rehearsal))
        verify_target_dependencies(paths.workspace, state["dependency_backups"])
        _restore_dependencies(
            paths,
            state,
            rehearsal_root=Path(deployment.rehearsal_root)
            if isolated_rehearsal and deployment is not None
            else None,
        )
        for name in state["moved"]:
            original = checked["backup"] / ("original-" + name)
            if name in state.get("restored", []) or not original.exists():
                # A retry can follow a completed pair restoration, including a
                # crash before its journal save, or a saved move before rename.
                # Only the verified original bytes at the live path qualify.
                original = checked[name]
            if (
                not original.exists()
                or _tree_hashes(original) != state["original_hashes"][name]
            ):
                raise ValueError("original rollback bytes changed")
        _restore_pairs(checked, state)
        return state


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


def _bundle_names(isolated_rehearsal: bool) -> tuple[str, ...]:
    if isolated_rehearsal:
        return ("silver", "gold", "composite_silver", "composite_gold", "config")
    return ("silver", "gold", "config")


def _validate_rehearsal_bindings(
    checked: dict[str, Path],
    deployment: TargetDeploymentBinding | None,
    validation: dict[str, object],
) -> None:
    from bioetl.infrastructure.storage.target_migration_composite_validation import (
        validate_composite_target_comparison,
        validate_composite_target_v33_bindings,
    )
    from bioetl.infrastructure.storage.target_migration_row_ops import read_delta

    if (
        deployment is None
        or validation.get("profile_sha256") != deployment.profile_sha256
    ):
        raise ValueError("rehearsal candidate profile differs from its binding")
    for name in ("composite_silver", "composite_gold"):
        validate_composite_target_comparison(
            read_delta(checked[name]), read_delta(checked["candidate_" + name])
        )
    validate_composite_target_v33_bindings(
        read_delta(checked["candidate_composite_silver"]),
        read_delta(checked["candidate_composite_gold"]),
        read_delta(checked["candidate_silver"]),
        profile_sha256=deployment.profile_sha256,
    )
    validation["composite_binding"] = {
        "scope": "preserved rows, current profile and Silver/Gold linkage; "
        "replay and hashes not verified"
    }


def _assert_rehearsal_workspace(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    deployment: TargetDeploymentBinding | None,
) -> None:
    if (
        deployment is None
        or deployment.role != "rehearsal"
        or Path(deployment.approved_workspace).resolve() != paths.workspace.resolve()
    ):
        raise ValueError("four-table rehearsal requires its approved workspace")
    validate_rehearsal_paths(
        checked,
        workspace=paths.workspace,
        rehearsal_root=Path(deployment.rehearsal_root),
    )
