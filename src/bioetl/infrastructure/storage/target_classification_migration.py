"""Journaled, paired target-table promotion; no Delta-version-only rollback.

The caller must hold the deployment maintenance window across all old writers.
This module additionally refuses active managed writers and preserves physical
tables/configuration. It never promotes an unvalidated limit-1000 subset.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeGuard, cast

import orjson

from bioetl.infrastructure.storage import (
    target_classification_migration_rehearsal as admitted_rehearsal,
)
from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationInput,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _JOURNAL_JSON,
    TargetMigrationPaths,
    _assert_rollback_renames_supported,
    _migration_resource_names,
    _rename_no_replace,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_plan_profiles,
    _assert_source_profiles,
    _candidate_profiles,
    _fk_restoration,
    _source_pins,
    _target_ids,
)
from bioetl.infrastructure.storage.target_classification_migration_preparation import (
    backup_qualified_originals,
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
)
from bioetl.infrastructure.storage.target_migration_composite import (
    CompositeRuntimePolicy,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import _lock, _save
from bioetl.infrastructure.storage.target_migration_prepared_checks import (
    _add_offline_candidate_dependencies,
    _assert_prepared_identity,
    _record_preparation_extras,
    _recorded_restoration,
    verify_prepared_inputs,
)
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
    StandaloneRehearsalEvidence,
    assert_composite_rehearsal_context,
    assert_rehearsal_or_live_cutover,
    collect_synthetic_rehearsal_dependencies,
    collect_v34_rehearsal_dependencies,
    validate_composite_rehearsal,
)
from bioetl.infrastructure.storage.target_migration_restore_pairs import (
    restore_migration_bundle,
    restore_recorded_bundle,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    _candidate_table_contract,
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


def _is_v34_rehearsal(
    deployment: TargetDeploymentBinding | None, destination: str | None
) -> bool:
    return (
        destination == "V34"
        and deployment is not None
        and deployment.role == "rehearsal"
        and not is_synthetic_rehearsal(deployment)
    )


def _has_admitted_composite(
    deployment: TargetDeploymentBinding | None, paths: TargetMigrationPaths
) -> TypeGuard[TargetDeploymentBinding]:
    return (
        deployment is not None
        and deployment.role == "rehearsal"
        and not is_synthetic_rehearsal(deployment)
        and paths.composite_config is not None
    )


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
    runtime_policy: CompositeRuntimePolicy | None,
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
        if runtime_policy is None:
            raise ValueError("synthetic rehearsal requires a CompositeRuntimePolicy")
        validation["composite"] = validate_composite_rehearsal(
            checked,
            workspace,
            deployment,
            source_profile,
            legacy_include_fields,
            rehearsal_evidence,
            runtime_policy,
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
    runtime_policy: CompositeRuntimePolicy | None = None,
    standalone_evidence: StandaloneRehearsalEvidence | None = None,
) -> TargetMigrationJournal:
    """Back up the deployment and an optional externally pinned offline candidate.

    The candidate is preservation-only; it does not grant runtime acceptance.
    """
    if (standalone_evidence is not None) != (destination_profile == "V34"):
        raise ValueError("standalone build evidence is required only for V34")
    if _has_admitted_composite(deployment, paths):
        return admitted_rehearsal.prepare_admitted_rehearsal(
            paths,
            legacy_include_fields=legacy_include_fields,
            deployment=deployment,
            source_profile=source_profile,
            destination_profile=destination_profile,
            restoration_manifest=restoration_manifest,
            offline_candidate=offline_candidate,
            candidate_qualification=candidate_qualification,
        )
    synthetic = is_synthetic_rehearsal(deployment) and destination_profile == "V33"
    v34_rehearsal = _is_v34_rehearsal(deployment, destination_profile)
    transition = resolve_target_migration_transition(
        source_profile,
        destination_profile,
        synthetic_rehearsal=synthetic,
        isolated_rehearsal=v34_rehearsal,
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
        if (synthetic or v34_rehearsal) and pins is None:
            raise ValueError("rehearsal requires every source Delta version")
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
            runtime_policy=runtime_policy,
        )
        fk_restoration = _fk_restoration(
            pins,
            restored_gold=checked["candidate_gold"] if restoration_manifest else None,
        )
        if v34_rehearsal and deployment is not None and standalone_evidence is not None:
            if validation.get("profile_sha256") != deployment.profile_sha256:
                raise ValueError(
                    "V34 candidate profile differs from the rehearsal binding"
                )
            dependencies = collect_v34_rehearsal_dependencies(
                checked,
                paths.workspace,
                deployment,
                legacy_include_fields,
                standalone_evidence,
            )
        else:
            dependencies = _collect_preparation_dependencies(
                checked,
                paths.workspace,
                restoration_manifest,
                offline_candidate,
                deployment,
                rehearsal_evidence,
                synthetic=synthetic,
            )
        qualification, before, dependency_backups = backup_qualified_originals(
            paths.workspace, checked, dependencies, deployment, candidate_qualification
        )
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
    runtime_policy: CompositeRuntimePolicy | None = None,
) -> TargetMigrationJournal:
    """Cut over a validated complete bundle, retaining originals for rollback."""
    if _has_admitted_composite(deployment, paths):
        return admitted_rehearsal.promote_admitted_rehearsal(
            paths,
            deployment=deployment,
            source_profile=source_profile,
            destination_profile=destination_profile,
            cutover_authority=cutover_authority,
        )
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
        recorded_destination = str(state.get("destination_profile", "V31"))
        v34_rehearsal = _is_v34_rehearsal(deployment, recorded_destination)
        transition = resolve_target_migration_transition(
            str(state.get("source_profile", "V30")),
            recorded_destination,
            synthetic_rehearsal=synthetic,
            isolated_rehearsal=v34_rehearsal,
        )
        assert_composite_rehearsal_context(
            checked,
            deployment,
            rehearsal_evidence,
            synthetic=synthetic,
            destination_profile=transition.destination_profile,
        )
        restoration_manifest = _recorded_restoration(paths.workspace, state)
        verify_prepared_inputs(
            paths.workspace, checked, state, transition, restoration_manifest
        )
        validate_target_candidate(
            checked,
            tuple(state["legacy_include_fields"]),
            workspace=paths.workspace,
            restoration_manifest=restoration_manifest,
            source_profile=transition.source_profile,
            synthetic_binding=deployment if synthetic else None,
        )
        if v34_rehearsal:
            if (
                destination_profile != "V34"
                or _candidate_table_contract(checked) != "3.4.0"
            ):
                raise ValueError(
                    "V34 promotion requires the explicit rehearsal contract"
                )
        else:
            assert_rehearsal_or_live_cutover(
                checked,
                paths.workspace,
                state,
                transition.source_profile,
                deployment,
                rehearsal_evidence,
                synthetic=synthetic,
                runtime_policy=runtime_policy,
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
            restore_migration_bundle(paths, checked, state)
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
    if _has_admitted_composite(deployment, paths):
        return admitted_rehearsal.rollback_admitted_rehearsal(
            paths,
            deployment=deployment,
            source_profile=source_profile,
            destination_profile=destination_profile,
        )
    checked = paths.checked(allow_composite=is_synthetic_rehearsal(deployment))
    lock_root = migration_lock_root(
        checked, workspace=paths.workspace, binding=deployment
    )
    with _lock(lock_root):
        state = cast(
            "TargetMigrationJournal",
            orjson.loads((checked["backup"] / _JOURNAL_JSON).read_bytes()),
        )
        return restore_recorded_bundle(
            paths, checked, state, deployment, source_profile, destination_profile
        )
