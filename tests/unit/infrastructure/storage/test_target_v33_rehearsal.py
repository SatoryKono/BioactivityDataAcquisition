"""Physical four-table rehearsal; admission is intentionally stubbed here."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from shutil import copyfile

import meteorjson as orjson
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from deltalake import DeltaTable, write_deltalake

from tests.helpers.synthetic_paths import symlink_for_test

from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.infrastructure.storage import target_classification_migration as migration
from bioetl.infrastructure.storage import (
    target_classification_migration_rehearsal as admitted,
)
from bioetl.infrastructure.storage import (
    target_migration_writer_commands as writer_commands,
)
from bioetl.infrastructure.storage import target_classification_migration_pins as pins
from bioetl.infrastructure.storage.delta.table_ops import resolve_parquet_file_uri
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
)
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_synthetic import (
    recovery_config_pair,
)

pytestmark = pytest.mark.unit
_PROFILE = "1" * 64
_TABLES = ("silver", "gold", "composite_silver", "composite_gold")
_BUNDLE = (*_TABLES, "composite_config", "config")


def test_recover_missing_candidate_yaml_requires_independent_digest(tmp_path):
    occurrence = tmp_path / "rehearsal"
    checked = {
        "config": occurrence / "target.yaml",
        "candidate_config": occurrence / "candidate.yaml",
        "backup": occurrence / "backup",
    }
    original = checked["backup"] / "copy-config"
    copy = checked["backup"] / "dependencies" / "rehearsal" / "candidate.yaml"
    copy.parent.mkdir(parents=True)
    original.write_bytes(b"original")
    copy.write_bytes(b"candidate")
    digest = migration.sha256_file(copy)
    with pytest.raises(ValueError, match="identify candidate config"):
        recovery_config_pair(checked, tmp_path)
    assert recovery_config_pair(
        checked, tmp_path, expected_candidate_sha256=digest
    ) == (
        original,
        copy,
    )
    checked["config"].write_bytes(b"damaged active YAML")
    assert recovery_config_pair(
        checked, tmp_path, expected_candidate_sha256=digest
    ) == (original, copy)
    assert checked["config"].read_bytes() == b"damaged active YAML"
    copy.write_bytes(b"changed")
    with pytest.raises(ValueError, match="identify candidate config"):
        recovery_config_pair(checked, tmp_path, expected_candidate_sha256=digest)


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
        composite_config=root / "composite.yaml",
        candidate_composite_config=root / "candidate-composite.yaml",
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
    paths.composite_config.write_text("composite: old\n", encoding="utf-8")
    paths.candidate_composite_config.write_text("composite: new\n", encoding="utf-8")
    binding = TargetDeploymentBinding(
        config_path=str(paths.config),
        original_config_sha256=migration.sha256_file(paths.config),
        deployment_config_sha256=migration.sha256_file(paths.candidate_config),
        silver_path=str(paths.silver),
        gold_path=str(paths.gold),
        composite_silver_path=str(paths.composite_silver),
        composite_gold_path=str(paths.composite_gold),
        composite_config_path=str(paths.composite_config),
        composite_config_sha256=migration.sha256_file(paths.composite_config),
        candidate_composite_config_sha256=migration.sha256_file(
            paths.candidate_composite_config
        ),
        profile_sha256=_PROFILE,
        settings_sha256="synthetic",
        role="rehearsal",
        rehearsal_root=str(root),
        approved_workspace=str(tmp_path),
    )
    monkeypatch.setattr(writer_commands, "assert_no_managed_writers", lambda: None)
    # This test proves journal/physical recovery, not candidate admission.
    monkeypatch.setattr(
        admitted,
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
    names = _BUNDLE
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    versions = {
        name: (
            DeltaTable(str(getattr(paths, name))).metadata().id,
            DeltaTable(str(getattr(paths, name))).version(),
        )
        for name in _TABLES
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


@pytest.mark.parametrize("name", _BUNDLE)
@pytest.mark.parametrize("stage", ["promoted", "restored"])
def test_rehearsal_postcheck_detects_changed_bundle_bytes(
    bundle, monkeypatch, name, stage
):
    from scripts.ops import target_classification_migration as cli

    paths, binding = bundle
    originals = {item: migration._tree_hashes(getattr(paths, item)) for item in _BUNDLE}
    promote = cli.promote_target_migration
    rollback = cli.rollback_target_migration
    plan = paths.workspace / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "paths": {key: str(value) for key, value in asdict(paths).items()},
                "legacy_include_fields": ["target_id"],
                "source_profile": "V31",
                "destination_profile": "V33",
            }
        ),
        encoding="utf-8",
    )

    def tamper():
        path = getattr(paths, name)
        if name.endswith("config"):
            path.write_bytes(path.read_bytes() + b"\n# changed after publication\n")
            return
        delta = DeltaTable(str(path))
        identity = (delta.metadata().id, delta.version())
        parquet = Path(resolve_parquet_file_uri(delta.file_uris()[0]))
        frame = pq.read_table(parquet)
        index = frame.schema.get_field_index("entity_id")
        frame = frame.set_column(index, "entity_id", pa.array(["changed"] * len(frame)))
        pq.write_table(frame, parquet)
        delta = DeltaTable(str(path))
        assert (delta.metadata().id, delta.version()) == identity

    def promote_then_tamper(*args, **kwargs):
        result = promote(*args, **kwargs)
        if stage == "promoted":
            tamper()
        return result

    def rollback_then_tamper(*args, **kwargs):
        result = rollback(*args, **kwargs)
        if stage == "restored":
            tamper()
        return result

    monkeypatch.setattr(
        cli, "resolve_configs_root", lambda: paths.workspace / "configs"
    )
    monkeypatch.setattr(cli, "_bind_rehearsal", lambda *args, **kwargs: binding)
    monkeypatch.setattr(cli, "promote_target_migration", promote_then_tamper)
    monkeypatch.setattr(cli, "rollback_target_migration", rollback_then_tamper)
    with pytest.raises(ValueError, match=f"rehearsal published bytes differ: {name}"):
        cli.main(["rehearsal-cycle", "--plan", str(plan)])
    assert json.loads((paths.backup / "journal.json").read_bytes())["phase"] == (
        "rolled_back"
    )
    if stage == "promoted":
        assert {
            item: migration._tree_hashes(getattr(paths, item)) for item in _BUNDLE
        } == originals


@pytest.mark.parametrize("rename_number", range(1, 13))
def test_failure_at_each_bundle_rename_restores_originals(
    bundle, monkeypatch, rename_number
):
    paths, binding = bundle
    names = _BUNDLE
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


@pytest.mark.parametrize("save_number", range(2, 14))
def test_journal_write_failure_recovers_all_originals(bundle, monkeypatch, save_number):
    paths, binding = bundle
    names = _BUNDLE
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    from bioetl.infrastructure.storage import (
        target_classification_migration_ops as migration_ops,
    )

    save = migration_ops._save
    calls = 0

    def fail_once(backup, state):
        nonlocal calls
        calls += 1
        if calls == save_number:
            raise OSError("injected journal failure")
        save(backup, state)

    monkeypatch.setattr(migration_ops, "_save", fail_once)
    with pytest.raises(OSError, match="injected journal failure"):
        migration.promote_target_migration(paths, deployment=binding)
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_interrupted_rename_is_recoverable_from_persisted_journal(
    bundle, monkeypatch, error
):
    paths, binding = bundle
    names = _BUNDLE
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    rename = Path.rename

    def interrupt(path, target):
        if path == paths.candidate_composite_gold:
            raise error("simulated process interruption")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", interrupt)
    with pytest.raises(error, match="simulated process interruption"):
        migration.promote_target_migration(paths, deployment=binding)
    monkeypatch.setattr(Path, "rename", rename)
    assert (
        migration.rollback_target_migration(paths, deployment=binding)["phase"]
        == "rolled_back"
    )
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


def _exit_after_rename(paths, binding, source, action, *, no_replace=False):
    # A separate process exits after rename but before journal acknowledgement.
    # Its admission is stubbed, as in the other physical recovery tests.
    program = """
