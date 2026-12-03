"""Physical four-table rehearsal; admission is intentionally stubbed here."""

from dataclasses import replace
from pathlib import Path
from shutil import copyfile

import orjson
import pyarrow as pa
import pytest
import yaml
from deltalake import DeltaTable, write_deltalake

from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.infrastructure.storage import target_classification_migration as migration
from bioetl.infrastructure.storage import target_classification_migration_pins as pins
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)

pytestmark = pytest.mark.unit
_PROFILE = "1" * 64


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    root = tmp_path / "reports/local/v33"
    root.mkdir(parents=True)
    paths = migration.TargetMigrationPaths(
        workspace=tmp_path,
        silver=root / "silver",
        gold=root / "gold",
        assay=root / "assay",
        config=root / "config.yaml",
        candidate_silver=root / "candidate-silver",
        candidate_gold=root / "candidate-gold",
        candidate_config=root / "candidate-config.yaml",
        backup=root / "backup",
        composite_silver=root / "composite-silver",
        composite_gold=root / "composite-gold",
        candidate_composite_silver=root / "candidate-composite-silver",
        candidate_composite_gold=root / "candidate-composite-gold",
    )
    for name, contract in (
        ("silver", "3.1.0"),
        ("gold", "3.1.0"),
        ("candidate_silver", "3.3.0"),
        ("candidate_gold", "3.3.0"),
    ):
        row = dict.fromkeys(classification_fields(contract), "fixture")
        row.update(
            entity_id="chembl:CHEMBL1",
            target_id="CHEMBL1",
            target_class_profile_sha256=_PROFILE,
        )
        rows = (
            [
                {**row, "_is_current": False, "_version": 1},
                {**row, "_is_current": True, "_version": 2},
            ]
            if name.endswith("gold")
            else [row]
        )
        write_deltalake(str(getattr(paths, name)), pa.Table.from_pylist(rows))
    for name in (
        "composite_silver",
        "composite_gold",
        "candidate_composite_silver",
        "candidate_composite_gold",
    ):
        row = dict.fromkeys(classification_fields("3.3.0"), "fixture")
        row.update(
            entity_id="chembl:CHEMBL1",
            target_id="CHEMBL1",
            marker=name.removeprefix("candidate_"),
            target_class_profile_sha256=_PROFILE,
            target_classification_owner=COMPOSITE_CLASSIFICATION_OWNER,
        )
        write_deltalake(str(getattr(paths, name)), pa.Table.from_pylist([row]))
    write_deltalake(str(paths.assay), pa.table({"target_id": ["CHEMBL1"]}))
    paths.config.write_text(
        yaml.safe_dump({"pipeline": {"target_classification": {"mode": "off"}}})
    )
    paths.candidate_config.write_text(
        yaml.safe_dump(
            {
                "pipeline": {
                    "target_classification": {"mode": "off", "table_contract": "3.3.0"}
                }
            }
        )
    )
    composite_config = root / "composite.yaml"
    composite_config.write_text("composite: synthetic\n", encoding="utf-8")
    binding = TargetDeploymentBinding(
        config_path=str(paths.config),
        original_config_sha256=migration.sha256_file(paths.config),
        deployment_config_sha256=migration.sha256_file(paths.candidate_config),
        silver_path=str(paths.silver),
        gold_path=str(paths.gold),
        composite_silver_path=str(paths.composite_silver),
        composite_gold_path=str(paths.composite_gold),
        composite_config_path=str(composite_config),
        composite_config_sha256=migration.sha256_file(composite_config),
        profile_sha256=_PROFILE,
        settings_sha256="synthetic",
        role="rehearsal",
        rehearsal_root=str(root),
        approved_workspace=str(tmp_path),
    )
    monkeypatch.setattr(migration, "assert_no_managed_writers", lambda: None)
    # This test proves journal/physical recovery, not candidate admission.
    monkeypatch.setattr(
        migration,
        "validate_target_candidate",
        lambda *args, **kwargs: {"stubbed": True, "profile_sha256": _PROFILE},
    )
    return paths, binding


def _prepare(paths, binding, source_profile="V31"):
    return migration.prepare_target_migration(
        paths,
        legacy_include_fields=("target_id",),
        deployment=binding,
        source_profile=source_profile,
        destination_profile="V33",
    )


