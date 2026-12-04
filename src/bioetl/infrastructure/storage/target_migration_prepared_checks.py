"""Replay the pinned identity and bytes of a prepared target migration."""

from __future__ import annotations

from pathlib import Path

from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationRecord,
)
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    _matches_hashes,
    _migration_resource_names,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_ops import (
    _assert_candidate_qualification,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _assert_recorded_candidates,
    _assert_recorded_contracts,
    _assert_recorded_versions,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
    TargetMigrationTransition,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_candidate_dependencies,
    verify_target_dependencies,
)
from iuphar_target_class.stage0.io import sha256_file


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


def _verify_bound_recovery(
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    deployment: TargetDeploymentBinding,
) -> None:
    """Check journal claims against the independent config and physical backups."""
    if state["original_hashes"]["config"] != {
        ".": deployment.original_config_sha256
    } or state["candidate_hashes"]["config"] != {
        ".": deployment.deployment_config_sha256
    }:
        raise ValueError("recovery journal config differs from the independent binding")
    for name in _migration_resource_names(checked):
        backup = checked["backup"] / f"copy-{name}"
        if (backup.exists() or backup.is_symlink()) and not _matches_hashes(
            backup, name, state["original_hashes"][name]
        ):
            raise ValueError("recovery journal differs from the physical backup")
        original = checked["backup"] / f"original-{name}"
        if name not in state["moved"] and (original.exists() or original.is_symlink()):
            raise ValueError("recovery journal omits a moved original")


def _verify_prepared_bytes(
    checked: dict[str, Path], state: TargetMigrationJournal
) -> None:
    for name in _migration_resource_names(checked):
        if _tree_hashes(checked[name]) != state["original_hashes"][name]:
            raise ValueError("canonical bytes changed since preparation")
        if (
            _tree_hashes(checked["candidate_" + name])
            != state["candidate_hashes"][name]
        ):
            raise ValueError("candidate bytes changed since validation")


def _record_preparation_extras(
    workspace: Path,
    state: TargetMigrationJournal,
    qualification: CandidateQualificationRecord | None,
    restoration_manifest: Path | None,
) -> None:
    """Pin optional qualification and restoration artifacts in the journal."""
    if qualification is not None:
        state["candidate_qualification"] = qualification
    if restoration_manifest is not None:
        relative = restoration_manifest.resolve().relative_to(workspace.resolve())
        state["fk_restoration"].update(
            path=relative.as_posix(), sha256=sha256_file(restoration_manifest)
        )


def verify_prepared_inputs(
    workspace: Path,
    checked: dict[str, Path],
    state: TargetMigrationJournal,
    transition: TargetMigrationTransition,
    restoration_manifest: Path | None,
) -> None:
    """Recheck the saved versions, dependencies, qualification and original bytes."""
    _assert_recorded_versions(checked, state, restoration_manifest=restoration_manifest)
    _assert_recorded_contracts(checked, state, workspace)
    _assert_recorded_candidates(checked, transition, state)
    validate_rehearsal_dependencies(
        checked,
        state["dependencies"] | state["dependency_backups"],
        workspace=workspace,
        binding=state["deployment_binding"],
    )
    verify_target_dependencies(workspace, state["dependencies"])
    verify_target_dependencies(workspace, state["dependency_backups"])
    _assert_candidate_qualification(workspace, state, silver=checked["silver"])
    _verify_prepared_bytes(checked, state)
    if _tree_hashes(checked["assay"]) != state["assay_hashes"]:
        raise ValueError("assay reference cohort changed since preparation")