import json, os, sys
from pathlib import Path
from bioetl.infrastructure.storage import target_classification_migration as migration
from bioetl.infrastructure.storage import target_classification_migration_bundle as bundle_ops
from bioetl.infrastructure.storage import target_classification_migration_rehearsal as admitted
from bioetl.infrastructure.storage import target_migration_writer_commands as writer_commands
from bioetl.infrastructure.storage.target_deployment_binding import TargetDeploymentBinding

paths = migration.TargetMigrationPaths(**{k: Path(v) for k, v in json.loads(sys.argv[1]).items()})
binding = TargetDeploymentBinding(**json.loads(sys.argv[2]))
writer_commands.assert_no_managed_writers = lambda: None
admitted.validate_target_candidate = lambda *a, **kw: {"stubbed": True, "profile_sha256": "1" * 64}
owner, operation = (bundle_ops, "_rename_no_replace") if sys.argv[5] == "no-replace" else (Path, "rename")
rename = getattr(owner, operation)
def crash_after_rename(path, target):
    result = rename(path, target)
    if path == Path(sys.argv[3]):
        os._exit(73)
    return result
setattr(owner, operation, crash_after_rename)
getattr(migration, sys.argv[4] + "_target_migration")(paths, deployment=binding)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            json.dumps({key: str(value) for key, value in asdict(paths).items()}),
            json.dumps(asdict(binding)),
            str(source),
            action,
            "no-replace" if no_replace else "rename",
        ],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 73, result.stderr


