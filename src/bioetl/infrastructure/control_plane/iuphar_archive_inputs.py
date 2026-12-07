"""Retain and revalidate the portable IUPHAR inputs pinned by one run."""

from __future__ import annotations

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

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


def _retained_configs(control: Path, manifest: RunManifest) -> Path:
    pin = iuphar_profile_pin(manifest)
    if pin is None:
        raise ValueError("iuphar_archive_profile_pin_missing")
    return assert_path_within_trusted_base(
        control / ControlPlaneArtifactSurface.REFERENCE_INPUT / pin[1] / "configs",
        trusted_base=control.parent.parent,
        field_name="retained IUPHAR input",
    )


def _verified_files(
    manifest: RunManifest, source: RunSourceRef, configs_root: Path
) -> list[tuple[RunInputSnapshotRef, Path]]:
    pin = iuphar_profile_pin(manifest)
    if (
        pin is None
        or verify_iuphar_source(source, pin, configs_root=configs_root) is not True
    ):
        raise ValueError("iuphar_archive_reference_unverified")
    files = []
    for ref in source.input_snapshots:
        relative = safe_iuphar_release_relative(ref.immutable_uri or "")
        if relative is None or not relative.is_relative_to(pin[0].parent):
            raise ValueError("iuphar_archive_reference_not_portable")
        path = assert_path_within_trusted_base(
            configs_root.joinpath(*relative.parts[1:]),
            trusted_base=configs_root,
            field_name="IUPHAR reference",
        )
        files.append((ref, path))
    return files


def retain_iuphar_inputs(
    control: Path, manifest: RunManifest, *, configs_root: Path
) -> None:
    """Publish a complete verified release once, preserving any prior copy."""
    for source in manifest.source_refs:
        if not is_iuphar_reference(source):
            continue
        retained = _retained_configs(control, manifest)
        target = retained.parent
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=target.parent) as temporary:
                stage = Path(temporary) / "release"
                for _, path in _verified_files(manifest, source, configs_root):
                    copy = stage / "configs" / path.relative_to(configs_root)
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, copy)
                _verified_files(manifest, source, stage / "configs")
                try:
                    stage.rename(target)
                except OSError:
                    if not target.is_dir():
                        raise
        _verified_files(manifest, source, _retained_configs(control, manifest))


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
                manifest, source, _retained_configs(control, manifest)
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