@pytest.mark.parametrize("source_profile", ["V31", "V32"])
def test_four_real_delta_tables_promote_and_restore_exact_bytes(bundle, source_profile):
    paths, binding = bundle
    if source_profile == "V32":
        row = dict.fromkeys(classification_fields("3.2.0"), "fixture")
        row.update(
            entity_id="chembl:CHEMBL1",
            target_id="CHEMBL1",
            target_class_profile_sha256=_PROFILE,
        )
        for name in ("silver", "gold"):
            rows = (
                [
                    {**row, "_is_current": False, "_version": 1},
                    {**row, "_is_current": True, "_version": 2},
                ]
                if name == "gold"
                else [row]
            )
            write_deltalake(
                str(getattr(paths, name)),
                pa.Table.from_pylist(rows),
                mode="overwrite",
                schema_mode="overwrite",
            )
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    versions = {
        name: (
            DeltaTable(str(getattr(paths, name))).metadata().id,
            DeltaTable(str(getattr(paths, name))).version(),
        )
        for name in names[:-1]
    }
    prepared = _prepare(paths, binding, source_profile)
    assert len(prepared["rehearsal_table_pins"]) == 8
    assert set(prepared["original_hashes"]) == set(names)
    composite_config = Path(binding.composite_config_path)
    assert (
        prepared["dependencies"][
            composite_config.relative_to(paths.workspace).as_posix()
        ]
        == binding.composite_config_sha256
    )
    promoted = migration.promote_target_migration(paths, deployment=binding)
    assert promoted["phase"] == "promoted"
    assert promoted["activated"] == list(names)
    for name in names:
        assert (
            migration._tree_hashes(getattr(paths, name))
            == prepared["candidate_hashes"][name]
        )
    composite_config.unlink()
    restored = migration.rollback_target_migration(paths, deployment=binding)
    assert restored["phase"] == "rolled_back"
    assert migration.sha256_file(composite_config) == binding.composite_config_sha256
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]
    for name, identity in versions.items():
        table = DeltaTable(str(getattr(paths, name)))
        assert (table.metadata().id, table.version()) == identity


@pytest.mark.parametrize("rename_number", range(1, 11))
def test_failure_at_each_bundle_rename_restores_originals(
    bundle, monkeypatch, rename_number
):
    paths, binding = bundle
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    rename = Path.rename
    calls = 0

    def fail_once(path, target):
        nonlocal calls
        calls += 1
        if calls == rename_number:
            raise OSError("injected rename failure")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_once)
    with pytest.raises(OSError, match="injected rename failure"):
        migration.promote_target_migration(paths, deployment=binding)
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


@pytest.mark.parametrize("save_number", range(2, 12))
def test_journal_write_failure_recovers_all_originals(bundle, monkeypatch, save_number):
    paths, binding = bundle
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    save = migration._save
    calls = 0

    def fail_once(backup, state):
        nonlocal calls
        calls += 1
        if calls == save_number:
            raise OSError("injected journal failure")
        save(backup, state)

    monkeypatch.setattr(migration, "_save", fail_once)
    with pytest.raises(OSError, match="injected journal failure"):
        migration.promote_target_migration(paths, deployment=binding)
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


def test_interrupted_rename_is_recoverable_from_persisted_journal(bundle, monkeypatch):
    paths, binding = bundle
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    rename = Path.rename

    def interrupt(path, target):
        if path == paths.candidate_composite_gold:
            raise KeyboardInterrupt("simulated process interruption")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", interrupt)
    with pytest.raises(KeyboardInterrupt, match="simulated process interruption"):
        migration.promote_target_migration(paths, deployment=binding)
    monkeypatch.setattr(Path, "rename", rename)
    assert (
        migration.rollback_target_migration(paths, deployment=binding)["phase"]
        == "rolled_back"
    )
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


def test_rollback_refuses_incomplete_promoted_journal(bundle):
    paths, binding = bundle
    _prepare(paths, binding)
    state = migration.promote_target_migration(paths, deployment=binding)
    state["moved"] = []
    state["activated"] = []
    migration._save(paths.backup, state)

    with pytest.raises(ValueError, match="journal"):
        migration.rollback_target_migration(paths, deployment=binding)
    saved = orjson.loads((paths.backup / "journal.json").read_bytes())
    assert saved["phase"] == "promoted"


