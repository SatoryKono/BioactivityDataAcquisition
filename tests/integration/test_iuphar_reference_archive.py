"""Archive a mixed Bronze and pinned IUPHAR source from the saved run."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from tests.helpers.clock import FIXED_TEST_TIME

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
    _retained_configs,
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


@pytest.mark.parametrize("uri_prefix", ["", "file:///D:/old%20checkout/BioETL/"])
def test_mixed_run_archive_preserves_all_pinned_inputs(mixed_run, tmp_path, uri_prefix):
    control, manifest, configs = mixed_run
    bronze, source = manifest.source_refs
    refs = tuple(
        replace(ref, immutable_uri=uri_prefix + ref.immutable_uri)
        for ref in source.input_snapshots
    )
    manifest = replace(
        manifest, source_refs=(bronze, replace(source, input_snapshots=refs))
    )
    _write(
        control / "run_manifest/mixed-run.json", json.dumps(manifest.to_dict()).encode()
    )

    retain_iuphar_inputs(control, manifest, configs_root=configs)
    store = FileControlPlaneArtifactLifecycleStore(control)
    policy = ControlPlaneArtifactLifecyclePolicy(retention_days=90, now=FIXED_TEST_TIME)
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
        ControlPlaneArtifactLifecyclePolicy(90, FIXED_TEST_TIME), manifest=manifest
    )
    assert any(
        issue.code.value == "reference_snapshot_unverified"
        for issue in plan.resolution_issues
    )
    archive = FileArchiveStore(control.parent.parent, tmp_path / "archive")
    with pytest.raises(ValueError, match="archive_source_evidence_incomplete"):
        archive.create(manifest=manifest, plan=plan)


def test_first_capture_rejects_foreign_posix_source(mixed_run):
    control, manifest, configs = mixed_run
    bronze, source = manifest.source_refs
    source = replace(
        source,
        input_snapshots=tuple(
            replace(
                ref, immutable_uri="file:///unrelated/location/" + ref.immutable_uri
            )
            for ref in source.input_snapshots
        ),
    )
    with pytest.raises(ValueError, match="iuphar_archive_reference_unverified"):
        retain_iuphar_inputs(
            control,
            replace(manifest, source_refs=(bronze, source)),
            configs_root=configs,
        )


@pytest.mark.parametrize("config_name", ["configs", "saved settings"])
def test_native_file_uris_verify_after_source_is_removed(
    mixed_run, tmp_path, config_name
):
    control, manifest, configs = mixed_run
    original = configs
    configs = configs.with_name(config_name)
    if configs != original:
        original.rename(configs)
    bronze, source = manifest.source_refs
    refs = tuple(
        replace(
            ref,
            immutable_uri=(
                configs / Path(ref.immutable_uri).relative_to("configs")
            ).as_uri(),
        )
        for ref in source.input_snapshots
    )
    version = replace(
        manifest, source_refs=(bronze, replace(source, input_snapshots=refs))
    )
    retain_iuphar_inputs(control, version, configs_root=configs)
    configs.rename(tmp_path / "moved-configs")
    retain_iuphar_inputs(control, version, configs_root=configs)
    policy = ControlPlaneArtifactLifecyclePolicy(90, FIXED_TEST_TIME)
    planner = FileControlPlaneArtifactLifecycleStore(control)
    assert not planner.plan_for_manifest(policy, manifest=version).resolution_issues
    changed = replace(
        refs[0],
        immutable_uri="file:///other-host-copy/"
        + source.input_snapshots[0].immutable_uri,
    )
    foreign = replace(
        version,
        source_refs=(bronze, replace(source, input_snapshots=(changed, *refs[1:]))),
    )
    assert planner.plan_for_manifest(policy, manifest=foreign).resolution_issues


def test_same_profile_with_different_recorded_pins(mixed_run):
    control, manifest, configs = mixed_run
    profile_path = next(configs.rglob("profile.json"))
    profile = json.loads(profile_path.read_bytes())
    del profile["gold_family_approvals"]
    digest = _write(profile_path, json.dumps(profile).encode())
    bronze, source = manifest.source_refs
    pins = manifest.resolved_config["target_classification"]
    manifest = replace(
        manifest,
        resolved_config={
            "target_classification": {**pins, "snapshot_manifest_sha256": digest}
        },
    )
    refs = tuple(
        replace(ref, snapshot_id=f"profile:{digest}", content_hash=digest)
        if ref.snapshot_id.startswith("profile:")
        else ref
        for ref in source.input_snapshots
        if not ref.snapshot_id.startswith("reference:")
    )
    modern = replace(
        manifest, source_refs=(bronze, replace(source, input_snapshots=refs))
    )
    historic = replace(
        modern,
        source_refs=(
            bronze,
            replace(
                source,
                input_snapshots=tuple(
                    ref for ref in refs if not ref.snapshot_id.startswith("acceptance:")
                ),
            ),
        ),
    )
    policy = ControlPlaneArtifactLifecyclePolicy(90, FIXED_TEST_TIME)
    for version in (historic, modern, historic):
        retain_iuphar_inputs(control, version, configs_root=configs)
        plan = FileControlPlaneArtifactLifecycleStore(control).plan_for_manifest(
            policy, manifest=version
        )
        assert not plan.resolution_issues
        assert {
            a.artifact_id
            for a in plan.artifacts
            if a.surface.value == "reference_inputs"
        } == {ref.snapshot_id for ref in version.source_refs[1].input_snapshots}


def test_concurrent_captures_publish_one_verified_release(mixed_run, monkeypatch):
    control, manifest, configs = mixed_run
    barrier = Barrier(2)
    original = Path.rename

    def synchronized_publish(path, target):
        if path.name == "release":
            barrier.wait(timeout=10)
        return original(path, target)

    monkeypatch.setattr(Path, "rename", synchronized_publish)
    with ThreadPoolExecutor(max_workers=2) as pool:
        captures = [
            pool.submit(retain_iuphar_inputs, control, manifest, configs_root=configs)
            for _ in range(2)
        ]
        for capture in captures:
            capture.result(timeout=20)

    (retained,) = (control / "reference_inputs").iterdir()
    assert len(list(retained.rglob("*.json"))) == 4
    planner = FileControlPlaneArtifactLifecycleStore(control)
    assert not planner.plan_for_manifest(
        ControlPlaneArtifactLifecyclePolicy(90, FIXED_TEST_TIME), manifest=manifest
    ).resolution_issues


def test_existing_capture_is_idempotent_and_corruption_is_rejected(mixed_run, tmp_path):
    control, manifest, configs = mixed_run
    retain_iuphar_inputs(control, manifest, configs_root=configs)
    retain_iuphar_inputs(control, manifest, configs_root=configs)
    store = FileControlPlaneArtifactLifecycleStore(control)
    policy = ControlPlaneArtifactLifecyclePolicy(90, FIXED_TEST_TIME)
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


@pytest.mark.parametrize("legacy_capture", [False, True])
def test_archive_restores_admitted_profile_without_original_release(
    mixed_run, tmp_path, legacy_capture
):
    import shutil

    from bioetl.infrastructure.adapters.iuphar import load_profile

    control, manifest, configs = mixed_run
    bronze, source = manifest.source_refs
    release = Path("reference/iuphar/2026.3.1")
    shutil.rmtree(configs / release)
    shutil.copytree(Path("configs") / release, configs / release)
    name = "profile-gold-family-v3.1.json"
    profile_path = configs / release / name
    digest = hashlib.sha256(profile_path.read_bytes()).hexdigest()
    profile = load_profile(profile_path, digest)
    references = [
        RunInputSnapshotRef(
            snapshot_id=f"profile:{digest}",
            content_hash=digest,
            immutable_uri=(Path("configs") / release / name).as_posix(),
        ),
        RunInputSnapshotRef(
            snapshot_id=profile.snapshot.snapshot.snapshot_id,
            content_hash=profile.snapshot.snapshot_manifest_sha256,
            immutable_uri=(Path("configs") / release / "snapshot.json").as_posix(),
        ),
    ]
    doc = json.loads(profile_path.read_bytes())
    for role in ("acceptance", "gold_family_approvals"):
        pin = doc[role]
        sha = pin["sha256"]
        identity = (
            f"acceptance:{sha}" if role == "acceptance" else f"reference:{role}:{sha}"
        )
        references.append(
            RunInputSnapshotRef(
                snapshot_id=identity,
                content_hash=sha,
                immutable_uri=(Path("configs") / release / pin["path"]).as_posix(),
            )
        )
    manifest = replace(
        manifest,
        resolved_config={
            "target_classification": {
                "snapshot_manifest": (Path("configs") / release / name).as_posix(),
                "snapshot_manifest_sha256": digest,
            }
        },
        source_refs=(bronze, replace(source, input_snapshots=tuple(references))),
    )
    _write(
        control / "run_manifest/mixed-run.json", json.dumps(manifest.to_dict()).encode()
    )

    legacy = _retained_configs(control, manifest.source_refs[1])
    if legacy_capture:
        for ref in references:
            rel = Path(ref.immutable_uri).relative_to("configs")
            _write(legacy / rel, (configs / rel).read_bytes())

    retain_iuphar_inputs(control, manifest, configs_root=configs)
    if legacy_capture:
        assert len(list(legacy.rglob("*.json"))) == len(references)
        assert not (legacy / release / "targets.json").exists()
        upgraded = legacy.parent.with_name(f"{legacy.parent.name}-v2") / "configs"
        assert (upgraded / release / "targets.json").is_file()
    shutil.rmtree(configs / release)
    retain_iuphar_inputs(control, manifest, configs_root=configs)
    store = FileControlPlaneArtifactLifecycleStore(control)
    policy = ControlPlaneArtifactLifecyclePolicy(retention_days=90, now=FIXED_TEST_TIME)
    plan = store.plan_for_manifest(policy, manifest=manifest)
    assert not plan.resolution_issues
    names = {Path(a.path).name for a in plan.artifacts}
    assert {"targets.json", "reviewed-inputs.json", "_IUPHAR_family.csv"} <= names
    archive = FileArchiveStore(control.parent.parent, tmp_path / "archive")
    pack = archive.create(manifest=manifest, plan=plan)
    restored = next((pack / "restored").rglob(name))
    assert load_profile(restored, digest).snapshot.snapshot.snapshot_id == (
        profile.snapshot.snapshot.snapshot_id
    )
    assert archive.verify(manifest=manifest, plan=plan)[0]
    (restored.parent / "targets.json").unlink()
    assert not archive.verify(manifest=manifest, plan=plan)[0]
