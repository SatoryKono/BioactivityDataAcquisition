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
from contextlib import ExitStack, contextmanager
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
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _JOURNAL_JSON,
    TargetMigrationPaths,
    _assert_rollback_renames_supported,
    _migration_resource_names,
    _rename_no_replace,
    _restore_dependencies,
    _restore_pairs,
    _tree_hashes,
    _verify_restore_pairs,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_plan_profiles,
    _assert_recorded_candidates,
    _assert_recorded_contracts,
    _assert_recorded_versions,
    _assert_source_profiles,
    _candidate_profiles,
    _fk_restoration,
    _source_pins,
    _target_ids,
)
from bioetl.infrastructure.storage.target_classification_migration_preparation import (
    backup_originals,
    build_prepared_state,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    _assert_canonical_cutover,
    migration_status,
    require_rf009_fk_restoration,
    resolve_target_migration_transition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    migration_lock_root,
    validate_deployment_binding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    backup_target_dependencies,
    collect_target_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import (
    _open_directory,
    _save,
)
from bioetl.infrastructure.storage.target_migration_prepared_checks import (
    _add_offline_candidate_dependencies,
    _assert_prepared_identity,
    _record_preparation_extras,
    _recorded_restoration,
    _verify_bound_recovery,
    _verify_prepared_bytes,
    _verify_prepared_qualification,
)
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
    assert_composite_rehearsal_context,
    assert_rehearsal_or_live_cutover,
    collect_synthetic_rehearsal_dependencies,
    validate_composite_rehearsal,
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
    name = ".bioetl-target-migration.lock"
    # Kernel locks are released on descriptor close, including process exit.
    # The POSIX directory lock also survives replacement of the lock file;
    # the lock root itself must remain in place throughout the operation.
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with ExitStack() as stack:
        if sys.platform == "win32":
            path = root.resolve(strict=True) / name
            descriptor = os.open(path, flags, 0o600)
            handle = stack.enter_context(os.fdopen(descriptor, "r+b"))
            entry = path.lstat()
        else:
            directory = stack.enter_context(_open_directory(root))
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            descriptor = os.open(name, flags, 0o600, dir_fd=directory)
            handle = stack.enter_context(os.fdopen(descriptor, "r+b"))
            entry = os.stat(name, dir_fd=directory, follow_symlinks=False)
        opened = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(entry.st_mode)
            or opened.st_nlink != 1
            or not os.path.samestat(opened, entry)
        ):
            raise ValueError("migration lock must be a single-link regular file")
        if not opened.st_size:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _collect_preparation_dependencies(
    checked: dict[str, Path],
    workspace: Path,
    restoration_manifest: Path | None,
    offline_candidate: tuple[Path, str] | None,
    deployment: TargetDeploymentBinding | None,
    rehearsal_evidence: CompositeRehearsalEvidence | None,
    *,
    synthetic: bool,
) -> dict[str, str]:
    """Collect the selected profile closure before preserving its bytes."""
    if synthetic and deployment is not None and rehearsal_evidence is not None:
        dependencies = collect_synthetic_rehearsal_dependencies(
            checked, workspace, deployment, rehearsal_evidence
        )
    else:
        dependencies = collect_target_dependencies(
            workspace=workspace,
            configs=(checked["config"], checked["candidate_config"]),
            restoration_manifest=restoration_manifest,
        )
    return _add_offline_candidate_dependencies(
        workspace, dependencies, offline_candidate
    )