def test_rehearsal_rollback_does_not_restore_external_dependencies(bundle, monkeypatch):
    paths, binding = bundle
    external = paths.workspace / "external-profile.json"
    external.write_text("{}", encoding="utf-8")
    digest = migration.sha256_file(external)
    collect = migration.collect_target_dependencies

    def dependencies(*args, **kwargs):
        return {**collect(*args, **kwargs), external.name: digest}

    monkeypatch.setattr(migration, "collect_target_dependencies", dependencies)
    _prepare(paths, binding)
    migration.promote_target_migration(paths, deployment=binding)
    external.unlink()
    with pytest.raises(ValueError, match="dependency"):
        migration.rollback_target_migration(paths, deployment=binding)
    assert not external.exists()


def test_migration_lock_refuses_symlink(bundle):
    paths, binding = bundle
    victim = paths.workspace / "lock-victim"
    victim.write_bytes(b"")
    (paths.workspace / ".bioetl-target-migration.lock").symlink_to(victim)
    with pytest.raises((OSError, ValueError), match="lock|symbolic"):
        _prepare(paths, binding)
    assert victim.read_bytes() == b""
    assert not paths.backup.exists()


def test_rehearsal_rejects_changed_composite_version_before_promotion(bundle):
    paths, binding = bundle
    _prepare(paths, binding)
    rows = DeltaTable(str(paths.composite_gold)).to_pyarrow_table()
    write_deltalake(
        str(paths.composite_gold),
        rows,
        mode="append",
    )
    with pytest.raises(ValueError, match="changed"):
        migration.promote_target_migration(paths, deployment=binding)
    assert paths.candidate_silver.exists()


def test_rehearsal_rejects_changed_composite_configuration(bundle):
    paths, binding = bundle
    _prepare(paths, binding)
    Path(binding.composite_config_path).write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="deployment binding differs"):
        migration.promote_target_migration(paths, deployment=binding)
    assert paths.candidate_silver.exists()


def test_rehearsal_rejects_disagreeing_composite_gold_projection(bundle):
    paths, binding = bundle
    rows = (
        DeltaTable(str(paths.candidate_composite_gold)).to_pyarrow_table().to_pylist()
    )
    rows[0]["iuphar_family_id"] = "different"
    write_deltalake(
        str(paths.candidate_composite_gold),
        pa.Table.from_pylist(rows),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="Silver/Gold classification differs"):
        _prepare(paths, binding)
    assert not paths.backup.exists()


def test_rehearsal_rejects_changed_composite_nonclassification_data(bundle):
    paths, binding = bundle
    rows = (
        DeltaTable(str(paths.candidate_composite_silver)).to_pyarrow_table().to_pylist()
    )
    rows[0]["marker"] = "changed"
    write_deltalake(
        str(paths.candidate_composite_silver),
        pa.Table.from_pylist(rows),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="composite target value changed"):
        _prepare(paths, binding)
    assert not paths.backup.exists()


def test_rehearsal_refuses_linked_delta_data(bundle, monkeypatch):
    paths, binding = bundle
    read_pin = pins._delta_pin
    visited = []

    def track_pin(path, **kwargs):
        visited.append(path)
        return read_pin(path, **kwargs)

    monkeypatch.setattr(pins, "_delta_pin", track_pin)
    source_file = next(paths.composite_silver.glob("*.parquet"))
    outside = paths.workspace / "outside.parquet"
    copyfile(source_file, outside)
    source_file.unlink()
    source_file.symlink_to(outside)
    with pytest.raises(ValueError, match="external or missing data files"):
        _prepare(paths, binding)
    assert paths.composite_silver not in visited
    assert not paths.backup.exists()


def test_four_table_bundle_is_not_authorized_for_deployment_or_wrong_root(bundle):
    paths, binding = bundle
    with pytest.raises(ValueError, match="unsupported target migration transition"):
        _prepare(
            paths,
            replace(
                binding, role="deployment", rehearsal_root="", approved_workspace=""
            ),
        )
    with pytest.raises(ValueError, match="rehearsal root"):
        _prepare(paths, replace(binding, rehearsal_root=str(paths.workspace)))
    assert not paths.backup.exists()
