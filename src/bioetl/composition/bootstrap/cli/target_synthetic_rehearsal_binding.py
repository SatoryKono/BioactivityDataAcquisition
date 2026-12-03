"""Bind an unadmitted V33 profile only to an isolated synthetic rehearsal."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

from bioetl.composition.bootstrap.assembly.storage import load_target_runtime_profile
from bioetl.composition.bootstrap.cli.metrics import (
    EntityDocument,
    _entity_document,
    _rehearsal_locations,
    _without_classification,
)
from bioetl.composition.bootstrap.cli.target_rehearsal_protection import (
    _protect_active_resources,
)
from bioetl.composition.factories.dq.composite_validation import (
    resolve_target_table_paths,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_uncached,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)
from bioetl.infrastructure.schemas.target_classification_config import (
    TargetClassificationYamlConfig,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    _local_path,
    collect_target_profile_runtime_files,
    isolate_synthetic_old_dependencies,
)
from bioetl.infrastructure.storage.target_migration_rehearsal_access import (
    read_synthetic_v33_rehearsal,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
        LoadedIupharProfile,
    )
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
    )


def bind_target_synthetic_v33_rehearsal(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Resolve a V33 P0 for mechanical tests without admitting it for deployment."""
    return _bind_synthetic_v33(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        recovery=False,
    )


