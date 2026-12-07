"""Archive a mixed Bronze and pinned IUPHAR source from the saved run."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bioetl.domain.control_plane import (
    ControlPlaneArtifactLifecyclePolicy,
    RunInputSnapshotRef,
    RunManifest,
    RunSourceRef,
)
from bioetl.application.observability.control_plane_evidence.retention_checks import (
    retention_evidence_checks,
)
from bioetl.infrastructure.control_plane.iuphar_archive_inputs import (
    retain_iuphar_inputs,
)
from bioetl.infrastructure.checkpoint._local_checkpoint_io import manifest_index_path
from bioetl.infrastructure.control_plane._file_lineage_index import stable_key_filename
from bioetl.infrastructure.control_plane.file_archive_store import FileArchiveStore
from bioetl.infrastructure.control_plane.file_artifact_lifecycle_store import (
    FileControlPlaneArtifactLifecycleStore,
)

pytestmark = pytest.mark.integration


def _write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    return hashlib.sha256(contents).hexdigest()


@pytest.fixture
def mixed_run(tmp_path):
    control = tmp_path / "data/output/control"
    pipeline = "chembl_target"
    raw_hash = _write(control.parent / "bronze/chembl/target/batch.zst", b"bronze")
    bronze = RunInputSnapshotRef(
        snapshot_id=f"sha256:{raw_hash}",
        content_hash=raw_hash,
        immutable_uri="bronze://batch.zst",
    )
    release = Path("configs/reference/iuphar/2026.3.1")
    specs = {
        "snapshot": (
            "snapshot.json",
            {"artifact": "bioetl_iuphar_snapshot", "snapshot_id": "gtopdb:release"},
        ),
        "acceptance": ("acceptance.json", {"accepted": True}),
        "gold_family_approvals": ("families.json", {"rules": []}),
    }
    profile = {"artifact": "bioetl_iuphar_profile"}
    refs = []
    for role, (filename, payload) in specs.items():
        uri = release / filename
        digest = _write(tmp_path / "source" / uri, json.dumps(payload).encode())
        profile[role] = {"path": filename, "sha256": digest}
        identity = {
            "snapshot": "gtopdb:release",
            "acceptance": f"acceptance:{digest}",
            "gold_family_approvals": f"reference:gold_family_approvals:{digest}",
        }[role]
        refs.append(
            RunInputSnapshotRef(
                snapshot_id=identity, content_hash=digest, immutable_uri=uri.as_posix()
            )
        )
    uri = release / "profile.json"
    digest = _write(tmp_path / "source" / uri, json.dumps(profile).encode())
    refs.append(
        RunInputSnapshotRef(
            snapshot_id=f"profile:{digest}",
            content_hash=digest,
            immutable_uri=uri.as_posix(),
        )
    )
    manifest = RunManifest(
        manifest_id="mixed-run",
        execution_fingerprint="fingerprint",
        pipeline_name=pipeline,
        provider="chembl",
        entity="target",
        runtime_config={"required_persistence_profile": "replay_ready"},
        resolved_config={
            "target_classification": {
                "snapshot_manifest": uri.as_posix(),
                "snapshot_manifest_sha256": digest,
            }
        },
        source_refs=(
            RunSourceRef("chembl", "target", pipeline, input_snapshots=(bronze,)),
            RunSourceRef(
                "iuphar", "target_classification", pipeline, input_snapshots=tuple(refs)
            ),
        ),
    )
    _write(
        control / "run_manifest/mixed-run.json", json.dumps(manifest.to_dict()).encode()
    )
    _write(
        control
        / "lineage/_by_manifest_id"
        / (stable_key_filename("mixed-run") + ".jsonl"),
        b"",
    )
    checkpoint = control.parent / "checkpoints"
    _write(
        manifest_index_path(checkpoint, manifest.manifest_id),
        b'{"history_path":"_history/target.json"}',
    )
    _write(checkpoint / "_history/target.json", b"{}")
    return control, manifest, tmp_path / "source/configs"


def test_mixed_run_archive_preserves_all_pinned_inputs(mixed_run, tmp_path):
    control, manifest, configs = mixed_run

    retain_iuphar_inputs(control, manifest, configs_root=configs)
    store = FileControlPlaneArtifactLifecycleStore(control)
    policy = ControlPlaneArtifactLifecyclePolicy(
        retention_days=90, now=datetime.now(UTC)
    )
    plan = store.plan_for_manifest(policy, manifest=manifest)
    assert not plan.resolution_issues
    expected = {
        ref.snapshot_id
        for source in manifest.source_refs
        for ref in source.input_snapshots
    }
    observed = {item.artifact_id for item in plan.artifacts}
    assert expected <= observed
    check = next(
        c
        for c in retention_evidence_checks(manifest, plan.artifacts, cutoff=plan.cutoff)
        if c.check == "snapshot_evidence"
    )
    assert check.status == "OK"
    archive = FileArchiveStore(control.parent.parent, tmp_path / "archive")
    pack = archive.create(manifest=manifest, plan=plan)
    assert archive.verify(manifest=manifest, plan=plan) == (
        True,
        "archive_restore_verified",
    )
    restored = next((pack / "restored").rglob("families.json"))
    restored.write_bytes(b"X" + restored.read_bytes()[1:])
    assert archive.verify(manifest=manifest, plan=plan)[0] is False


@pytest.mark.parametrize("damage", ["missing", "changed", "wrong_uri"])
def test_invalid_reference_prevents_archive(mixed_run, tmp_path, damage):
    from dataclasses import replace

    control, manifest, configs = mixed_run
    families = next(configs.rglob("families.json"))
    if damage == "wrong_uri":
        bronze, source = manifest.source_refs
        refs = tuple(
            replace(ref, immutable_uri="../families.json")
            if "families" in ref.immutable_uri
            else ref
            for ref in source.input_snapshots
        )
        manifest = replace(
            manifest, source_refs=(bronze, replace(source, input_snapshots=refs))
        )
    elif damage == "changed":
        families.write_bytes(b"{}")
    else:
        families.unlink()

    with pytest.raises(ValueError, match="iuphar_archive_reference_unverified"):
        retain_iuphar_inputs(control, manifest, configs_root=configs)
    plan = FileControlPlaneArtifactLifecycleStore(control).plan_for_manifest(
        ControlPlaneArtifactLifecyclePolicy(90, datetime.now(UTC)), manifest=manifest
    )
    assert any(
        issue.code.value == "reference_snapshot_unverified"
        for issue in plan.resolution_issues
    )
    archive = FileArchiveStore(control.parent.parent, tmp_path / "archive")
    with pytest.raises(ValueError, match="archive_source_evidence_incomplete"):
        archive.create(manifest=manifest, plan=plan)


def test_existing_capture_is_idempotent_and_corruption_is_rejected(mixed_run, tmp_path):
    control, manifest, configs = mixed_run
    retain_iuphar_inputs(control, manifest, configs_root=configs)
    retain_iuphar_inputs(control, manifest, configs_root=configs)
    store = FileControlPlaneArtifactLifecycleStore(control)
    policy = ControlPlaneArtifactLifecyclePolicy(90, datetime.now(UTC))
    plan = store.plan_for_manifest(policy, manifest=manifest)
    pinned = next(control.rglob("families.json"))
    pinned.write_bytes(b"bad data")
    with pytest.raises(ValueError, match="iuphar_archive_reference_unverified"):
        retain_iuphar_inputs(control, manifest, configs_root=configs)
    assert store.plan_for_manifest(policy, manifest=manifest).resolution_issues
    with pytest.raises(ValueError, match="archive_reference_hash_mismatch"):
        FileArchiveStore(control.parent.parent, tmp_path / "archive").create(
            manifest=manifest, plan=plan
        )
