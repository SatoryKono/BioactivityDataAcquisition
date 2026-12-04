"""Prepare/promote helpers for journaled target-table migration."""

from __future__ import annotations

from pathlib import Path

from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationInput,
    add_candidate_qualification,
    qualification_from_record,
    verify_candidate_qualification,
    verify_qualification_frozen_binding,
    verify_qualification_silver_binding,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _assert_rollback_originals,
    _backup_bundle,
    _bundle_names,
    _restore_pairs,
    _save,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_source_profiles,
    _candidate_profiles,
    _rehearsal_table_pins,
    _source_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    TargetMigrationTransition,
)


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


def _prepare_qualification_inputs(
    workspace: Path,
    checked: dict[str, Path],
    dependencies: dict[str, str],
    candidate_qualification: CandidateQualificationInput | None,
) -> dict[str, object] | None:
    """Record the qualification and pin live silver to its frozen inputs."""
    qualification = add_candidate_qualification(
        workspace, dependencies, candidate_qualification
    )
    if candidate_qualification is not None:
        verify_qualification_frozen_binding(
            workspace, checked["silver"], candidate_qualification
        )
        verify_qualification_silver_binding(
            workspace, checked["silver"], candidate_qualification
        )
    return qualification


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