def _validate_preparation_candidates(
    checked: dict[str, Path],
    workspace: Path,
    legacy_include_fields: tuple[str, ...],
    restoration_manifest: Path | None,
    source_profile: str,
    deployment: TargetDeploymentBinding | None,
    rehearsal_evidence: CompositeRehearsalEvidence | None,
    *,
    synthetic: bool,
) -> dict[str, object]:
    """Validate standalone candidates and, for a rehearsal, the composite pair."""
    validation = validate_target_candidate(
        checked,
        legacy_include_fields,
        workspace=workspace,
        restoration_manifest=restoration_manifest,
        source_profile=source_profile,
        synthetic_binding=deployment if synthetic else None,
    )
    if synthetic and deployment is not None and rehearsal_evidence is not None:
        validation["composite"] = validate_composite_rehearsal(
            checked,
            workspace,
            deployment,
            source_profile,
            legacy_include_fields,
            rehearsal_evidence,
        )
    return validation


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
    rehearsal_evidence: CompositeRehearsalEvidence | None = None,
) -> TargetMigrationJournal:
    """Back up the deployment and an optional externally pinned offline candidate.

    The candidate is preservation-only; it does not grant runtime acceptance.
    """
    synthetic = is_synthetic_rehearsal(deployment) and destination_profile == "V33"
    transition = resolve_target_migration_transition(
        source_profile, destination_profile, synthetic_rehearsal=synthetic
    )
    checked = paths.checked(allow_composite=synthetic)
    validate_deployment_binding(checked, deployment)
    assert_composite_rehearsal_context(
        checked,
        deployment,
        rehearsal_evidence,
        synthetic=synthetic,
        destination_profile=destination_profile,
    )
    lock_root = migration_lock_root(
        checked, workspace=paths.workspace, binding=deployment
    )
    with _lock(lock_root):
        pins = _source_pins(checked)
        if synthetic and pins is None:
            raise ValueError("V33 rehearsal requires every source Delta version")
        _assert_source_profiles(pins, transition)
        candidate_profiles = _candidate_profiles(checked, transition)
        validation = _validate_preparation_candidates(
            checked,
            paths.workspace,
            legacy_include_fields,
            restoration_manifest,
            transition.source_profile,
            deployment,
            rehearsal_evidence,
            synthetic=synthetic,
        )
        fk_restoration = _fk_restoration(
            pins,
            restored_gold=checked["candidate_gold"] if restoration_manifest else None,
        )
        dependencies = _collect_preparation_dependencies(
            checked,
            paths.workspace,
            restoration_manifest,
            offline_candidate,
            deployment,
            rehearsal_evidence,
            synthetic=synthetic,
        )
        qualification = add_candidate_qualification(
            paths.workspace, dependencies, candidate_qualification
        )
        validate_rehearsal_dependencies(
            checked,
            dependencies,
            workspace=paths.workspace,
            binding=deployment.document() if deployment else {},
        )
        checked["backup"].mkdir(parents=True, exist_ok=False)
        dependency_backups = backup_target_dependencies(
            workspace=paths.workspace,
            dependencies=dependencies,
            destination=checked["backup"] / "dependencies",
        )
        before = backup_originals(checked)
        state = build_prepared_state(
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
        _record_preparation_extras(
            paths.workspace, state, qualification, restoration_manifest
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
    rehearsal_evidence: CompositeRehearsalEvidence | None = None,
) -> TargetMigrationJournal:
    """Cut over a validated complete bundle, retaining originals for rollback."""
    _assert_canonical_cutover(deployment, cutover_authority)
    synthetic = is_synthetic_rehearsal(deployment)
    checked = paths.checked(allow_composite=synthetic)
    validate_deployment_binding(checked, deployment)
    lock_root = migration_lock_root(
        checked, workspace=paths.workspace, binding=deployment
    )
    with _lock(lock_root):
        state = cast(
            "TargetMigrationJournal",
            orjson.loads((checked["backup"] / _JOURNAL_JSON).read_bytes()),
        )
        _assert_prepared_identity(checked, state, deployment)
        _assert_plan_profiles(state, source_profile, destination_profile)
        transition = resolve_target_migration_transition(
            str(state.get("source_profile", "V30")),
            str(state.get("destination_profile", "V31")),
            synthetic_rehearsal=synthetic,
        )
        assert_composite_rehearsal_context(
            checked,
            deployment,
            rehearsal_evidence,
            synthetic=synthetic,
            destination_profile=transition.destination_profile,
        )
        restoration_manifest = _recorded_restoration(paths.workspace, state)
        _assert_recorded_versions(
            checked, state, restoration_manifest=restoration_manifest
        )
        _assert_recorded_contracts(checked, state, paths.workspace)
        _assert_recorded_candidates(checked, transition, state)
        validate_rehearsal_dependencies(
            checked,
            state["dependencies"] | state["dependency_backups"],
            workspace=paths.workspace,
            binding=state["deployment_binding"],
        )
        verify_target_dependencies(paths.workspace, state["dependencies"])
        verify_target_dependencies(paths.workspace, state["dependency_backups"])
        _verify_prepared_qualification(paths.workspace, state)
        _verify_prepared_bytes(checked, state)
        if _tree_hashes(checked["assay"]) != state["assay_hashes"]:
            raise ValueError("assay reference cohort changed since preparation")
        validate_target_candidate(
            checked,
            tuple(state["legacy_include_fields"]),
            workspace=paths.workspace,
            restoration_manifest=restoration_manifest,
            source_profile=transition.source_profile,
            synthetic_binding=deployment if synthetic else None,
        )
        assert_rehearsal_or_live_cutover(
            checked,
            paths.workspace,
            state,
            transition.source_profile,
            deployment,
            rehearsal_evidence,
            synthetic=synthetic,
        )
        _assert_rollback_renames_supported(checked)
        state["phase"] = "promoting"
        _save(checked["backup"], state)
        try:
            for name in _migration_resource_names(checked):
                state["moved"].append(name)
                _save(checked["backup"], state)
                _rename_no_replace(
                    checked[name], checked["backup"] / ("original-" + name)
                )
                _rename_no_replace(checked["candidate_" + name], checked[name])
                state["activated"].append(name)
                _save(checked["backup"], state)
            for name in _migration_resource_names(checked):
                if _tree_hashes(checked[name]) != state["candidate_hashes"][name]:
                    raise ValueError(
                        "activated target bundle differs from validated bytes"
                    )
        except (OSError, ValueError):
            _restore_dependencies(paths, state)
            _restore_pairs(checked, state)
            raise
        state["phase"] = "promoted"
        _save(checked["backup"], state)
        return state


def rollback_target_migration(
    paths: TargetMigrationPaths,
    *,
    source_profile: str | None = None,
    destination_profile: str | None = None,
    deployment: TargetDeploymentBinding | None = None,
) -> TargetMigrationJournal:
    """Restore paired physical tables plus original configuration, never clear."""
    checked = paths.checked(allow_composite=is_synthetic_rehearsal(deployment))
    lock_root = migration_lock_root(
        checked, workspace=paths.workspace, binding=deployment
    )
    with _lock(lock_root):
        state = cast(
            "TargetMigrationJournal",
            orjson.loads((checked["backup"] / _JOURNAL_JSON).read_bytes()),
        )
        if state.get("schema_version") not in {1, 2}:
            raise ValueError("unsupported target migration journal")
        if deployment is not None:
            if state.get("deployment_binding") != deployment.document():
                raise ValueError("rollback binding differs from the prepared bundle")
        elif state.get("deployment_binding", {}).get("role") == "rehearsal":
            raise ValueError("rehearsal rollback requires an independent binding")
        _assert_plan_profiles(state, source_profile, destination_profile)
        if state["phase"] not in {"promoted", "promoting", "rolled_back"}:
            raise ValueError("migration has no activated bundle to restore")
        if state["paths"] != {k: str(v) for k, v in checked.items()}:
            raise ValueError("rollback paths differ from the prepared bundle")
        validate_rehearsal_dependencies(
            checked,
            state["dependencies"] | state["dependency_backups"],
            workspace=paths.workspace,
            binding=state["deployment_binding"],
        )
        verify_target_dependencies(paths.workspace, state["dependency_backups"])
        if is_synthetic_rehearsal(deployment) and deployment is not None:
            _verify_bound_recovery(checked, state, deployment)
        _verify_restore_pairs(checked, state)
        if state["phase"] == "rolled_back":
            if set(state.get("restored", [])) != set(state["moved"]):
                raise ValueError("rolled back journal has incomplete restored pairs")
            _restore_dependencies(paths, state)
            verify_target_dependencies(paths.workspace, state["dependencies"])
            return state
        _restore_dependencies(paths, state)
        _restore_pairs(checked, state)
        return state
