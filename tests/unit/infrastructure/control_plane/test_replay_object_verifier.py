"""Replay evidence must be checked from original bytes on every read."""

import json
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID

import pytest

from bioetl.domain.control_plane.run_manifest import RunInputSnapshotRef, RunSourceRef
from bioetl.domain.normalization.json import stable_json_hash
from bioetl.infrastructure.control_plane.file_effective_config_artifact_store import (
    FileEffectiveConfigArtifactStore,
)
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    ReplayObjectVerifier,
    iuphar_profile_pin,
)

pytestmark = pytest.mark.unit


def evidence(tmp_path):
    verifier = ReplayObjectVerifier(
        tmp_path / "config", tmp_path / "locks", tmp_path / "bronze"
    )
    run_id = UUID("11111111-1111-4111-8111-111111111111")
    config = {"identity_version": "effective-config-v1", "config_data": {"limit": 100}}
    config_hash = stable_json_hash(config)
    FileEffectiveConfigArtifactStore(verifier.config_root).save(
        artifact_id="saved-config",
        run_id=run_id,
        payload={
            "artifact_id": "saved-config",
            "semantic_artifact": {"effective_execution_config": config},
        },
    )
    batch = verifier.bronze_root / "chembl" / "activity" / "batch.jsonl"
    batch.parent.mkdir(parents=True)
    batch.write_bytes(b"original input")
    lock = tmp_path / "uv.lock"
    lock.write_bytes(b"original lock\r\n")
    lock_hash = sha256(lock.read_bytes()).hexdigest()
    verifier.archive_lock("sha256:" + lock_hash, tmp_path)
    manifest = SimpleNamespace(
        run_id=run_id,
        code_provenance=SimpleNamespace(
            effective_config_hash=config_hash,
            effective_config_artifact_id="saved-config",
            dependency_lock_hash="sha256:" + lock_hash,
        ),
        source_refs=(
            SimpleNamespace(
                provider="chembl",
                entity="activity",
                input_snapshots=(
                    SimpleNamespace(
                        immutable_uri="bronze://batch.jsonl",
                        content_hash=sha256(batch.read_bytes()).hexdigest(),
                    ),
                ),
            ),
        ),
        objects={
            "effective_config_hash": True,
            "dependency_lock_hash": True,
            "input_snapshot_fingerprint": True,
        },
    )
    return verifier, manifest, batch, lock


