"""Isolate a real V31 config's old profile closure from synthetic V33 writes."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from shutil import copytree
from urllib.parse import urlsplit

import pytest
import yaml

from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    build_composite_runtime_policy,
)
from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
    bind_target_synthetic_v33_rehearsal,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
    collect_synthetic_rehearsal_dependencies,
)
from iuphar_target_class.stage0.io import sha256_file
from tests.helpers.iuphar_snapshot import write_fixture_json
from tests.unit.iuphar_target_class.test_v33_producer_loader import (
    _synthetic_shadow_profile,
)

pytest_plugins = ("tests.unit.composition.test_target_migration_rehearsal",)
pytestmark = pytest.mark.unit


@pytest.fixture
def external_old_profile(rehearsal):
    paths, occurrence, copied, active, settings, _, old_profile = rehearsal
    old_root = active / "reference/old-profile"
    copytree(old_profile.parent, old_root)
    old_profile = old_root / old_profile.name
    active_config = active / "entities/chembl/target.yaml"
    source = yaml.safe_load(active_config.read_bytes())
    source["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "snapshot_manifest": old_profile.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": sha256_file(old_profile),
    }
    active_config.write_text(yaml.safe_dump(source), encoding="utf-8")
    paths.config.write_bytes(active_config.read_bytes())
    root, profile = _synthetic_shadow_profile(occurrence / "v33-profile")
    candidate_profile = root / "p0.json"
    digest = write_fixture_json(candidate_profile, profile)
    source["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": candidate_profile.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": digest,
    }
    paths.candidate_config.write_text(yaml.safe_dump(source), encoding="utf-8")
    evidence_root = occurrence / "evidence"
    evidence_root.mkdir()
    artifact = evidence_root / "artifact.bin"
    artifact.write_bytes(b"synthetic evidence")
    proof = evidence_root / "proof.json"
    proof_sha = write_fixture_json(
        proof,
        {
            "artifact": "bioetl_iuphar_pipeline_evidence",
            "schema_version": 1,
            "artifact_sha256": {artifact.name: sha256_file(artifact)},
        },
    )
    inputs = evidence_root / "inputs.json"
    write_fixture_json(inputs, {})
    standalone = evidence_root / "standalone.json"
    write_fixture_json(
        standalone,
        {"evidence_manifest": {"immutable_uri": str(proof), "sha256": proof_sha}},
    )
    evidence = CompositeRehearsalEvidence(
        inputs,
        sha256_file(inputs),
        standalone,
        sha256_file(standalone),
        proof,
        proof_sha,
        "attempt-1",
        {},
        {},
    )
    return paths, occurrence, copied, active, settings, old_profile, evidence


def _bind(case):
    paths, occurrence, copied, active, settings, _, _ = case
    return bind_target_synthetic_v33_rehearsal(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        settings=settings,
        active_configs_root=active,
    )


def test_active_v31_profile_closure_is_copied_and_pinned(external_old_profile):
    paths, occurrence, _, active, _, old_profile, evidence = external_old_profile
    active_config = active / "entities/chembl/target.yaml"
    original = collect_target_dependencies(
        workspace=paths.workspace, configs=(active_config,)
    )
    before = {name: (paths.workspace / name).read_bytes() for name in original}
    binding = _bind(external_old_profile)
    dependencies = collect_synthetic_rehearsal_dependencies(
        paths.checked(), paths.workspace, binding, evidence
    )
    assert all(
        (paths.workspace / name).is_relative_to(occurrence) for name in dependencies
    )
    assert old_profile.relative_to(paths.workspace).as_posix() not in dependencies
    assert not original.keys() & dependencies.keys()
    copied_digests = {
        digest for name, digest in dependencies.items() if name not in original
    }
    assert set(original.values()) - {sha256_file(active_config)} <= copied_digests
    assert all(
        (paths.workspace / name).read_bytes() == raw for name, raw in before.items()
    )


def test_old_profile_relative_file_uris_resolve_from_the_receipt(external_old_profile):
    paths, occurrence, _, active, _, old_profile, evidence = external_old_profile
    receipt_path = old_profile.parent / "acceptance.json"
    receipt = json.loads(receipt_path.read_bytes())
    for item in receipt["artifact_references"]:
        filename = Path(urlsplit(item["immutable_uri"]).path).name
        item["immutable_uri"] = f"file:reference-fixture/{filename}"
    receipt_digest = write_fixture_json(receipt_path, receipt)
    profile = json.loads(old_profile.read_bytes())
    profile["acceptance"]["sha256"] = receipt_digest
    profile_digest = write_fixture_json(old_profile, profile)
    canonical = active / "entities/chembl/target.yaml"
    document = yaml.safe_load(canonical.read_bytes())
    document["pipeline"]["target_classification"]["snapshot_manifest_sha256"] = (
        profile_digest
    )
    canonical.write_text(yaml.safe_dump(document), encoding="utf-8")
    paths.config.write_bytes(canonical.read_bytes())
    binding = _bind(external_old_profile)
    dependencies = collect_synthetic_rehearsal_dependencies(
        paths.checked(), paths.workspace, binding, evidence
    )
    old_proof = old_profile.parent / "reference-fixture/pipeline_proof.json"
    copied_proof = (
        occurrence
        / ".synthetic-old-profile-closure"
        / old_proof.relative_to(paths.workspace)
    )
    assert dependencies[copied_proof.relative_to(paths.workspace).as_posix()] == (
        sha256_file(old_proof)
    )
    assert old_proof.relative_to(paths.workspace).as_posix() not in dependencies


def test_relative_standalone_evidence_uri_resolves_from_its_manifest(
    external_old_profile,
):
    paths, _, _, _, _, _, evidence = external_old_profile
    standalone = json.loads(evidence.standalone_manifest.read_bytes())
    standalone["evidence_manifest"]["immutable_uri"] = "file:proof.json"
    digest = write_fixture_json(evidence.standalone_manifest, standalone)
    binding = _bind(external_old_profile)
    dependencies = collect_synthetic_rehearsal_dependencies(
        paths.checked(),
        paths.workspace,
        binding,
        replace(evidence, standalone_manifest_sha256=digest),
    )
    proof = evidence.standalone_manifest.parent / "proof.json"
    assert dependencies[proof.relative_to(paths.workspace).as_posix()] == sha256_file(
        proof
    )


def test_rejects_old_config_copy_different_from_active(external_old_profile):
    paths, occurrence, _, active, _, _, _ = external_old_profile
    active_config = active / "entities/chembl/target.yaml"
    before = active_config.read_bytes()
    paths.config.write_bytes(paths.config.read_bytes() + b"\n# different bytes\n")
    with pytest.raises(ValueError, match="active canonical bytes"):
        _bind(external_old_profile)
    assert active_config.read_bytes() == before
    assert not (occurrence / ".synthetic-old-profile-closure").exists()


@pytest.mark.parametrize("name", ["enrich-profile.json", "targets.json"])
def test_rejects_mismatched_old_profile_copy(external_old_profile, name):
    paths, occurrence, _, active, _, old_profile, evidence = external_old_profile
    active_config = active / "entities/chembl/target.yaml"
    before = active_config.read_bytes(), old_profile.read_bytes()
    binding = _bind(external_old_profile)
    source = old_profile.parent / name
    copied = (
        occurrence
        / ".synthetic-old-profile-closure"
        / source.relative_to(paths.workspace)
    )
    copied.write_bytes(b"different old profile bytes")
    with pytest.raises(ValueError, match="digest mismatch"):
        collect_synthetic_rehearsal_dependencies(
            paths.checked(), paths.workspace, binding, evidence
        )
    with pytest.raises(ValueError, match="different bytes"):
        _bind(external_old_profile)
    assert (active_config.read_bytes(), old_profile.read_bytes()) == before


def test_rejects_hardlinked_old_profile_copy(external_old_profile):
    paths, occurrence, _, _, _, old_profile, _ = external_old_profile
    copied = (
        occurrence
        / ".synthetic-old-profile-closure"
        / old_profile.relative_to(paths.workspace)
    )
    copied.parent.mkdir(parents=True)
    copied.hardlink_to(old_profile)
    before = old_profile.read_bytes()
    with pytest.raises(ValueError, match="hard-linked"):
        _bind(external_old_profile)
    assert old_profile.read_bytes() == before


def test_rejects_redirected_copy_root(external_old_profile):
    _, occurrence, _, _, _, old_profile, _ = external_old_profile
    before = old_profile.read_bytes()
    try:
        (occurrence / ".synthetic-old-profile-closure").symlink_to(
            old_profile.parent, target_is_directory=True
        )
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("the Windows test process cannot create symbolic links")
        raise
    with pytest.raises(ValueError, match="symlink|overlap active"):
        _bind(external_old_profile)
    assert old_profile.read_bytes() == before


def test_cannot_reintroduce_old_source_as_rehearsal_evidence(external_old_profile):
    paths, _, _, _, _, old_profile, evidence = external_old_profile
    binding = _bind(external_old_profile)
    changed = replace(
        evidence,
        input_manifest=old_profile,
        input_manifest_sha256=sha256_file(old_profile),
    )
    with pytest.raises(ValueError, match="overlaps active old dependencies"):
        collect_synthetic_rehearsal_dependencies(
            paths.checked(), paths.workspace, binding, changed
        )


@pytest.mark.skipif(
    sys.platform == "win32", reason="synthetic V33 requires secure POSIX renames"
)
def test_real_v31_config_four_table_promotion_and_rollback_stay_isolated(
    rehearsal, monkeypatch
):
    from bioetl.composition.bootstrap.assembly.storage import (
        load_target_runtime_profile,
    )
    from bioetl.composition.bootstrap.cli import metrics as target_rehearsal_protection
    from bioetl.infrastructure.storage import (
        target_synthetic_rehearsal_binding as target_synthetic_rehearsal_binding,
    )
    from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
        read_synthetic_v33_old_profile,
    )
    from bioetl.infrastructure.adapters.iuphar.adapter import (
        IupharTargetClassificationAdapter,
    )
    from bioetl.infrastructure.config.pipeline_config_api import (
        load_pipeline_config_uncached,
    )
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.schemas.target_classification_config import (
        TargetClassificationYamlConfig,
    )
    from bioetl.infrastructure.storage.target_classification_migration import (
        prepare_target_migration,
        promote_target_migration,
        rollback_target_migration,
    )
    from tests.integration.infrastructure.storage import test_iuphar_v33_rehearsal

    paths, occurrence, _, active, _, _, _ = rehearsal
    active_data = paths.workspace / "active-data"
    active_data.mkdir()
    sentinel = active_data / "sentinel"
    sentinel.write_bytes(b"active data must not change")
    live_settings = Settings(_env_file=None, test_mode=True, data_dir=active_data)
    monkeypatch.setattr(
        target_rehearsal_protection, "get_settings", lambda: live_settings
    )
    real_bind = bind_target_synthetic_v33_rehearsal
    active_bytes = {}

    def bind_with_realistic_active_config(paths, **kwargs):
        canonical = active / "entities/chembl/target.yaml"
        config = yaml.safe_load(canonical.read_bytes())
        original = (
            paths.workspace
            / config["pipeline"]["target_classification"]["snapshot_manifest"]
        )
        reference = active / "reference/old-profile"
        copytree(original.parent, reference)
        profile = reference / original.name
        config["pipeline"]["target_classification"]["snapshot_manifest"] = (
            profile.relative_to(paths.workspace).as_posix()
        )
        canonical.write_text(yaml.safe_dump(config), encoding="utf-8")
        paths.config.write_bytes(canonical.read_bytes())
        sources = collect_target_dependencies(
            workspace=paths.workspace, configs=(canonical,)
        )
        active_bytes.update(
            {name: (paths.workspace / name).read_bytes() for name in sources}
        )
        return real_bind(paths, **kwargs)

    monkeypatch.setattr(
        test_iuphar_v33_rehearsal,
        "bind_target_synthetic_v33_rehearsal",
        bind_with_realistic_active_config,
    )
    paths, fields, binding, evidence = test_iuphar_v33_rehearsal._four_table_case(
        rehearsal
    )
    prepared = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    assert not active_bytes.keys() & prepared["dependencies"].keys()
    assert all(
        (paths.workspace / name).is_relative_to(occurrence)
        for name in prepared["dependencies"] | prepared["dependency_backups"]
    )
    assert (
        promote_target_migration(
            paths,
            deployment=binding,
            rehearsal_evidence=evidence,
            runtime_policy=build_composite_runtime_policy(),
        )["phase"]
        == "promoted"
    )
    with pytest.raises(ValueError, match="requires the original configuration"):
        with read_synthetic_v33_old_profile(paths, deployment=binding):
            pytest.fail("a promoted configuration must not be used for old replay")
    source_profile = next(
        name
        for name in active_bytes
        if name.endswith("old-profile/enrich-profile.json")
    )
    copy = occurrence / ".synthetic-old-profile-closure" / source_profile
    copy.unlink()
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )
    assert copy.read_bytes() == active_bytes[source_profile]
    assert all(
        (paths.workspace / name).read_bytes() == value
        for name, value in active_bytes.items()
    )
    assert sentinel.read_bytes() == b"active data must not change"

    # An old configuration keeps its original profile path.  Replaying it must
    # use the independently restored closure even if the original disappears.
    config = load_pipeline_config_uncached(
        "chembl_target", configs_root=occurrence / "configs"
    )
    original = load_target_runtime_profile(config, dependency_root=paths.workspace)
    assert original is not None
    row = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
        "pref_name": "known enzyme",
    }
    args = {
        "input_row_id": "row-1",
        "run_id": "replay-1",
        "run_started_at": "2026-01-01T00:00:00Z",
    }
    expected = IupharTargetClassificationAdapter(original).classify_record(row, **args)
    assert expected.projection["iuphar_match_status"] == "matched"
    assert expected.projection["iuphar_target_id"] == "1"
    (paths.workspace / source_profile).unlink()
    with pytest.raises(FileNotFoundError):
        load_target_runtime_profile(config, dependency_root=paths.workspace)
    with read_synthetic_v33_old_profile(paths, deployment=binding) as (_, profile):
        assert profile is not None
        assert profile.profile_uri == copy.as_uri()
        assert (
            IupharTargetClassificationAdapter(profile).classify_record(row, **args)
            == expected
        )
    unbound = config.model_copy(
        update={"target_classification": TargetClassificationYamlConfig(mode="off")}
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            target_synthetic_rehearsal_binding,
            "load_pipeline_config_uncached",
            lambda *args, **kwargs: unbound,
        )
        with pytest.raises(ValueError, match="classification is not bound by YAML"):
            with read_synthetic_v33_old_profile(paths, deployment=binding):
                pytest.fail("an unbound inherited classification must not be used")
    copy.write_bytes(b"tampered historical profile")
    with pytest.raises(ValueError, match="digest mismatch"):
        with read_synthetic_v33_old_profile(paths, deployment=binding):
            pytest.fail("a changed copied closure must not be readable")


@pytest.mark.skipif(
    sys.platform == "win32", reason="synthetic V33 requires POSIX renames"
)
def test_synthetic_v33_builds_standalone_candidates_without_runtime_admission(
    rehearsal,
):
    from deltalake import DeltaTable

    from bioetl.infrastructure.adapters.iuphar import load_profile
    from bioetl.infrastructure.storage.target_classification_migration import (
        prepare_target_migration,
        promote_target_migration,
    )
    from tests.unit.composition.test_target_migration_rehearsal import (
        _bind as bind_existing_rehearsal,
    )
    from tests.unit.composition.test_target_migration_rehearsal import (
        _build_rehearsal_candidates,
    )

    paths, occurrence, copied, active, settings, fields, _ = rehearsal
    initial = bind_existing_rehearsal(rehearsal)
    _build_rehearsal_candidates(paths, fields, initial)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=initial)
    promote_target_migration(paths, deployment=initial)
    (active / "entities/chembl/target.yaml").write_bytes(paths.config.read_bytes())

    root, document = _synthetic_shadow_profile(occurrence / "v33-profile")
    profile = root / "p0.json"
    digest = write_fixture_json(profile, document)
    deployment = yaml.safe_load(paths.config.read_bytes())
    deployment["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": profile.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": digest,
    }
    paths.candidate_config.write_text(yaml.safe_dump(deployment), encoding="utf-8")
    paths = replace(paths, backup=occurrence / "v33-backup")
    binding = bind_target_synthetic_v33_rehearsal(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        settings=settings,
        active_configs_root=active,
    )
    built = _build_rehearsal_candidates(paths, fields, binding, source_profile="V31")
    assert built["status"] == "complete"
    assert built["validation"]["qualification"] == "synthetic_not_admitted"
    assert (
        DeltaTable(paths.candidate_silver).version()
        == DeltaTable(paths.silver).version() + 1
    )
    assert (
        DeltaTable(paths.candidate_gold).version()
        == DeltaTable(paths.gold).version() + 1
    )
    with pytest.raises(ValueError, match="requires executed.*acceptance"):
        load_profile(profile, digest, require_acceptance=True)
