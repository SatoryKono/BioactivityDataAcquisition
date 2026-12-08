"""Hash and preserve the typed local dependency closure of target deployment."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

import yaml

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.control_plane.evidence_location_publish import (
    publish_bytes_if_absent,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _DependencyCollector as _DependencyCollector,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _local_path as _local_path,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _reject_links as _reject_links,
)
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _safe_path,
    _sha256,
    _text,
    _workspace,
)
from bioetl.infrastructure.storage.target_candidate_dependency_handlers import (
    _digest,
    _mapping,
)


def collect_target_dependencies(
    *,
    workspace: Path,
    configs: tuple[Path, ...],
    restoration_manifest: Path | None = None,
    include_acceptance_proofs: bool = True,
) -> dict[str, str]:
    """Bind config bytes and their typed IUPHAR closure, including old profiles."""
    collector = _DependencyCollector(
        _workspace(workspace), include_acceptance_proofs=include_acceptance_proofs
    )
    if restoration_manifest is not None:
        collector.document(restoration_manifest, "fk_restoration")
    profiles: list[tuple[Path, str, bool]] = []
    for config in configs:
        config_path = _safe_path(collector.workspace, config)
        document = _mapping(yaml.safe_load(collector.add(config_path)))
        pipeline = _mapping(document.get("pipeline", document))
        classification = _mapping(pipeline.get("target_classification", {}))
        mode = classification.get("mode", "off")
        if mode == "off":
            continue
        if mode not in {"shadow", "enrich"}:
            raise ValueError("unsupported target classification deployment mode")
        path = _local_path(
            collector.workspace,
            _text(classification.get("snapshot_manifest")),
            base=collector.workspace,
        )
        digest = _digest(classification.get("snapshot_manifest_sha256"))
        collector.document(path, "profile", digest)
        profiles.append((path, digest, mode == "enrich"))
    for path, digest, required in profiles:
        load_profile(path, digest, require_acceptance=required)
    return dict(sorted(collector.dependencies.items()))


def collect_target_candidate_dependencies(
    *,
    workspace: Path,
    profile: Path,
    profile_sha256: str,
    raw_profile: Path | None = None,
    raw_profile_sha256: str | None = None,
) -> dict[str, str]:
    """Collect a pinned experimental candidate without admitting it for runtime use."""
    collector = _DependencyCollector(_workspace(workspace))
    candidate = _safe_path(collector.workspace, profile)
    raw = _safe_path(collector.workspace, raw_profile) if raw_profile else None
    collector.add_candidate_profiles(candidate, profile_sha256, raw, raw_profile_sha256)
    return dict(sorted(collector.dependencies.items()))


def collect_target_profile_runtime_files(
    path: Path, digest: str, *, on_file: Callable[[str, bytes], None] | None = None
) -> dict[str, str]:
    """Return the pinned files consumed by the classifier, relative to its profile."""
    path = path.resolve(strict=True)
    collector = _DependencyCollector(
        path.parent, include_acceptance_proofs=False, on_file=on_file
    )
    collector.document(path, "profile", digest)
    return dict(sorted(collector.dependencies.items()))


def verify_target_dependencies(workspace: Path, dependencies: dict[str, str]) -> None:
    """Refuse missing, external, redirected or changed dependency bytes."""
    root = _workspace(workspace)
    collector = _DependencyCollector(root)
    for reference, digest in dependencies.items():
        path = _local_path(root, reference, base=root)
        collector.add(path, _digest(digest))


def _assert_single_nlink(
    root: Path, names: dict[str, str], *, existing_only: bool
) -> None:
    for name in names:
        path = _local_path(root, name, base=root)
        if existing_only and not path.exists():
            continue
        if path.stat().st_nlink != 1:
            raise ValueError("synthetic old profile copy cannot be hard-linked")


def _maybe_load_isolated_profile(
    root: Path,
    destination: Path,
    *,
    mode: object,
    classification: Mapping[str, object],
) -> None:
    if mode == "off":
        return
    profile = _local_path(
        root, _text(classification.get("snapshot_manifest")), base=root
    )
    load_profile(
        destination / profile.relative_to(root),
        _digest(classification.get("snapshot_manifest_sha256")),
        require_acceptance=mode == "enrich",
    )


def isolate_synthetic_old_dependencies(
    *,
    workspace: Path,
    config: Path,
    config_sha256: str,
    rehearsal_root: Path,
    create: bool,
    include_acceptance_proofs: bool = True,
) -> dict[str, str]:
    """Mirror the independently pinned old closure, never its active paths.

    The old entity YAML is intentionally not rewritten. Its references are
    traversed against the workspace, and every resulting byte is copied under
    the occurrence using its original workspace-relative path. Rechecking that
    mapping also handles absolute file URIs in historical acceptance receipts.
    """
    root = _workspace(workspace)
    occurrence = _safe_path(root, rehearsal_root)
    local = root / "reports/local"
    if occurrence == local or not occurrence.is_relative_to(local):
        raise ValueError("synthetic old profile requires an isolated occurrence")
    destination = _safe_path(root, occurrence / ".synthetic-old-profile-closure")
    source_config = _safe_path(root, config)
    sources = collect_target_dependencies(
        workspace=root,
        configs=(source_config,),
        include_acceptance_proofs=include_acceptance_proofs,
    )
    config_key = source_config.relative_to(root).as_posix()
    if sources.pop(config_key) != _digest(config_sha256):
        raise ValueError("synthetic old configuration differs from its binding")
    if any((root / name).is_relative_to(destination) for name in sources):
        raise ValueError("synthetic old profile copy overlaps its source closure")
    copies = {
        (destination / name).relative_to(root).as_posix(): digest
        for name, digest in sources.items()
    }
    # A hard-linked "copy" could modify an active file through its other name.
    _assert_single_nlink(root, copies, existing_only=True)
    if create:
        backup_target_dependencies(
            workspace=root, dependencies=sources, destination=destination
        )
    verify_target_dependencies(root, copies)
    _assert_single_nlink(root, copies, existing_only=False)
    document = _mapping(yaml.safe_load(source_config.read_bytes()))
    pipeline = _mapping(document.get("pipeline", document))
    classification = _mapping(pipeline.get("target_classification", {}))
    _maybe_load_isolated_profile(
        root,
        destination,
        mode=classification.get("mode", "off"),
        classification=classification,
    )
    verify_target_dependencies(root, {config_key: config_sha256, **sources})
    return dict(sorted(copies.items()))


def backup_target_dependencies(
    *, workspace: Path, dependencies: dict[str, str], destination: Path
) -> dict[str, str]:
    """Copy exact verified files under their original workspace-relative paths."""
    root = _workspace(workspace)
    target = _safe_path(root, destination)
    verify_target_dependencies(root, dependencies)
    sources = [
        (_local_path(root, name, base=root), _digest(digest))
        for name, digest in dependencies.items()
    ]
    if any(path.is_relative_to(target) for path, _ in sources):
        raise ValueError("target dependency backup overlaps its original inputs")
    backups: dict[str, str] = {}
    for source, digest in sources:
        copied = _safe_path(root, target / source.relative_to(root))
        _copy_verified(source, copied, root, digest)
        backups[copied.relative_to(root).as_posix()] = digest
    verify_target_dependencies(root, backups)
    verify_target_dependencies(root, dependencies)
    return dict(sorted(backups.items()))


def _copy_verified(
    source: Path, destination: Path, workspace: Path, expected: str
) -> None:
    _safe_path(workspace, source)
    raw = source.read_bytes()
    if _sha256(raw) != expected:
        raise ValueError("target dependency changed before backup")
    if not publish_bytes_if_absent(destination, raw, trusted_base=workspace):
        _safe_path(workspace, destination)
        if _sha256(destination.read_bytes()) != expected:
            raise ValueError(
                "target dependency backup already contains different bytes"
            )


__all__ = [
    "_DependencyCollector",
    "_local_path",
    "_reject_links",
    "backup_target_dependencies",
    "collect_target_candidate_dependencies",
    "collect_target_dependencies",
    "collect_target_profile_runtime_files",
    "isolate_synthetic_old_dependencies",
    "verify_target_dependencies",
]