def test_original_objects_pass_and_current_lock_is_irrelevant(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    lock.write_bytes(b"new environment")
    assert verifier.verify(manifest) == dict.fromkeys(manifest.objects, True)


@pytest.mark.parametrize("kind", ["batch", "lock", "config"])
def test_modified_bytes_fail_even_with_saved_true_flags(tmp_path, kind):
    verifier, manifest, batch, lock = evidence(tmp_path)
    paths = {
        "batch": batch,
        "lock": verifier.lock_root
        / manifest.code_provenance.dependency_lock_hash.removeprefix("sha256:"),
        "config": verifier.config_root / "saved-config.json",
    }
    path = paths[kind]
    if kind == "config":
        path.write_text(path.read_text().replace("100", "101"))
    else:
        path.write_bytes(b"tampered")
    key = {
        "batch": "input_snapshot_fingerprint",
        "lock": "dependency_lock_hash",
        "config": "effective_config_hash",
    }[kind]
    assert verifier.verify(manifest)[key] is False


def test_missing_lock_is_unknown_and_never_recreated_by_read(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    archived = (
        verifier.lock_root
        / manifest.code_provenance.dependency_lock_hash.removeprefix("sha256:")
    )
    archived.unlink()
    assert "dependency_lock_hash" not in verifier.verify(manifest)
    assert not archived.exists()


def test_changed_current_lock_cannot_be_archived_as_original(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    archived = (
        verifier.lock_root
        / manifest.code_provenance.dependency_lock_hash.removeprefix("sha256:")
    )
    archived.unlink()
    lock.write_bytes(b"different lock")
    verifier.archive_lock(manifest.code_provenance.dependency_lock_hash, tmp_path)
    assert not archived.exists()


def test_missing_snapshot_cannot_pass_from_recorded_flag(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    batch.unlink()
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)


def test_all_snapshots_must_be_verified(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    manifest.source_refs[0].input_snapshots += (
        SimpleNamespace(
            immutable_uri="https://example.invalid/object", content_hash="a" * 64
        ),
    )
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)


def test_bronze_path_cannot_escape_root(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    assert verifier._snapshot_path("bronze://../uv.lock") is None


def test_corrupt_config_is_not_verified(tmp_path):
    verifier, manifest, batch, lock = evidence(tmp_path)
    (verifier.config_root / "saved-config.json").write_text("{")
    assert "effective_config_hash" not in verifier.verify(manifest)


@pytest.mark.parametrize("state", ["original", "changed", "missing"])
def test_provider_qualified_bronze_snapshot_is_verified(tmp_path, state):
    verifier, manifest, batch, _ = evidence(tmp_path)
    manifest.source_refs[0].input_snapshots[
        0
    ].immutable_uri = "bronze://chembl/activity/batch.jsonl"
    if state == "changed":
        batch.write_bytes(b"modified")
    elif state == "missing":
        batch.unlink()
    result = verifier.verify(manifest)
    if state == "missing":
        assert "input_snapshot_fingerprint" not in result
    else:
        assert result["input_snapshot_fingerprint"] is (state == "original")


@pytest.mark.parametrize(
    "uri",
    [
        "bronze://chembl/activity/../tissue/batch.jsonl",
        "bronze://chembl/activity/../../../uv.lock",
    ],
)
def test_qualified_bronze_snapshot_cannot_escape_source_scope(tmp_path, uri):
    verifier, _, _, _ = evidence(tmp_path)
    assert verifier._snapshot_path(uri, "chembl", "activity") is None


def test_trusted_base_rejects_absolute_file_uri_escape(tmp_path):
    """Evidence-context verifiers must not open absolute paths outside alias."""
    alias = tmp_path / "data"
    alias.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "secret.bin"
    target.write_bytes(b"secret-bytes")
    digest = sha256(target.read_bytes()).hexdigest()
    verifier = ReplayObjectVerifier(
        alias / "config",
        alias / "locks",
        alias / "bronze",
        trusted_base=alias,
    )
    manifest = SimpleNamespace(
        run_id=UUID("11111111-1111-4111-8111-111111111111"),
        code_provenance=SimpleNamespace(
            effective_config_hash=None,
            effective_config_artifact_id=None,
            dependency_lock_hash=None,
        ),
        source_refs=(
            SimpleNamespace(
                provider="chembl",
                entity="activity",
                input_snapshots=(
                    SimpleNamespace(
                        immutable_uri=f"file://{target}",
                        content_hash=digest,
                    ),
                ),
            ),
        ),
        objects={},
    )
    # Escaped absolute URI must not count as a verified snapshot.
    assert verifier.verify(manifest) == {}


@pytest.mark.parametrize("linked_path", ["index", "record"])
def test_trusted_base_rejects_symlinked_effective_config_escape(tmp_path, linked_path):
    """Outward effective-config symlinks must not yield effective_config_hash=True."""
    alias = (tmp_path / "data").resolve()
    alias.mkdir()
    config_root = alias / "config"
    config = {
        "identity_version": "effective-config-v1",
        "config_data": {"limit": 100},
    }
    config_hash = stable_json_hash(config)
    run_id = UUID("11111111-1111-4111-8111-111111111111")
    outside = tmp_path / "outside-config.json"
    outside.write_text(
        json.dumps(
            {
                "artifact_id": "saved-config",
                "semantic_artifact": {"effective_execution_config": config},
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    index = config_root / "_by_run_id" / f"{run_id}.txt"
    index.parent.mkdir(parents=True)
    try:
        if linked_path == "index":
            index.symlink_to(outside)
        else:
            index.write_text("saved-config", encoding="utf-8")
            (config_root / "saved-config.json").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink unavailable: {exc}")

    verifier = ReplayObjectVerifier(
        config_root,
        alias / "locks",
        alias / "bronze",
        trusted_base=alias,
    )
    manifest = SimpleNamespace(
        run_id=run_id,
        code_provenance=SimpleNamespace(
            effective_config_hash=config_hash,
            effective_config_artifact_id="saved-config",
            dependency_lock_hash=None,
        ),
        source_refs=(),
        objects={},
    )
    assert "effective_config_hash" not in verifier.verify(manifest)


def test_replay_file_without_valid_expected_digest_stays_unknown(tmp_path):
    from bioetl.infrastructure.control_plane.replay_object_verifier import verify_file

    path = tmp_path / "evidence.bin"
    path.write_bytes(b"saved evidence")
    assert verify_file(path, "invalid") is None
    assert verify_file(path, None) is None


_IUPHAR_REFERENCE = "configs/reference/iuphar/2026.3.1"
_IUPHAR_WINDOWS_ROOT = f"file:///D:/old%20checkout/BioETL/{_IUPHAR_REFERENCE}"


@pytest.fixture
def iuphar_evidence(tmp_path, request):
    alias = tmp_path / "data"
    verifier, manifest, _, _ = evidence(alias)
    configs = tmp_path / "runtime" / "configs"
    release = configs / "reference" / "iuphar" / "2026.3.1"
    release.mkdir(parents=True)
    snapshot = release / "snapshot.json"
    profile = release / getattr(request, "param", "profile.json")
    snapshot_id = "gtopdb:2026.3.1:original"
    snapshot.write_text(
        json.dumps({"artifact": "bioetl_iuphar_snapshot", "snapshot_id": snapshot_id}),
        encoding="utf-8",
    )
    snapshot_digest = sha256(snapshot.read_bytes()).hexdigest()
    profile.write_text(
        json.dumps(
            {
                "artifact": "bioetl_iuphar_profile",
                "snapshot": {"path": "snapshot.json", "sha256": snapshot_digest},
            }
        ),
        encoding="utf-8",
    )
    profile_digest = sha256(profile.read_bytes()).hexdigest()
    manifest.pipeline_name = "chembl_target"
    manifest.resolved_config = {
        "target_classification": {
            "snapshot_manifest": f"{_IUPHAR_REFERENCE}/{profile.name}",
            "snapshot_manifest_sha256": profile_digest,
        }
    }
    source = RunSourceRef(
        provider="iuphar",
        entity="target_classification",
        pipeline_name="chembl_target",
        input_snapshots=(
            RunInputSnapshotRef(
                snapshot_id=snapshot_id,
                content_hash=snapshot_digest,
                immutable_uri=f"{_IUPHAR_WINDOWS_ROOT}/snapshot.json",
            ),
            RunInputSnapshotRef(
                snapshot_id=f"profile:{profile_digest}",
                content_hash=profile_digest,
                immutable_uri=f"{_IUPHAR_WINDOWS_ROOT}/{profile.name}",
            ),
        ),
    )
    manifest.source_refs += (source,)
    verifier = replace(verifier, trusted_base=alias, iuphar_configs_root=configs)
    return verifier, manifest, source, profile, snapshot


def _set_iuphar_source(manifest, source: RunSourceRef) -> None:
    manifest.source_refs = (*manifest.source_refs[:-1], source)


@pytest.mark.parametrize("portable", [False, True])
@pytest.mark.parametrize(
    "iuphar_evidence", ["profile.json", "profile-exchanger-v2.json"], indirect=True
)
def test_verifies_exact_pinned_iuphar_pair(iuphar_evidence, portable):
    verifier, manifest, source, profile, snapshot = iuphar_evidence
    if portable:
        portable_refs = []
        for ref in source.input_snapshots:
            assert ref.immutable_uri is not None
            portable_refs.append(
                replace(ref, immutable_uri=ref.immutable_uri.split("/BioETL/", 1)[1])
            )
        _set_iuphar_source(
            manifest, replace(source, input_snapshots=tuple(portable_refs))
        )
    original = (profile.read_bytes(), snapshot.read_bytes())
    assert verifier.verify(manifest)["input_snapshot_fingerprint"] is True
    assert (profile.read_bytes(), snapshot.read_bytes()) == original


@pytest.mark.parametrize(
    "relative",
    [
        "2026.3.2/profile-exchanger-v2.json",
        "2026.3.1/profile-exchanger-v3.json",
        "2026.3.1/custom/profile-exchanger-v2.json",
    ],
)
def test_rejects_unregistered_versioned_profile(relative, iuphar_evidence):
    _, manifest, _, _, _ = iuphar_evidence
    manifest.resolved_config["target_classification"]["snapshot_manifest"] = (
        f"configs/reference/iuphar/{relative}"
    )
    assert iuphar_profile_pin(manifest) is None


@pytest.mark.parametrize("damage", [None, "tampered", "substituted", "missing"])
def test_verifies_additional_pinned_iuphar_objects(iuphar_evidence, damage):
    verifier, manifest, source, profile, _ = iuphar_evidence
    acceptance = profile.with_name("acceptance.json")
    acceptance.write_bytes(b'{"artifact":"acceptance evidence"}')
    acceptance_hash = sha256(acceptance.read_bytes()).hexdigest()
    document = json.loads(profile.read_bytes())
    document["acceptance"] = {"path": acceptance.name, "sha256": acceptance_hash}
    profile.write_text(json.dumps(document), encoding="utf-8")
    profile_hash = sha256(profile.read_bytes()).hexdigest()
    manifest.resolved_config["target_classification"]["snapshot_manifest_sha256"] = (
        profile_hash
    )
    snapshot_ref, old_profile_ref = source.input_snapshots
    profile_ref = replace(
        old_profile_ref,
        snapshot_id=f"profile:{profile_hash}",
        content_hash=profile_hash,
    )
    accepted_uri = f"{_IUPHAR_REFERENCE}/{acceptance.name}"
    refs = (
        snapshot_ref,
        profile_ref,
        RunInputSnapshotRef(
            snapshot_id=f"acceptance:{acceptance_hash}",
            content_hash=acceptance_hash,
            immutable_uri=accepted_uri
            if damage != "substituted"
            else acceptance.parent.parent.as_uri(),
        ),
    )
    _set_iuphar_source(manifest, replace(source, input_snapshots=refs))
    if damage == "tampered":
        acceptance.write_bytes(b"tampered")
    elif damage == "missing":
        acceptance.unlink()
    result = verifier.verify(manifest).get("input_snapshot_fingerprint")
    assert (
        result
        is {None: True, "tampered": False, "substituted": None, "missing": None}[damage]
    )


@pytest.mark.parametrize("role", ["profile", "snapshot"])
@pytest.mark.parametrize("damage", ["missing", "tampered"])
def test_rehashes_pinned_iuphar_inputs(iuphar_evidence, role, damage):
    verifier, manifest, _, profile, snapshot = iuphar_evidence
    changed = profile if role == "profile" else snapshot
    if damage == "missing":
        changed.unlink()
        assert "input_snapshot_fingerprint" not in verifier.verify(manifest)
    else:
        changed.write_bytes(b"changed bytes")
        assert verifier.verify(manifest)["input_snapshot_fingerprint"] is False


@pytest.mark.parametrize(
    "substitution",
    [
        "file:///D:/old/%2e%2e/BioETL",
        "file:///D:/old%2fcheckout/BioETL",
        "file://host/D:/old/BioETL",
        "file:///D:/old/BioETL/configs/reference/iuphar/old/..",
    ],
)
def test_unproven_iuphar_uri_does_not_use_local_copy(iuphar_evidence, substitution):
    verifier, manifest, source, _, _ = iuphar_evidence
    ref, *other_refs = source.input_snapshots
    uri = f"{substitution}/{_IUPHAR_REFERENCE}/snapshot.json"
    _set_iuphar_source(
        manifest,
        replace(source, input_snapshots=(replace(ref, immutable_uri=uri), *other_refs)),
    )
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)


def test_wrong_source_or_missing_pin_remains_unknown(iuphar_evidence):
    verifier, manifest, source, _, _ = iuphar_evidence
    _set_iuphar_source(manifest, replace(source, pipeline_name="chembl_assay"))
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)
    _set_iuphar_source(manifest, source)
    manifest.resolved_config = {}
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)


def test_iuphar_snapshot_must_match_profile_pin(iuphar_evidence):
    verifier, manifest, source, _, _ = iuphar_evidence
    ref, *other_refs = source.input_snapshots
    _set_iuphar_source(
        manifest,
        replace(
            source, input_snapshots=(replace(ref, content_hash="a" * 64), *other_refs)
        ),
    )
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)


def test_rejects_iuphar_symlink_even_when_external_bytes_match(
    iuphar_evidence, tmp_path
):
    verifier, manifest, _, _, snapshot = iuphar_evidence
    outside = tmp_path / "outside.json"
    snapshot.rename(outside)
    try:
        snapshot.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink unavailable: {exc}")
    assert "input_snapshot_fingerprint" not in verifier.verify(manifest)
