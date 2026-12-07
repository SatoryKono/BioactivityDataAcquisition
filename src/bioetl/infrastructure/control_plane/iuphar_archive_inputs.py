"""Retain and revalidate the portable IUPHAR inputs pinned by one run."""

from __future__ import annotations

import shutil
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
    return [(ref, paths[ref.snapshot_id]) for ref in source.input_snapshots]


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
        retained = _retained_configs(control, source)
        if not retained.parent.exists():
            source_root = (
                resolve_configs_root() if configs_root is None else configs_root
            )
            _capture_release(manifest, source, source_root, retained.parent)
        _verified_files(
            manifest, source, _retained_configs(control, source), captured=True
        )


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
                manifest, source, _retained_configs(control, source), captured=True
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
