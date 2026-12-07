"""Retain and revalidate the portable IUPHAR inputs pinned by one run."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import quote

from bioetl.domain.control_plane import (
    ControlPlaneArtifactLifecycleDecision,
    ControlPlaneArtifactRef,
    ControlPlaneArtifactReplayImpact,
    ControlPlaneArtifactResolutionIssue,
    ControlPlaneArtifactResolutionIssueCode,
    ControlPlaneArtifactSurface,
    RunInputSnapshotRef,
    RunManifest,
    RunSourceRef,
)
from bioetl.domain.normalization.json import stable_json_hash
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.control_plane.evidence_location_path_safety import (
    assert_path_within_trusted_base,
    safe_iuphar_release_relative,
)
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    iuphar_profile_pin,
    verify_iuphar_source,
)


def is_iuphar_reference(source: RunSourceRef) -> bool:
    """Identify the classification reference source emitted by manifest assembly."""
    return (source.provider, source.entity) == ("iuphar", "target_classification")


def _retained_configs(control: Path, source: RunSourceRef) -> Path:
    pins = {
        ref.snapshot_id: [ref.content_hash, ref.immutable_uri]
        for ref in source.input_snapshots
    }
    digest = stable_json_hash(pins)
    return assert_path_within_trusted_base(
        control / ControlPlaneArtifactSurface.REFERENCE_INPUT / digest / "configs",
        trusted_base=control.parent.parent,
        field_name="retained IUPHAR input",
    )


def _upgraded_configs(control: Path, legacy: Path) -> Path:
    path = legacy.parent.with_name(f"{legacy.parent.name}-v2") / "configs"
    return assert_path_within_trusted_base(
        path, trusted_base=control.parent.parent, field_name="upgraded IUPHAR input"
    )


def _select_captured_configs(control: Path, source: RunSourceRef) -> Path:
    legacy = _retained_configs(control, source)
    upgraded = _upgraded_configs(control, legacy)
    return upgraded if upgraded.parent.exists() else legacy


def _rebase_captured_refs(
    source: RunSourceRef, profile: PurePosixPath, digest: str
) -> RunSourceRef:
    """Rebase native file URIs only within their previously verified release."""
    profile_uri = next(
        (
            ref.immutable_uri
            for ref in source.input_snapshots
            if ref.snapshot_id == f"profile:{digest}"
        ),
        None,
    )
    suffix = "/" + quote(PurePosixPath(*profile.parts[1:]).as_posix())
    if (
        not profile_uri
        or not profile_uri.startswith("file:///")
        or not profile_uri.endswith(suffix)
    ):
        return source
    root = profile_uri.removesuffix(suffix) + "/"
    release = PurePosixPath(*profile.parent.parts[1:])

    def rebase(ref: RunInputSnapshotRef) -> RunInputSnapshotRef:
        uri = ref.immutable_uri or ""
        if not uri.startswith(root):
            return ref
        try:
            relative = safe_iuphar_release_relative(
                uri.removeprefix(root), encoded=True
            )
        except UnicodeError:
            return ref
        if relative is None or not relative.is_relative_to(release):
            return ref
        return replace(ref, immutable_uri=(profile.parts[0] / relative).as_posix())

    return replace(source, input_snapshots=tuple(map(rebase, source.input_snapshots)))


_DEPENDENCY_ID = re.compile(r"iuphar-dependency:([a-f0-9]{64}):([a-f0-9]{64}):(.+)")

# Descend only into manifests with an admitted dependency vocabulary.
_MANIFEST_REFS = {
    "bioetl_iuphar_profile": (
        ("snapshot", True),
        ("reference_bundle", True),
        ("extended_reference", False),
    ),
    "bioetl_iuphar_snapshot": (
        ("targets", False),
        ("reviewed_inputs", False),
        ("projection_audit", False),
        ("acquisition", True),
        ("coverage", True),
    ),
    "bioetl_iuphar_coverage": (("review", True),),
    "bioetl_iuphar_exact_scope_reference": (("reviewed_inputs", False),),
}

_MANIFEST_TABLES = {
    "bioetl_iuphar_snapshot": ("supplemental_csvs",),
    "bioetl_iuphar_acquisition": ("raw_artifacts",),
    "bioetl_iuphar_exact_scope_reference": ("sources",),
}


def _dependency_specs(document: Mapping[str, object]) -> Iterator[tuple[object, bool]]:
    artifact = document.get("artifact")
    if not isinstance(artifact, str):
        return
    for key, descend in _MANIFEST_REFS.get(artifact, ()):
        if key in document:
            yield document[key], descend
    for key in _MANIFEST_TABLES.get(artifact, ()):
        if key in document:
            table = document[key]
            if not isinstance(table, dict):
                raise ValueError("iuphar_archive_reference_unverified")
            yield from ((spec, False) for spec in table.values())
    if artifact == "bioetl_iuphar_scope_review":
        refs = document.get("evidence_references", [])
        if not isinstance(refs, list):
            raise ValueError("iuphar_archive_reference_unverified")
        yield from ((spec, False) for spec in refs)


def _read_dependency(spec: object, *, parent: Path, release: Path) -> tuple[Path, str]:
    if not isinstance(spec, dict):
        raise ValueError("iuphar_archive_reference_unverified")
    name, digest = spec.get("path"), spec.get("sha256")
    relative = safe_iuphar_release_relative(name) if isinstance(name, str) else None
    if (
        relative is None
        or not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
    ):
        raise ValueError("iuphar_archive_reference_unverified")
    path = assert_path_within_trusted_base(
        parent.parent / relative,
        trusted_base=release,
        field_name="retained IUPHAR dependency",
    )
    return path, digest


def _dependency_edges(parent: Path, release: Path) -> Iterator[tuple[Path, str, bool]]:
    document = json.loads(parent.read_bytes())
    if not isinstance(document, dict):
        raise ValueError("iuphar_archive_reference_unverified")
    for spec, descend in _dependency_specs(document):
        path, digest = _read_dependency(spec, parent=parent, release=release)
        yield path, digest, descend


def _remember_verified_file(path: Path, digest: str, seen: dict[Path, str]) -> bool:
    """Verify each physical dependency once and reject conflicting digest claims."""
    previous = seen.get(path)
    if previous is not None:
        if previous != digest:
            raise ValueError("iuphar_archive_reference_unverified")
        return False
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("iuphar_archive_reference_unverified")
    seen[path] = digest
    return True


def _verified_dependencies(
    root: Path, profile: Path, profile_digest: str, existing: set[Path]
) -> Iterator[tuple[RunInputSnapshotRef, Path]]:
    release = profile.parent.resolve()
    root = root.resolve()
    pending = [profile]
    visited: set[Path] = set()
    seen: dict[Path, str] = {}
    while pending:
        parent = pending.pop()
        if parent in visited:
            continue
        visited.add(parent)
        for path, digest, descend in _dependency_edges(parent, release):
            if descend:
                pending.append(path)
            if not _remember_verified_file(path, digest, seen) or path in existing:
                continue
            rel = path.relative_to(root).as_posix()
            yield (
                RunInputSnapshotRef(
                    snapshot_id=f"iuphar-dependency:{profile_digest}:{digest}:{rel}",
                    content_hash=digest,
                    immutable_uri="configs/" + rel,
                ),
                path,
            )


def archived_dependency_hash(
    manifest: RunManifest, artifact_id: str, path: Path
) -> str | None:
    """Validate a derived archive artifact against its pin and physical suffix."""
    matched = _DEPENDENCY_ID.fullmatch(artifact_id)
    pin = iuphar_profile_pin(manifest)
    if matched is None or pin is None:
        return None
    profile, profile_digest = pin
    owner, digest, rel = matched.groups()
    dependency = safe_iuphar_release_relative(rel)
    if (
        owner != profile_digest
        or dependency is None
        or not (PurePosixPath("configs") / dependency).is_relative_to(profile.parent)
        or not path.as_posix().endswith("/configs/" + dependency.as_posix())
    ):
        return None
    return digest


def _verified_files(
    manifest: RunManifest,
    source: RunSourceRef,
    configs_root: Path,
    *,
    captured: bool = False,
) -> list[tuple[RunInputSnapshotRef, Path]]:
    pin = iuphar_profile_pin(manifest)
    if captured and pin is not None:
        source = _rebase_captured_refs(source, *pin)
    paths: dict[str, Path] = {}
    if (
        pin is None
        or verify_iuphar_source(
            source, pin, configs_root=configs_root, verified_paths=paths
        )
        is not True
    ):
        raise ValueError("iuphar_archive_reference_unverified")
    pinned = [(ref, paths[ref.snapshot_id]) for ref in source.input_snapshots]
    profile = paths[f"profile:{pin[1]}"]
    return [
        *pinned,
        *_verified_dependencies(
            configs_root, profile, pin[1], {path.resolve() for _, path in pinned}
        ),
    ]


def _capture_release(
    manifest: RunManifest, source: RunSourceRef, source_root: Path, target: Path
) -> None:
    files = _verified_files(manifest, source, source_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temporary:
        stage = Path(temporary) / "release"
        for _, path in files:
            copy = stage / "configs" / path.relative_to(source_root)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
        _verified_files(manifest, source, stage / "configs", captured=True)
        try:
            stage.rename(target)
        except OSError:
            if not target.is_dir():
                raise


def retain_iuphar_inputs(
    control: Path, manifest: RunManifest, *, configs_root: Path | None = None
) -> None:
    """Publish a complete verified release once, preserving any prior copy."""
    for source in manifest.source_refs:
        if not is_iuphar_reference(source):
            continue
        _retain_iuphar_source(control, manifest, source, configs_root)


def _retain_iuphar_source(
    control: Path,
    manifest: RunManifest,
    source: RunSourceRef,
    configs_root: Path | None,
) -> None:
    retained = _select_captured_configs(control, source)
    if retained.parent.exists():
        try:
            _verified_files(manifest, source, retained, captured=True)
        except FileNotFoundError:
            if retained != _retained_configs(control, source):
                raise
            # Older captures retained only manifest pins. Keep their bytes and
            # build an independent, fully verified capture from the source.
            retained = _upgraded_configs(control, retained)
        else:
            return
    source_root = resolve_configs_root() if configs_root is None else configs_root
    _capture_release(manifest, source, source_root, retained.parent)
    _verified_files(manifest, source, retained, captured=True)


def retained_iuphar_refs(
    control: Path,
    manifest: RunManifest,
    issues: list[ControlPlaneArtifactResolutionIssue],
) -> list[ControlPlaneArtifactRef]:
    """Resolve retained snapshots by manifest identity, including the GtoPdb release ID."""
    refs: list[ControlPlaneArtifactRef] = []
    for source in manifest.source_refs:
        if not is_iuphar_reference(source):
            continue
        try:
            files = _verified_files(
                manifest,
                source,
                _select_captured_configs(control, source),
                captured=True,
            )
        except (OSError, ValueError) as exc:
            issues.append(
                ControlPlaneArtifactResolutionIssue(
                    ControlPlaneArtifactResolutionIssueCode.REFERENCE_SNAPSHOT_UNVERIFIED,
                    ControlPlaneArtifactSurface.REFERENCE_INPUT,
                    str(exc),
                )
            )
            continue
        for snapshot, path in files:
            refs.append(
                ControlPlaneArtifactRef(
                    surface=ControlPlaneArtifactSurface.REFERENCE_INPUT,
                    path=str(path),
                    artifact_id=snapshot.snapshot_id,
                    decision=ControlPlaneArtifactLifecycleDecision.RETAIN,
                    reason="pinned_reference_input",
                    protected_by=(f"snapshot:{snapshot.snapshot_id}",),
                    replay_impact=ControlPlaneArtifactReplayImpact.RECOVERY_EVIDENCE_PROTECTED,
                )
            )
    return refs
