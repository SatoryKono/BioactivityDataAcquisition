"""Journaled, paired target-table promotion; no Delta-version-only rollback.

The caller must hold the deployment maintenance window across all old writers.
This module additionally refuses active managed writers and preserves physical
tables/configuration. It never promotes an unvalidated limit-1000 subset.
"""

from __future__ import annotations

import os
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
    verify_qualification_frozen_binding,
    verify_qualification_silver_binding,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _JOURNAL_JSON,
    TargetMigrationPaths,
    _add_offline_candidate_dependencies,
    _assert_prepared_identity,
    _assert_rollback_journal,
    _assert_rollback_originals,
    _backup_bundle,
    _build_prepared_state,
    _bundle_names,
    _record_restoration_manifest,
    _recorded_restoration,
    _restore_dependencies,
    _restore_pairs,
    _save,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_plan_profiles,
    _assert_recorded_candidates,
    _assert_recorded_contracts,
    _assert_recorded_versions,
    _assert_source_profiles,
    _candidate_profiles,
    _fk_restoration,
    _rehearsal_table_pins,
    _source_pins,
    _target_ids,
)
from bioetl.infrastructure.storage.target_classification_migration_rehearsal import (
    _add_rehearsal_composite_dependency,
    _assert_rehearsal_same_filesystem,
    _assert_rehearsal_workspace,
    _validate_rehearsal_bindings,
    _verify_rehearsal_backup,
    _verify_rehearsal_state,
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
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    _assert_promotion_contract,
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


def _prepare_source_pins(
    checked: dict[str, Path],
    transition: TargetMigrationTransition,
    *,
    isolated_rehearsal: bool,
) -> tuple[
    dict[str, dict[str, object]],
    dict[str, dict[str, str]],
    dict[str, dict[str, object]] | None,
    dict[str, str],
]:
    rehearsal_pins = _rehearsal_table_pins(checked) if isolated_rehearsal else {}
    rehearsal_hashes = {name: _tree_hashes(checked[name]) for name in rehearsal_pins}
    pins = _source_pins(checked)
    if isolated_rehearsal and pins is None:
        raise ValueError("rehearsal source and assay Delta tables must be readable")
    _assert_source_profiles(pins, transition)
    candidate_profiles = _candidate_profiles(checked, transition)
    if isolated_rehearsal and set(candidate_profiles) != {"silver", "gold"}:
        raise ValueError("rehearsal candidate profiles must be readable")
    return rehearsal_pins, rehearsal_hashes, pins, candidate_profiles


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
        rehearsal_pins, rehearsal_hashes, pins, candidate_profiles = (
            _prepare_source_pins(
                checked, transition, isolated_rehearsal=isolated_rehearsal
            )
        )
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
            _add_rehearsal_composite_dependency(
                paths.workspace, dependencies, deployment
            )
        qualification = add_candidate_qualification(
            paths.workspace, dependencies, candidate_qualification
        )
        names = _bundle_names(isolated_rehearsal)
        before, dependency_backups = _backup_prepared_bundle(
            paths,
            checked,
            dependencies,
            names,
            candidate_qualification=candidate_qualification,
        )
        if isolated_rehearsal:
            _verify_rehearsal_backup(checked, rehearsal_pins, rehearsal_hashes)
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
        if isolated_rehearsal:
            _verify_rehearsal_state(state, names, rehearsal_hashes)
        if qualification is not None:
            state["candidate_qualification"] = qualification
        if isolated_rehearsal:
            state["rehearsal_table_pins"] = rehearsal_pins
        if restoration_manifest is not None:
            _record_restoration_manifest(state, paths.workspace, restoration_manifest)
        _save(checked["backup"], state)
        return state


def _backup_prepared_bundle(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    dependencies: dict[str, str],
    names: tuple[str, ...],
    *,
    candidate_qualification: CandidateQualificationInput | None,
) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """Verify optional qualification binding, then back up the prepared bundle."""
    bound_silver_hashes = None
    if candidate_qualification is not None:
        bound_silver_hashes = _tree_hashes(checked["silver"])
        verify_qualification_frozen_binding(
            paths.workspace, checked["silver"], candidate_qualification
        )
        verify_qualification_silver_binding(
            paths.workspace, checked["silver"], candidate_qualification
        )
    before, dependency_backups = _backup_bundle(paths, checked, dependencies, names)
    if bound_silver_hashes is not None and before["silver"] != bound_silver_hashes:
        raise ValueError("physical Silver changed during qualification binding")
    return before, dependency_backups


def _assert_candidate_qualification(
    workspace: Path,
    state: TargetMigrationJournal,
    *,
    silver: Path,
) -> None:
    qualification = state.get("candidate_qualification")
    if qualification is None:
        return
    recorded = qualification_from_record(qualification)
    replayed, _ = verify_candidate_qualification(workspace, recorded)
    if replayed != qualification:
        raise ValueError("candidate qualification journal changed")
    verify_qualification_frozen_binding(workspace, silver, recorded)
    verify_qualification_silver_binding(workspace, silver, recorded)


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
        _assert_candidate_qualification(
            paths.workspace, state, silver=checked["silver"]
        )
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
        _assert_promotion_contract(
            checked, state, isolated_rehearsal=isolated_rehearsal
        )
        _verify_prepared_bytes(checked, state, isolated_rehearsal=isolated_rehearsal)
        if isolated_rehearsal and _rehearsal_table_pins(checked) != state.get(
            "rehearsal_table_pins"
        ):
            raise ValueError("rehearsal table identities or versions changed")
        if isolated_rehearsal:
            _assert_rehearsal_same_filesystem(checked)
        return _promote_bundle(checked, state, _bundle_names(isolated_rehearsal))


def _promote_bundle(
    checked: dict[str, Path], state: TargetMigrationJournal, names: tuple[str, ...]
) -> TargetMigrationJournal:
    state["phase"] = "promoting"
    _save(checked["backup"], state)
    try:
        for name in names:
            state["moved"].append(name)
            _save(checked["backup"], state)
            checked[name].rename(checked["backup"] / ("original-" + name))
            checked["candidate_" + name].rename(checked[name])
            state["activated"].append(name)
            _save(checked["backup"], state)
        for name in names:
            if _tree_hashes(checked[name]) != state["candidate_hashes"][name]:
                raise ValueError("activated target bundle differs from validated bytes")
    except (OSError, ValueError):
        # Expected filesystem or validation failures can be rolled back here.
        # Unexpected failures leave the saved journal for explicit recovery.
        _assert_rollback_originals(checked, state)
        _restore_pairs(checked, state)
        raise
    state["phase"] = "promoted"
    _save(checked["backup"], state)
    return state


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
        _assert_rollback_originals(checked, state)
        _restore_dependencies(
            paths,
            state,
            rehearsal_root=Path(deployment.rehearsal_root)
            if isolated_rehearsal and deployment is not None
            else None,
        )
        _restore_pairs(checked, state)
        return state