def bind_target_synthetic_v33_recovery(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Reconstruct the original binding without using journal claims as authority."""
    return _bind_synthetic_v33(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        recovery=True,
    )


def _recovery_configs(checked: dict[str, Path], workspace: Path) -> tuple[Path, Path]:
    """Find original and candidate bytes regardless of the interrupted rename."""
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
    original = originals[0]
    original_digest = digests.pop()
    candidates = []
    for path in (
        checked["candidate_config"],
        checked["config"],
        checked["backup"] / "failed-config",
    ):
        safe = _local_path(workspace, str(path), base=workspace)
        if safe.is_file() and sha256_file(safe) != original_digest:
            candidates.append(safe)
    if not candidates or len({sha256_file(path) for path in candidates}) != 1:
        raise ValueError("recovery cannot independently identify candidate config")
    return original, candidates[0]


def _qualified_profile_digest(
    future: PipelineYamlConfig,
    checked: dict[str, Path],
    workspace: Path,
    rehearsal_root: Path,
    profile_path: Path,
    profile_digest: str,
) -> str:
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
    profile = load_target_runtime_profile(
        future, require_new_admission=False, dependency_root=workspace
    )
    if profile is None or profile.extended_reference is None:
        raise ValueError("synthetic V33 rehearsal needs a pinned extended profile")
    return profile.profile_sha256


def _bind_synthetic_v33(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None,
    recovery: bool,
) -> TargetDeploymentBinding:
    workspace = paths.workspace.resolve(strict=True)
    initial = paths.checked(allow_composite=True)
    original_config, candidate_config = (
        _recovery_configs(initial, workspace)
        if recovery
        else (initial["config"], initial["candidate_config"])
    )
    checked, copied, active = _rehearsal_locations(
        paths,
        rehearsal_root,
        configs_root,
        settings,
        active_configs_root,
        allow_composite=True,
        original_config=original_config,
    )
    _protect_active_resources(checked, active)
    old_copies = rehearsal_root.resolve() / ".synthetic-old-profile-closure"
    if any(
        path == old_copies
        or path.is_relative_to(old_copies)
        or old_copies.is_relative_to(path)
        for path in checked.values()
    ):
        raise ValueError("synthetic old profile copies overlap rehearsal resources")
    _protect_active_resources({"old_profile_copies": old_copies}, active)
    original = _entity_document(original_config)
    candidate = _entity_document(candidate_config)
    if _without_classification(original) != _without_classification(candidate):
        raise ValueError("deployment YAML may change only target_classification")
    pipeline = cast(EntityDocument, candidate["pipeline"])
    classification = TargetClassificationYamlConfig.model_validate(
        pipeline.get("target_classification")
    )
    if (
        classification.mode != "enrich"
        or classification.to_domain().contract_version != "3.3.0"
    ):
        raise ValueError("synthetic V33 rehearsal requires enrich contract 3.3.0")
    # During recovery the copied entity config may be moved or missing. The
    # verified original equals the active entity bytes; never trust the journal
    # to select the active config or manufacture a destination identity.
    baseline = load_pipeline_config_uncached(
        "chembl_target", configs_root=active if recovery else copied
    )
    future = baseline.model_copy(update={"target_classification": classification})
    future = resolve_target_classification_profile(future).resolved_yaml_config
    domain = future.target_classification.to_domain()
    profile_path = _local_path(
        workspace, domain.snapshot_manifest or "", base=workspace
    )
    if not profile_path.is_relative_to(rehearsal_root.resolve(strict=True)):
        raise ValueError("synthetic rehearsal profile escapes the rehearsal root")
    profile_digest = domain.snapshot_manifest_sha256 or ""
    if not recovery:
        profile_digest = _qualified_profile_digest(
            future,
            checked,
            workspace,
            rehearsal_root,
            profile_path,
            profile_digest,
        )
    silver, gold = resolve_target_table_paths(settings, future)
    if (silver.resolve(), gold.resolve()) != (checked["silver"], checked["gold"]):
        raise ValueError("rehearsal resolves different physical target destinations")
    original_digest = sha256_file(original_config)
    if not recovery:
        isolate_synthetic_old_dependencies(
            workspace=workspace,
            config=active / "entities/chembl/target.yaml",
            config_sha256=original_digest,
            rehearsal_root=rehearsal_root,
            create=True,
        )
        if sha256_file(original_config) != original_digest:
            raise ValueError("rehearsal old configuration changed during binding")
    settings_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "data_dir": str(settings.data_dir.resolve()),
                "configs_root": str(copied),
                "silver": str(silver.resolve()),
                "gold": str(gold.resolve()),
                "role": "rehearsal",
                "qualification": "synthetic",
                "rehearsal_root": str(rehearsal_root.resolve()),
                "approved_workspace": str(workspace),
            }
        )
    )
    return TargetDeploymentBinding(
        str(checked["config"]),
        original_digest,
        sha256_file(candidate_config),
        str(silver.resolve()),
        str(gold.resolve()),
        profile_digest,
        settings_digest,
        role="rehearsal",
        rehearsal_root=str(rehearsal_root.resolve()),
        approved_workspace=str(workspace),
        qualification="synthetic",
    )


@contextmanager
def read_synthetic_v33_old_profile(
    paths: TargetMigrationPaths, *, deployment: TargetDeploymentBinding
) -> Iterator[tuple[Mapping[str, Path], LoadedIupharProfile | None]]:
    """Load the old profile from the restored closure while holding the reader lock.

    This is only for an isolated synthetic occurrence, not a live deployment or
    a claim that the rest of an old pipeline configuration has been replayed.
    """
    with read_synthetic_v33_rehearsal(paths, deployment=deployment) as visible:
        config_path = visible["config"]
        if sha256_file(config_path) != deployment.original_config_sha256:
            raise ValueError("old-profile replay requires the original configuration")
        configs_root = config_path.parents[2]
        if config_path != configs_root / "entities/chembl/target.yaml":
            raise ValueError("old-profile replay requires the bound target config")
        config = load_pipeline_config_uncached(
            "chembl_target", configs_root=configs_root
        )
        classification = config.target_classification
        pipeline = cast(EntityDocument, _entity_document(config_path)["pipeline"])
        declared = TargetClassificationYamlConfig.model_validate(
            pipeline.get("target_classification", {})
        )
        if classification != declared:
            raise ValueError("old-profile replay classification is not bound by YAML")
        if classification.mode == "off":
            yield visible, None
            return
        workspace = paths.workspace.resolve(strict=True)
        source = _local_path(
            workspace, classification.snapshot_manifest or "", base=workspace
        )
        copied = _local_path(
            workspace,
            str(
                Path(deployment.rehearsal_root)
                / ".synthetic-old-profile-closure"
                / source.relative_to(workspace)
            ),
            base=workspace,
        )
        # Keep the saved YAML byte-identical: remap only the in-memory loader
        # input, after the journal has checked the copied dependency closure.
        restored = config.model_copy(
            update={
                "target_classification": classification.model_copy(
                    update={"snapshot_manifest": str(copied)}
                )
            }
        )
        yield visible, load_target_runtime_profile(restored, dependency_root=workspace)


__all__ = [
    "bind_target_synthetic_v33_recovery",
    "bind_target_synthetic_v33_rehearsal",
    "read_synthetic_v33_old_profile",
]
