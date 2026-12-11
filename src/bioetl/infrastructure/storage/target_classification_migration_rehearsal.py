"""Validation of isolated V33 rehearsal paths, dependencies and table bindings."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import meteorjson as orjson

from bioetl.infrastructure.storage.target_admitted_rehearsal_bundle import (
    _add_offline_candidate_dependencies,
    _assert_prepared_identity,
    _assert_rollback_journal,
    _assert_rollback_originals,
    _build_prepared_state,
    _bundle_names,
    _record_restoration_manifest,
    _recorded_restoration,
    _restore_dependencies,
    _restore_pairs,
)
from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationInput,
    add_candidate_qualification,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _JOURNAL_JSON,
    TargetMigrationPaths,
    _save,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_ops import (
    _assert_candidate_qualification,
    _backup_prepared_bundle,
    _prepare_source_pins,
    _promote_bundle,
    _verify_prepared_bytes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_plan_profiles,
    _assert_recorded_candidates,
    _assert_recorded_contracts,
    _assert_recorded_versions,
    _fk_restoration,
    _rehearsal_table_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    _assert_canonical_cutover,
    resolve_target_migration_transition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_deployment_binding,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_journal_io import _lock
from bioetl.infrastructure.storage.target_migration_validation import (
    _assert_promotion_contract,
    validate_target_candidate,
)


def _add_rehearsal_composite_dependency(
    workspace: Path, dependencies: dict[str, str], deployment: TargetDeploymentBinding
) -> None:
    composite_config = Path(deployment.composite_config_path)
    relative = composite_config.relative_to(workspace.resolve()).as_posix()
    if (
        relative in dependencies
        and dependencies[relative] != deployment.composite_config_sha256
    ):
        raise ValueError("composite configuration dependency changed")
    dependencies[relative] = deployment.composite_config_sha256
    verify_target_dependencies(
        workspace, {relative: deployment.composite_config_sha256}
    )


def _verify_rehearsal_backup(
    checked: dict[str, Path],
    pins: dict[str, dict[str, object]],
    hashes: dict[str, dict[str, str]],
) -> None:
    if _rehearsal_table_pins(checked) != pins or any(
        _tree_hashes(checked[name]) != digest for name, digest in hashes.items()
    ):
        raise ValueError("rehearsal tables changed during validation or backup")


def _verify_rehearsal_state(
    state: TargetMigrationJournal,
    names: tuple[str, ...],
    hashes: dict[str, dict[str, str]],
) -> None:
    if any(
        state["original_hashes"][name] != hashes[name]
        or state["candidate_hashes"][name] != hashes["candidate_" + name]
        for name in names
        if name not in {"config", "composite_config"}
    ):
        raise ValueError("rehearsal tables changed after candidate validation")


def _assert_rehearsal_same_filesystem(checked: dict[str, Path]) -> None:
    backup_device = checked["backup"].stat().st_dev
    if any(
        checked[name].stat().st_dev != backup_device
        or checked["candidate_" + name].stat().st_dev != backup_device
        for name in _bundle_names(True)
    ):
        raise ValueError("rehearsal bundle must use one filesystem")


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


def prepare_admitted_rehearsal(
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


def promote_admitted_rehearsal(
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


def rollback_admitted_rehearsal(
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
