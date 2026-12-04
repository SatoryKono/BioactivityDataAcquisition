"""Load a non-admitted profile only for an isolated mechanical rehearsal."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import yaml

from bioetl.domain.config.target_classification import resolve_physical_table_contract
from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import LoadedIupharProfile
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    sealed_profile_fields,
    validate_deployment_binding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    collect_target_profile_runtime_files,
)
from bioetl.infrastructure.storage.target_migration_ex013_seal import (
    load_ex013_seal_binding,
    pinned_ex013_seal,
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


def _original_recovery_config(
    checked: dict[str, Path], workspace: Path
) -> tuple[Path, str]:
    """Select an original configuration whose surviving copies have one digest."""
    from iuphar_target_class.stage0.io import sha256_file

    originals = []
    for name in ("copy-config", "original-config"):
        path = _local_path(workspace, str(checked["backup"] / name), base=workspace)
        if path.exists():
            if not path.is_file():
                raise ValueError("recovery original config is not a file")
            originals.append(path)
    digests = {sha256_file(path) for path in originals}
    if len(digests) != 1:
        raise ValueError("recovery cannot independently identify original config")
    return originals[0], digests.pop()


def recovery_config_pair(
    checked: dict[str, Path],
    workspace: Path,
    *,
    expected_candidate_sha256: str | None = None,
) -> tuple[Path, Path]:
    """Find original and candidate bytes regardless of the interrupted rename."""
    from iuphar_target_class.stage0.io import sha256_file

    original, original_digest = _original_recovery_config(checked, workspace)
    candidates = []
    for path in (
        checked["candidate_config"],
        checked["config"],
        checked["backup"] / "failed-config",
    ):
        safe = _local_path(workspace, str(path), base=workspace)
        if safe.is_file() and sha256_file(safe) != original_digest:
            candidates.append(safe)
    if not candidates and expected_candidate_sha256 is not None:
        relative = checked["candidate_config"].relative_to(workspace)
        copy = _local_path(
            workspace,
            str(checked["backup"] / "dependencies" / relative),
            base=workspace,
        )
        if copy.is_file() and sha256_file(copy) == expected_candidate_sha256:
            candidates.append(copy)
    candidate_digests = {sha256_file(path) for path in candidates}
    if len(candidate_digests) != 1 or (
        expected_candidate_sha256 is not None
        and expected_candidate_sha256 not in candidate_digests
    ):
        raise ValueError("recovery cannot independently identify candidate config")
    return original, candidates[0]


def qualify_synthetic_profile_digest(
    *,
    profile_path: Path,
    profile_digest: str,
    workspace: Path,
    rehearsal_root: Path,
    checked: dict[str, Path],
    load_profile_bytes: Callable[[], LoadedIupharProfile | None],
) -> str:
    """Validate the pinned runtime closure and return the loaded profile digest."""
    files = collect_target_profile_runtime_files(profile_path, profile_digest)
    dependencies = {
        (profile_path.parent / name).relative_to(workspace).as_posix(): digest
        for name, digest in files.items()
    }
    validate_rehearsal_dependencies(
        checked,
        dependencies,
        workspace=workspace,
        binding={
            "role": "rehearsal",
            "qualification": "synthetic",
            "approved_workspace": str(workspace),
            "rehearsal_root": str(rehearsal_root),
        },
    )
    profile = load_profile_bytes()
    if profile is None or profile.extended_reference is None:
        raise ValueError("synthetic V33 rehearsal needs a pinned extended profile")
    return profile.profile_sha256


def assert_old_profile_copy_isolation(
    checked: dict[str, Path], rehearsal_root: Path
) -> Path:
    old_copies = rehearsal_root.resolve() / ".synthetic-old-profile-closure"
    if any(
        path == old_copies
        or path.is_relative_to(old_copies)
        or old_copies.is_relative_to(path)
        for path in checked.values()
    ):
        raise ValueError("synthetic old profile copies overlap rehearsal resources")
    return old_copies


def build_synthetic_binding(
    *,
    checked: dict[str, Path],
    original_config: Path,
    candidate_config: Path,
    workspace: Path,
    rehearsal_root: Path,
    silver: Path,
    gold: Path,
    profile_digest: str,
    settings_digest: str,
    recovery_binding: TargetDeploymentBinding | None = None,
) -> TargetDeploymentBinding:
    from iuphar_target_class.stage0.io import sha256_file

    if recovery_binding is None:
        seal_fields = load_ex013_seal_binding(workspace).binding_fields()
    else:
        if not is_synthetic_rehearsal(recovery_binding):
            raise ValueError(
                "rollback requires independently pinned synthetic rehearsal"
            )
        seal_fields = sealed_profile_fields(recovery_binding)
        if seal_fields != pinned_ex013_seal().binding_fields():
            raise ValueError("rollback binding differs from the EX-013 seal pins")
    return TargetDeploymentBinding(
        str(checked["config"]),
        sha256_file(original_config),
        sha256_file(candidate_config),
        str(silver.resolve()),
        str(gold.resolve()),
        profile_digest,
        settings_digest,
        role="rehearsal",
        rehearsal_root=str(rehearsal_root.resolve()),
        approved_workspace=str(workspace),
        qualification="synthetic",
        **seal_fields,
    )
