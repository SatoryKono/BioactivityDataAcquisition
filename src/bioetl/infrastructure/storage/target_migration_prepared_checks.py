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
    is_synthetic_rehearsal,
    migration_lock_root,
    validate_deployment_binding,
    validate_rehearsal_dependencies,
    validate_rehearsal_paths,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _DependencyCollector,
    _local_path,
    collect_target_candidate_dependencies,
    collect_target_dependencies,
    isolate_synthetic_old_dependencies,
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
    StandaloneRehearsalEvidence,
    _read_document,
    _verify_standalone_build,
    assert_composite_rehearsal_context,
)
from iuphar_target_class.stage0.io import sha256_file


def _preparation_lock_root(
    checked: dict[str, Path],
    workspace: Path,
    deployment: TargetDeploymentBinding | None,
    rehearsal_evidence: CompositeRehearsalEvidence | None,
    *,
    synthetic: bool,
    destination_profile: str,
) -> Path:
    """Validate the bound resources before any lock or backup is written."""
    validate_deployment_binding(checked, deployment)
    assert_composite_rehearsal_context(
        checked,
        deployment,
        rehearsal_evidence,
        synthetic=synthetic,
        destination_profile=destination_profile,
    )
    return migration_lock_root(checked, workspace=workspace, binding=deployment)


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


def collect_v34_rehearsal_dependencies(
    paths: dict[str, Path],
    workspace: Path,
    binding: TargetDeploymentBinding,
    fields: tuple[str, ...],
    evidence: StandaloneRehearsalEvidence,
) -> dict[str, str]:
    """Bind a standalone candidate to the pinned source and build manifests."""
    from bioetl.infrastructure.storage.target_migration_validation import (
        _candidate_table_contract,
    )

    if (
        binding.role != "rehearsal"
        or is_synthetic_rehearsal(binding)
        or "composite_config" in paths
        or _candidate_table_contract(paths) != "3.4.0"
        or _candidate_table_contract({"candidate_config": paths["config"]}) != "3.1.0"
    ):
        raise ValueError("V34 requires an isolated standalone V31 to V34 rehearsal")
    root = Path(binding.rehearsal_root)
    validate_rehearsal_paths(
        {
            **paths,
            "input_manifest": evidence.input_manifest,
            "standalone_manifest": evidence.standalone_manifest,
        },
        workspace=workspace,
        rehearsal_root=root,
    )
    _verify_standalone_build(paths, binding, "V31", fields, evidence)
    collector = _DependencyCollector(workspace.resolve(strict=True))
    collector.add(evidence.input_manifest, evidence.input_manifest_sha256)
    build = _read_document(
        evidence.standalone_manifest, evidence.standalone_manifest_sha256
    )
    collector.add(evidence.standalone_manifest, evidence.standalone_manifest_sha256)
    if build.get("schema_version") != 1:
        raise ValueError("unsupported V34 candidate build manifest schema")
    reference = build.get("evidence_manifest")
    if not isinstance(reference, dict):
        raise ValueError("V34 build needs its pinned classification evidence")
    uri, digest = reference.get("immutable_uri"), reference.get("sha256")
    if not isinstance(uri, str) or not isinstance(digest, str):
        raise ValueError("V34 build needs its pinned classification evidence")
    location = _local_path(workspace, uri, base=evidence.standalone_manifest.parent)
    collector.document(location, "pipeline_proof", digest)
    # This copies the runtime closure, including the accepted receipt bytes.
    # Historical acceptance archives are outside this engineering occurrence.
    dependencies = collect_target_dependencies(
        workspace=workspace,
        configs=(paths["candidate_config"],),
        include_acceptance_proofs=False,
    )
    validate_rehearsal_dependencies(
        paths,
        dependencies | collector.dependencies,
        workspace=workspace,
        binding=binding.document(),
    )
    old = isolate_synthetic_old_dependencies(
        workspace=workspace,
        config=paths["config"],
        config_sha256=binding.original_config_sha256,
        rehearsal_root=root,
        create=True,
        include_acceptance_proofs=False,
    )
    original_config = paths["config"].relative_to(workspace.resolve()).as_posix()
    old[original_config] = binding.original_config_sha256
    return dict(sorted((old | dependencies | collector.dependencies).items()))
