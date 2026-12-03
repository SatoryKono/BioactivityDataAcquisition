"""Load a non-admitted profile only for an isolated mechanical rehearsal."""

from __future__ import annotations

from pathlib import Path

import yaml

from bioetl.domain.config.target_classification import resolve_physical_table_contract
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    validate_deployment_binding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    collect_target_profile_runtime_files,
)


def load_synthetic_rehearsal_profile(
    paths: dict[str, Path], workspace: Path, binding: TargetDeploymentBinding
) -> LoadedIupharProfile:
    """Verify profile and all of its dependencies stay in the copied occurrence.

    This verifies content and isolation, not biological or runtime admission.
    Production loaders and live-promotion gates still require their own acceptance.
    """
    if not is_synthetic_rehearsal(binding):
        raise ValueError("unadmitted profiles are restricted to synthetic rehearsal")
    validate_deployment_binding(paths, binding)
    workspace = workspace.resolve(strict=True)
    if str(workspace) != binding.approved_workspace:
        raise ValueError("synthetic rehearsal workspace differs from its binding")
    document = yaml.safe_load(paths["candidate_config"].read_bytes())
    classification = document["pipeline"]["target_classification"]
    contract = resolve_physical_table_contract(
        classification.get("mode"), classification.get("table_contract")
    )
    if classification.get("mode") != "enrich" or contract != "3.3.0":
        raise ValueError("synthetic rehearsal requires a V33 enrich profile")
    manifest, digest = (
        classification.get("snapshot_manifest"),
        classification.get("snapshot_manifest_sha256"),
    )
    if not isinstance(manifest, str) or not isinstance(digest, str):
        raise ValueError("synthetic profile requires a path and digest")
    if digest != binding.profile_sha256:
        raise ValueError("synthetic profile differs from the rehearsal binding")
    profile_path = _local_path(workspace, manifest, base=workspace)
    validate_rehearsal_dependencies(
        paths,
        {profile_path.relative_to(workspace).as_posix(): digest},
        workspace=workspace,
        binding=binding.document(),
    )
    files = collect_target_profile_runtime_files(profile_path, digest)
    dependencies = {
        (profile_path.parent / name).relative_to(workspace).as_posix(): value
        for name, value in files.items()
    }
    dependencies[profile_path.relative_to(workspace).as_posix()] = digest
    validate_rehearsal_dependencies(
        paths, dependencies, workspace=workspace, binding=binding.document()
    )
    profile = load_profile(profile_path, digest, require_acceptance=False)
    if profile.extended_reference is None:
        raise ValueError("synthetic V33 rehearsal needs a pinned extended reference")
    return profile