@pytest.mark.parametrize(
    "source",
    [
        "candidate_composite_gold",
        "composite_config",
        "candidate_composite_config",
        "candidate_config",
    ],
)
def test_process_exit_after_rename_recovers_four_tables(bundle, source):
    paths, binding = bundle
    names = _BUNDLE
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    _exit_after_rename(paths, binding, getattr(paths, source), "promote")
    assert orjson.loads((paths.backup / "journal.json").read_bytes())["phase"] == (
        "promoting"
    )
    assert (
        migration.rollback_target_migration(paths, deployment=binding)["phase"]
        == "rolled_back"
    )
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == originals[name]


@pytest.mark.parametrize("after_displacement", [True, False])
def test_interrupted_rollback_can_be_retried(bundle, after_displacement):
    paths, binding = bundle
    names = _BUNDLE
    originals = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    _prepare(paths, binding)
    migration.promote_target_migration(paths, deployment=binding)
    source = (
        paths.composite_gold
        if after_displacement
        else paths.backup / "original-composite_gold"
    )
    _exit_after_rename(
        paths, binding, source, "rollback", no_replace=after_displacement
    )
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
    collect = admitted.collect_target_dependencies

    def dependencies(*args, **kwargs):
        return {**collect(*args, **kwargs), external.name: digest}

    monkeypatch.setattr(admitted, "collect_target_dependencies", dependencies)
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
    symlink_for_test(paths.workspace / ".bioetl-target-migration.lock", victim)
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


@pytest.mark.parametrize("candidate", [False, True])
def test_rehearsal_rejects_changed_composite_configuration(bundle, candidate):
    paths, binding = bundle
    _prepare(paths, binding)
    config = paths.candidate_composite_config if candidate else paths.composite_config
    config.write_text("changed\n", encoding="utf-8")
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
    symlink_for_test(source_file, outside)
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


def test_composite_path_checks_precede_workspace_resolution(bundle):
    paths, _ = bundle
    missing_workspace = paths.workspace / "missing-workspace"
    incomplete = replace(
        paths, workspace=missing_workspace, candidate_composite_gold=None
    )
    with pytest.raises(ValueError, match="composite migration requires all four"):
        incomplete.checked(isolated_rehearsal=True)
    with pytest.raises(ValueError, match="four-table promotion is disabled"):
        replace(paths, workspace=missing_workspace).checked()
    absent = replace(
        paths,
        workspace=missing_workspace,
        composite_silver=None,
        composite_gold=None,
        candidate_composite_silver=None,
        candidate_composite_gold=None,
        composite_config=None,
        candidate_composite_config=None,
    )
    with pytest.raises(ValueError, match="isolated V33 rehearsal requires all four"):
        absent.checked(isolated_rehearsal=True)


def test_production_v33_promotion_remains_fail_closed(bundle):
    paths, binding = bundle
    _prepare(paths, binding)
    production = replace(
        binding, role="deployment", rehearsal_root="", approved_workspace=""
    )
    names = _BUNDLE
    original = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    journal = (paths.backup / "journal.json").read_bytes()

    with pytest.raises(ValueError, match="reserved for RF-013"):
        migration.promote_target_migration(paths, deployment=production)
    with pytest.raises(ValueError, match="four-table promotion is disabled"):
        migration.promote_target_migration(
            paths, deployment=production, cutover_authority="RF-013"
        )

    assert (paths.backup / "journal.json").read_bytes() == journal
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == original[name]
        assert getattr(paths, "candidate_" + name).exists()
        assert not (paths.backup / ("original-" + name)).exists()


def test_promotion_records_each_move_before_both_renames(bundle, monkeypatch):
    paths, binding = bundle
    names = _BUNDLE
    _prepare(paths, binding)
    sources = {
        getattr(paths, prefix + name): (name, prefix or "original")
        for name in names
        for prefix in ("", "candidate_")
    }
    observed = []
    rename = Path.rename

    def check_journal(source, destination):
        name, kind = sources[source]
        index = names.index(name)
        journal = orjson.loads((paths.backup / "journal.json").read_bytes())
        assert journal["phase"] == "promoting"
        assert journal["moved"] == list(names[: index + 1])
        assert journal["activated"] == list(names[:index])
        observed.append((name, kind))
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", check_journal)
    assert migration.promote_target_migration(paths, deployment=binding)["phase"] == (
        "promoted"
    )
    assert observed == [
        (name, kind) for name in names for kind in ("original", "candidate_")
    ]


def test_rollback_checks_original_bytes_before_restoring_any_pair(bundle, monkeypatch):
    paths, binding = bundle
    names = _BUNDLE
    dependency = paths.config.parent / "rehearsal-dependency.json"
    dependency.write_text("{}", encoding="utf-8")
    collect = admitted.collect_target_dependencies

    def dependencies(*args, **kwargs):
        return {
            **collect(*args, **kwargs),
            dependency.relative_to(paths.workspace).as_posix(): migration.sha256_file(
                dependency
            ),
        }

    monkeypatch.setattr(admitted, "collect_target_dependencies", dependencies)
    _prepare(paths, binding)
    migration.promote_target_migration(paths, deployment=binding)
    live = {name: migration._tree_hashes(getattr(paths, name)) for name in names}
    corrupt = paths.backup / "original-composite_gold" / "unexpected-file"
    corrupt.write_bytes(b"tampered")
    dependency.unlink()

    with pytest.raises(ValueError, match="original rollback bytes changed"):
        migration.rollback_target_migration(paths, deployment=binding)

    assert not dependency.exists()
    for name in names:
        assert migration._tree_hashes(getattr(paths, name)) == live[name]
        assert (paths.backup / ("original-" + name)).exists()


def test_interrupted_rollback_refuses_drift_in_an_unmoved_config(bundle, monkeypatch):
    paths, binding = bundle
    prepared = _prepare(paths, binding)
    rename = Path.rename

    def interrupt(path, target):
        if path == paths.gold:
            raise KeyboardInterrupt("interrupted before gold rename")
        return rename(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupt)
        with pytest.raises(KeyboardInterrupt, match="interrupted before gold"):
            migration.promote_target_migration(paths, deployment=binding)
    paths.composite_config.write_text("changed after interruption\n", encoding="utf-8")

    with pytest.raises(ValueError, match="original rollback bytes changed"):
        migration.rollback_target_migration(paths, deployment=binding)

    assert (
        migration._tree_hashes(paths.silver) == prepared["candidate_hashes"]["silver"]
    )
    assert (paths.backup / "original-silver").exists()
    assert (
        orjson.loads((paths.backup / "journal.json").read_bytes())["phase"]
        == "promoting"
    )
