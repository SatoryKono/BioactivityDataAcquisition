"""Actual loader, admitted synthetic V2 bytes and physical Delta rehearsal."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from shutil import copytree, ignore_patterns

import orjson
import pyarrow as pa
import pytest
import yaml
from deltalake import DeltaTable, PostCommitHookProperties, write_deltalake

from tests.helpers.synthetic_paths import symlink_for_test

from bioetl.composition.bootstrap.cli.metrics import (
    bind_target_deployment,
    bind_target_rehearsal,
    bind_target_rehearsal_recovery,
)
from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.schemas.silver_chembl_core import CHEMBL_TARGET_SCHEMA
from bioetl.infrastructure.storage.delta.schema_ops import coerce_null_types_for_delta
from bioetl.infrastructure.storage.target_candidates import (
    TargetCandidateBuildRequest,
    build_target_candidates,
    freeze_target_inputs,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    TargetMigrationPaths,
    _lock,
    _tree_hashes,
    prepare_target_migration,
    promote_target_migration,
    rollback_target_migration,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    validate_deployment_binding,
)
from bioetl.infrastructure.storage import target_migration_writer_commands
from bioetl.infrastructure.storage.target_migration_classification_checks import (
    classification_fields,
)
from bioetl.infrastructure.storage.target_migration_row_ops import read_delta
from bioetl.infrastructure.storage import target_migration_validation
from iuphar_target_class.stage0.io import sha256_file
from tests.unit.infrastructure.storage.test_target_migration_admission import (
    _gold,
    _old_row,
)
from tests.unit.infrastructure.storage.test_target_migration_dependencies import (
    deployment as make_dependency_fixture,
)
from tests.helpers.ex013_seal import plant_ex013_seal

pytestmark = pytest.mark.unit


@pytest.fixture
def rehearsal(tmp_path, monkeypatch):
    # This fixture has typed expected labels, row manifests, all six outputs,
    # actual source proof bytes and receipt closure. No validator is mocked.
    workspace, _, bundle, _ = make_dependency_fixture.__wrapped__(
        tmp_path, "reports/local/rehearsal-occurrence/inputs"
    )
    # Model a quiescent test process scope. Actual writer recognition/refusal
    # has independent tests; candidate/deployment/loader validation stays real.
    monkeypatch.setattr(
        target_migration_writer_commands.psutil, "process_iter", lambda _: ()
    )
    repository = Path(__file__).resolve().parents[3]
    active = workspace / "configs"

    def ignore_unused_configs(directory, names):
        ignored = set(ignore_patterns(".env*", "*.env", "reference")(directory, names))
        if Path(directory) == repository / "configs/quality":
            # Composite target loads its DQ YAML; QA inventories are unrelated.
            ignored.update(set(names) - {"entities"})
        return ignored

    copytree(
        repository / "configs",
        active,
        ignore=ignore_unused_configs,
    )
    plant_ex013_seal(workspace)
    # This occurrence starts with a historical V30 config and physical V30 tables.
    active_target = active / "entities/chembl/target.yaml"
    document = yaml.safe_load(active_target.read_bytes())
    document["pipeline"]["target_classification"] = {"mode": "off"}
    active_target.write_text(yaml.safe_dump(document), encoding="utf-8")
    occurrence = workspace / "reports/local/rehearsal-occurrence"
    copied = occurrence / "configs"
    copytree(active, copied, ignore=ignore_patterns(".env*", "*.env"))
    config = copied / "entities/chembl/target.yaml"
    fields = tuple(document["hash_policy"]["hash_policy"]["include_fields"])
    profile = bundle / "enrich-profile.json"
    document["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "snapshot_manifest": profile.relative_to(workspace).as_posix(),
        "snapshot_manifest_sha256": sha256_file(profile),
    }
    deployment = occurrence / "deployment.yaml"
    deployment.write_text(yaml.safe_dump(document), encoding="utf-8")
    settings = Settings(_env_file=None, test_mode=True, data_dir=occurrence / "data")
    paths = TargetMigrationPaths(
        workspace,
        settings.silver_path / "chembl/target",
        settings.gold_path / "chembl/target",
        settings.gold_path / "chembl/assay",
        config,
        occurrence / "new-silver",
        occurrence / "new-gold",
        deployment,
        occurrence / "backup",
    )
    rows = [_old_row("CHEMBL1", fields), _old_row("CHEMBL2", fields)]
    write_deltalake(
        paths.silver, pa.Table.from_pylist(rows, schema=CHEMBL_TARGET_SCHEMA)
    )
    write_deltalake(
        paths.gold, coerce_null_types_for_delta(pa.Table.from_pylist([_gold(rows[0])]))
    )
    write_deltalake(paths.assay, pa.table({"target_id": ["CHEMBL1", None]}))
    return paths, occurrence, copied, active, settings, fields, profile


def _bind(case, **kwargs):
    paths, occurrence, copied, active, settings, _, _ = case
    return bind_target_rehearsal(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        settings=settings,
        active_configs_root=active,
        **kwargs,
    )


def _build_rehearsal_candidates(paths, fields, binding, source_profile="V30"):
    output = paths.backup.with_name(f"build-{source_profile.lower()}")
    frozen = output.with_suffix(".json")
    freeze_target_inputs(
        paths,
        legacy_include_fields=fields,
        output=frozen,
        source_profile=source_profile,
        deployment=binding,
    )
    return build_target_candidates(
        TargetCandidateBuildRequest(
            paths,
            frozen,
            sha256_file(frozen),
            output,
            fields,
            "synthetic-physical-rehearsal",
            "2026-11-16T00:00:00Z",
            binding,
            source_profile=source_profile,
        )
    )


def test_legacy_rehearsal_can_bind_a_separate_assay_copy(rehearsal):
    paths, occurrence, copied, active, settings, fields, profile = rehearsal
    copy = replace(paths, assay=occurrence / "separate-assay-copy")
    binding = _bind((copy, occurrence, copied, active, settings, fields, profile))
    assert binding.role == "rehearsal"


def _v33_case(rehearsal):
    paths, occurrence, copied, active, settings, fields, profile = rehearsal
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    document["pipeline"]["target_classification"]["table_contract"] = "3.3.0"
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    composite_config = copied / "composites/target.yaml"
    composite_candidate = occurrence / "candidate-composite-config.yaml"
    composite_document = yaml.safe_load(composite_config.read_bytes())
    composite_document["composite"]["gold_contract_version"] = "1.2.0"
    composite_candidate.write_text(yaml.safe_dump(composite_document), encoding="utf-8")
    paths = replace(
        paths,
        composite_silver=settings.silver_path / "composite/target",
        composite_gold=settings.gold_path / "composite/target",
        candidate_composite_silver=occurrence / "new-composite-silver",
        candidate_composite_gold=occurrence / "new-composite-gold",
        composite_config=composite_config,
        candidate_composite_config=composite_candidate,
    )
    return paths, occurrence, copied, active, settings, fields, profile


def test_v33_rehearsal_binding_resolves_composite_outputs(rehearsal):
    case = _v33_case(rehearsal)
    paths, occurrence, copied, active, settings, fields, profile = case
    binding = _bind(case)
    assert binding.composite_silver_path == str(paths.composite_silver.resolve())
    assert binding.composite_gold_path == str(paths.composite_gold.resolve())
    assert binding.composite_config_path == str(paths.composite_config.resolve())
    assert binding.composite_config_sha256 == sha256_file(paths.composite_config)
    assert binding.candidate_composite_config_sha256 == sha256_file(
        paths.candidate_composite_config
    )
    validate_deployment_binding(paths.checked(isolated_rehearsal=True), binding)
    wrong = replace(paths, composite_gold=occurrence / "wrong-composite-gold")
    with pytest.raises(ValueError, match="different composite target destinations"):
        _bind((wrong, occurrence, copied, active, settings, fields, profile))


@pytest.mark.parametrize("field", ["composite_config", "candidate_composite_config"])
def test_v33_requires_both_composite_configuration_paths(rehearsal, field):
    case = _v33_case(rehearsal)
    with pytest.raises(ValueError, match="all four table paths and both configs"):
        _bind((replace(case[0], **{field: None}), *case[1:]))


@pytest.mark.parametrize("version", [None, "1.1.0", "1.3.0", 1.2])
def test_v33_rejects_wrong_composite_candidate_version(rehearsal, version):
    case = _v33_case(rehearsal)
    candidate = case[0].candidate_composite_config
    document = yaml.safe_load(candidate.read_bytes())
    document["composite"]["gold_contract_version"] = version
    candidate.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="Gold contract must be 1.2.0"):
        _bind(case)


@pytest.mark.parametrize("change", ["seed", "destination", "top_level", "type"])
def test_v33_composite_candidate_cannot_change_other_yaml_values(rehearsal, change):
    case = _v33_case(rehearsal)
    candidate = case[0].candidate_composite_config
    document = yaml.safe_load(candidate.read_bytes())
    if change == "seed":
        document["composite"]["seed"]["pipeline"] = "chembl_assay"
    elif change == "destination":
        document["composite"]["merge"]["output"]["gold"] = "gold/composite/other"
    elif change == "top_level":
        document["maintenance"]["unexpected"] = "changed"
    else:
        # Python equality considers True == 1; YAML value types still differ.
        document["composite"]["execution"]["checkpoint_enabled"] = 1
    candidate.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="only gold_contract_version"):
        _bind(case)


def test_v33_composite_source_must_be_the_active_canonical_bytes(rehearsal):
    case = _v33_case(rehearsal)
    source = case[0].composite_config
    source.write_bytes(source.read_bytes() + b"\n# drift\n")
    with pytest.raises(
        ValueError, match="composite configuration must equal active bytes"
    ):
        _bind(case)


def test_v33_composite_source_must_be_in_the_copied_tree(rehearsal):
    case = _v33_case(rehearsal)
    wrong = case[1] / "other-composite.yaml"
    wrong.write_bytes(case[0].composite_config.read_bytes())
    with pytest.raises(ValueError, match="copied composite configuration"):
        _bind((replace(case[0], composite_config=wrong), *case[1:]))


def test_v33_rejects_unregistered_source_composite_gold_version(rehearsal):
    case = _v33_case(rehearsal)
    source = case[0].composite_config
    document = yaml.safe_load(source.read_bytes())
    document["composite"]["gold_contract_version"] = "9.0.0"
    source.write_text(yaml.safe_dump(document), encoding="utf-8")
    (case[3] / "composites/target.yaml").write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="unknown composite target Gold version"):
        _bind(case)


def _build_v33_rehearsal(rehearsal):
    paths, occurrence, copied, active, settings, fields, profile = rehearsal
    initial = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, initial)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=initial)
    promote_target_migration(paths, deployment=initial)
    active_target = active / "entities/chembl/target.yaml"
    active_target.write_bytes(paths.config.read_bytes())
    document = yaml.safe_load(paths.config.read_bytes())
    document["pipeline"]["target_classification"]["table_contract"] = "3.3.0"
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    full = replace(
        _v33_case((paths, occurrence, copied, active, settings, fields, profile))[0],
        backup=occurrence / "v33-backup",
    )
    case = (full, occurrence, copied, active, settings, fields, profile)
    binding = _bind(case)
    standalone = replace(
        full,
        composite_silver=None,
        composite_gold=None,
        candidate_composite_silver=None,
        candidate_composite_gold=None,
        composite_config=None,
        candidate_composite_config=None,
    )
    standalone_binding = replace(
        binding,
        composite_silver_path="",
        composite_gold_path="",
        composite_config_path="",
        composite_config_sha256="",
        candidate_composite_config_sha256="",
    )
    frozen = occurrence / "v33-frozen.json"
    freeze_target_inputs(
        standalone,
        legacy_include_fields=fields,
        output=frozen,
        source_profile="V31",
        deployment=standalone_binding,
    )
    prior_tables = {
        name: DeltaTable(str(getattr(full, name))) for name in ("silver", "gold")
    }
    prior_snapshots = {
        name: table.to_pyarrow_table() for name, table in prior_tables.items()
    }
    built = build_target_candidates(
        TargetCandidateBuildRequest(
            standalone,
            frozen,
            sha256_file(frozen),
            occurrence / "v33-build",
            fields,
            "synthetic-v33-rehearsal",
            "2026-11-16T00:00:00Z",
            standalone_binding,
            source_profile="V31",
        )
    )
    assert built["status"] == "complete"
    for name, original in prior_tables.items():
        path = getattr(full, "candidate_" + name)
        candidate_table = DeltaTable(str(path))
        assert candidate_table.metadata().id == original.metadata().id
        assert candidate_table.version() == original.version() + 1
        historical = DeltaTable(str(path), version=original.version())
        assert historical.to_pyarrow_table().equals(prior_snapshots[name])
    historical_data = next(full.gold.rglob("*.parquet"))
    candidate_history = full.candidate_gold / historical_data.relative_to(full.gold)
    history_bytes = candidate_history.read_bytes()
    try:
        candidate_history.write_bytes(history_bytes + b"corrupt historical data")
        with pytest.raises(ValueError, match="changed an original Delta file"):
            target_migration_validation.validate_target_candidate(
                standalone.checked(),
                fields,
                workspace=paths.workspace,
                source_profile="V31",
            )
    finally:
        candidate_history.write_bytes(history_bytes)
    impostor = occurrence / "different-gold-table"
    write_deltalake(impostor, DeltaTable(str(full.candidate_gold)).to_pyarrow_table())
    with pytest.raises(ValueError, match="must append one version"):
        target_migration_validation.validate_target_candidate(
            {**standalone.checked(), "candidate_gold": impostor},
            fields,
            workspace=paths.workspace,
            source_profile="V31",
        )
    target = next(
        row
        for row in read_delta(full.candidate_silver)
        if row["target_id"] == "CHEMBL1"
    )
    candidate = {
        "entity_id": target["entity_id"],
        "target_id": target["target_id"],
        "content_hash": target["content_hash"],
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        **{name: target[name] for name in classification_fields("3.3.0")},
    }
    old = {
        name: value
        for name, value in candidate.items()
        if name
        not in set(classification_fields("3.3.0")) - set(classification_fields("3.2.0"))
    }
    for name in ("composite_silver", "composite_gold"):
        destination = getattr(full, name)
        candidate_path = getattr(full, "candidate_" + name)
        old_rows = coerce_null_types_for_delta(pa.Table.from_pylist([old]))
        write_deltalake(destination, old_rows)
        write_deltalake(destination, old_rows, mode="overwrite")
        prior_tables[name] = DeltaTable(str(destination))
        prior_snapshots[name] = prior_tables[name].to_pyarrow_table()
        copytree(destination, candidate_path)
        write_deltalake(
            candidate_path,
            coerce_null_types_for_delta(pa.Table.from_pylist([candidate])),
            mode="overwrite",
            schema_mode="merge",
            post_commithook_properties=PostCommitHookProperties(
                create_checkpoint=False, cleanup_expired_logs=False
            ),
        )
    for name in ("composite_silver", "composite_gold"):
        destination = getattr(full, name)
        candidate_path = getattr(full, "candidate_" + name)
        historical_data = next(destination.rglob("*.parquet"))
        candidate_history = candidate_path / historical_data.relative_to(destination)
        history_bytes = candidate_history.read_bytes()
        try:
            candidate_history.write_bytes(history_bytes + b"corrupt historical data")
            with pytest.raises(ValueError, match="changed an original Delta file"):
                target_migration_validation.validate_target_candidate(
                    full.checked(isolated_rehearsal=True),
                    fields,
                    workspace=paths.workspace,
                    source_profile="V31",
                )
        finally:
            candidate_history.write_bytes(history_bytes)
    impostor_composite = occurrence / "different-composite-gold-table"
    write_deltalake(
        impostor_composite,
        DeltaTable(str(full.candidate_composite_gold)).to_pyarrow_table(),
    )
    with pytest.raises(ValueError, match="must append one version"):
        target_migration_validation.validate_target_candidate(
            {
                **full.checked(isolated_rehearsal=True),
                "candidate_composite_gold": impostor_composite,
            },
            fields,
            workspace=paths.workspace,
            source_profile="V31",
        )
    return full, binding, prior_tables, prior_snapshots


def _prepare_v33_rehearsal_cli(
    rehearsal,
    monkeypatch,
    active,
    occurrence,
    copied,
    settings,
    fields,
    full,
    binding,
    prior_tables,
    prior_snapshots,
    fault,
):
    from dataclasses import asdict

    from scripts.ops import target_classification_migration as cli

    plan = occurrence / "v33-plan.json"
    plan.write_text(
        json.dumps(
            {
                "paths": {name: str(value) for name, value in asdict(full).items()},
                "legacy_include_fields": list(fields),
                "source_profile": "V31",
                "destination_profile": "V33",
            }
        )
    )
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: active)
    monkeypatch.setattr(
        cli,
        "bind_target_rehearsal",
        lambda paths, **kwargs: bind_target_rehearsal(
            paths, active_configs_root=active, **kwargs
        ),
    )
    monkeypatch.setattr(
        cli,
        "bind_target_rehearsal_recovery",
        lambda paths, **kwargs: bind_target_rehearsal_recovery(
            paths, active_configs_root=active, **kwargs
        ),
    )

    def promote_and_inspect(*args, **kwargs):
        promoted = promote_target_migration(*args, **kwargs)
        assert promoted["phase"] == "promoted"
        assert promoted["validation"]["fk_closure"] == "PASS"
        assert (
            "replay and hashes not verified"
            in promoted["validation"]["composite_binding"]["scope"]
        )
        for name, original in prior_tables.items():
            table = DeltaTable(str(getattr(full, name)))
            assert table.metadata().id == original.metadata().id
            assert table.version() == original.version() + 1
            historical = DeltaTable(
                str(getattr(full, name)), version=original.version()
            )
            assert historical.to_pyarrow_table().equals(prior_snapshots[name])
        if fault == "interrupt":
            raise KeyboardInterrupt("synthetic interruption")
        return promoted

    monkeypatch.setattr(cli, "promote_target_migration", promote_and_inspect)
    if fault in {"postcheck", "restorecheck"}:
        verify = cli._verify_rehearsal_versions

        def fail_postcheck(*args, **kwargs):
            if kwargs["candidate"] == (fault == "postcheck"):
                raise ValueError("synthetic postcheck failure")
            return verify(*args, **kwargs)

        monkeypatch.setattr(cli, "_verify_rehearsal_versions", fail_postcheck)
    if fault == "midpromotion":
        from bioetl.infrastructure.storage import (
            target_classification_migration_ops as migration_ops,
        )

        save = migration_ops._save
        interrupted = False

        def interrupt_after_first_table(backup, state):
            nonlocal interrupted
            save(backup, state)
            if not interrupted and state["phase"] == "promoting" and state["activated"]:
                interrupted = True
                raise KeyboardInterrupt("synthetic partial promotion")

        monkeypatch.setattr(migration_ops, "_save", interrupt_after_first_table)
    return cli, [
        "rehearsal-cycle",
        "--plan",
        str(plan),
        "--rehearsal-root",
        str(occurrence),
        "--rehearsal-configs",
        str(copied),
        "--rehearsal-data",
        str(settings.data_dir),
    ]


def _run_lost_v33_recovery_checks(
    *,
    fault,
    cli,
    arguments,
    full,
    binding,
    fields,
    active,
    copied,
    occurrence,
    monkeypatch,
    capsys,
    names,
):
    prepare_target_migration(
        full,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
    )
    if fault in {"lost-midpromotion", "lost-after-composite"}:
        from bioetl.infrastructure.storage import (
            target_classification_migration_ops as migration_ops,
        )

        save = migration_ops._save

        def stop_after_first_table(backup, state):
            save(backup, state)
            activated = state["activated"]
            if (
                state["phase"] == "promoting"
                and activated
                and (
                    fault == "lost-midpromotion" or activated[-1] == "composite_config"
                )
            ):
                raise KeyboardInterrupt("simulated process loss")

        with monkeypatch.context() as patch:
            patch.setattr(migration_ops, "_save", stop_after_first_table)
            with pytest.raises(KeyboardInterrupt, match="simulated process loss"):
                promote_target_migration(full, deployment=binding)
    elif fault == "lost-during-composite":
        rename = Path.rename

        def stop_after_original_move(path, target):
            result = rename(path, target)
            if path == full.composite_config:
                raise KeyboardInterrupt("simulated process loss")
            return result

        with monkeypatch.context() as patch:
            patch.setattr(Path, "rename", stop_after_original_move)
            with pytest.raises(KeyboardInterrupt, match="simulated process loss"):
                promote_target_migration(full, deployment=binding)
    else:
        promote_target_migration(full, deployment=binding)
        assert not full.candidate_config.exists()
        assert not full.candidate_composite_config.exists()

    recovery = ["rehearsal-recover", *arguments[1:]]
    journal_path = full.backup / "journal.json"
    journal_bytes = journal_path.read_bytes()
    incomplete = json.loads(journal_bytes)
    incomplete["rehearsal_table_pins"].pop("gold")
    journal_path.write_text(json.dumps(incomplete))
    with pytest.raises(ValueError, match="invalid table pins"):
        cli.main(recovery)
    forged = json.loads(journal_bytes)
    forged["deployment_binding"]["role"] = "deployment"
    journal_path.write_text(json.dumps(forged))
    with pytest.raises(ValueError, match="recovery binding differs"):
        cli.main(recovery)
    for section, name in (
        ("original_hashes", "config"),
        ("candidate_hashes", "config"),
        ("original_hashes", "composite_config"),
        ("candidate_hashes", "composite_config"),
    ):
        forged = json.loads(journal_bytes)
        forged[section][name]["."] = "0" * 64
        journal_path.write_text(json.dumps(forged))
        with pytest.raises(ValueError, match="recovery binding differs"):
            cli.main(recovery)
    journal_path.write_bytes(journal_bytes)
    wrong_data = recovery.copy()
    wrong_data[wrong_data.index("--rehearsal-data") + 1] = str(
        occurrence / "other-data"
    )
    with pytest.raises(ValueError, match="recovery binding differs"):
        cli.main(wrong_data)
    for relative in ("entities/chembl/target.yaml", "composites/target.yaml"):
        active_config = active / relative
        before = active_config.read_bytes()
        active_config.write_bytes(before + b"\n# active drift\n")
        with pytest.raises(ValueError, match="original configurations differ"):
            cli.main(recovery)
        active_config.write_bytes(before)
    shared_policy = copied / "composites/field_groups/shared_policy.yaml"
    before = shared_policy.read_bytes()
    shared_policy.write_text("[invalid]", encoding="utf-8")
    with pytest.raises(ValueError, match="shared policy must be a mapping"):
        cli.main(recovery)
    shared_policy.write_bytes(before)
    for name in ("config", "composite_config"):
        original = full.backup / ("original-" + name)
        if not original.exists():
            original = getattr(full, name)
        candidate = getattr(full, "candidate_" + name)
        if not candidate.exists():
            candidate = getattr(full, name)
        for config_file in (original, candidate):
            before = config_file.read_bytes()
            config_file.write_bytes(before + b"\n# tampered\n")
            with pytest.raises(ValueError, match="configuration bytes differ"):
                cli.main(recovery)
            config_file.write_bytes(before)
    if fault == "lost-afterpromotion":
        for name, binding_field, mutate, error in (
            (
                "config",
                "deployment_config_sha256",
                "pipeline",
                "only target_classification",
            ),
            (
                "composite_config",
                "candidate_composite_config_sha256",
                "composite",
                "only gold_contract_version",
            ),
            (
                "composite_config",
                "candidate_composite_config_sha256",
                "version",
                "Gold contract must be 1.2.0",
            ),
        ):
            config_file = getattr(full, name)
            before = config_file.read_bytes()
            document = yaml.safe_load(before)
            if mutate == "pipeline":
                document["pipeline"]["batch_size"] += 1
            elif mutate == "composite":
                document["composite"]["execution"]["max_concurrency"] += 1
            else:
                document["composite"]["gold_contract_version"] = "1.1.0"
            config_file.write_text(yaml.safe_dump(document), encoding="utf-8")
            forged = json.loads(journal_bytes)
            digest = sha256_file(config_file)
            forged["candidate_hashes"][name] = {".": digest}
            forged["deployment_binding"][binding_field] = digest
            journal_path.write_text(json.dumps(forged))
            with pytest.raises(ValueError, match=error):
                cli.main(recovery)
            config_file.write_bytes(before)
            journal_path.write_bytes(journal_bytes)
    assert journal_path.read_bytes() == journal_bytes
    assert cli.main(recovery) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "rolled_back"
    assert set(result["restored"]) == set(names) - {"config", "composite_config"}


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "postcheck",
        "restorecheck",
        "interrupt",
        "midpromotion",
    ],
)
def test_v33_rehearsal_cycle_with_synthetic_composite_faults(
    rehearsal, monkeypatch, capsys, fault
):
    _, occurrence, copied, active, settings, fields, _ = rehearsal
    full, binding, prior_tables, prior_snapshots = _build_v33_rehearsal(rehearsal)
    names = (
        "silver",
        "gold",
        "composite_silver",
        "composite_gold",
        "composite_config",
        "config",
    )
    originals = {name: _tree_hashes(getattr(full, name)) for name in names}
    cli, arguments = _prepare_v33_rehearsal_cli(
        rehearsal,
        monkeypatch,
        active,
        occurrence,
        copied,
        settings,
        fields,
        full,
        binding,
        prior_tables,
        prior_snapshots,
        fault,
    )
    if fault == "none":
        assert cli.main(arguments) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "rolled_back"
    else:
        expected = (
            ValueError if fault in {"postcheck", "restorecheck"} else KeyboardInterrupt
        )
        with pytest.raises(expected, match="synthetic"):
            cli.main(arguments)
    journal = json.loads((full.backup / "journal.json").read_bytes())
    assert journal["phase"] == "rolled_back"
    assert all(
        _tree_hashes(getattr(full, name)) == hashes
        for name, hashes in originals.items()
    )


@pytest.mark.parametrize(
    "fault",
    [
        "lost-midpromotion",
        "lost-during-composite",
        "lost-after-composite",
        "lost-afterpromotion",
    ],
)
def test_v33_rehearsal_recovery_after_process_loss(
    rehearsal, monkeypatch, capsys, fault
):
    _, occurrence, copied, active, settings, fields, _ = rehearsal
    full, binding, prior_tables, prior_snapshots = _build_v33_rehearsal(rehearsal)
    names = (
        "silver",
        "gold",
        "composite_silver",
        "composite_gold",
        "composite_config",
        "config",
    )
    originals = {name: _tree_hashes(getattr(full, name)) for name in names}
    cli, arguments = _prepare_v33_rehearsal_cli(
        rehearsal,
        monkeypatch,
        active,
        occurrence,
        copied,
        settings,
        fields,
        full,
        binding,
        prior_tables,
        prior_snapshots,
        fault,
    )
    _run_lost_v33_recovery_checks(
        fault=fault,
        cli=cli,
        arguments=arguments,
        full=full,
        binding=binding,
        fields=fields,
        active=active,
        copied=copied,
        occurrence=occurrence,
        monkeypatch=monkeypatch,
        capsys=capsys,
        names=names,
    )
    journal = json.loads((full.backup / "journal.json").read_bytes())
    assert journal["phase"] == "rolled_back"
    assert all(
        _tree_hashes(getattr(full, name)) == hashes
        for name, hashes in originals.items()
    )


def test_actual_build_prepare_promote_and_physical_rollback_on_copy(rehearsal):
    paths, occurrence, copied, active, settings, fields, profile = rehearsal
    original = {
        name: _tree_hashes(getattr(paths, name))
        for name in ("silver", "gold", "assay", "config")
    }
    active_config = active / "entities/chembl/target.yaml"
    active_before = sha256_file(active_config)
    profile_before = {
        path: sha256_file(path) for path in profile.parent.rglob("*") if path.is_file()
    }
    binding = _bind(rehearsal)
    assert binding.role == "rehearsal"
    assert binding.profile_sha256 == sha256_file(profile)
    built = _build_rehearsal_candidates(paths, fields, binding)
    assert built["status"] == "complete"
    assert DeltaTable(paths.candidate_silver).to_pyarrow_table().num_rows == 2
    state = prepare_target_migration(
        paths, legacy_include_fields=fields, deployment=binding
    )
    assert state["phase"] == "prepared"
    assert state["source_profile"] == "V30"
    assert state["destination_profile"] == "V31"
    assert state["source_contract_version"] == "3.0.0"
    assert state["destination_contract_version"] == "3.1.0"
    assert state["config_contract_version"] == "3.0.0"
    assert state["fk_restoration"]["status"] == "closed"
    assert state["fk_restoration"]["missing_target_ids"] == []
    assert state["table_versions"]["silver"]["profile"] == "V30"
    assert state["table_versions"]["gold"]["profile"] == "V30"
    assert state["table_versions"]["assay"]["version"] == 0
    assert state["candidate_profiles"] == {"silver": "V31", "gold": "V31"}
    assert state["validation"]["profile_sha256"] == sha256_file(profile)
    assert (
        profile.relative_to(paths.workspace).as_posix()
        in state["dependency_schema_versions"]
    )
    assert profile.relative_to(paths.workspace).as_posix() in state["dependencies"]
    assert all(
        Path(paths.workspace / p).is_relative_to(occurrence)
        for p in state["dependency_backups"]
    )
    promoted = promote_target_migration(paths, deployment=binding)
    assert promoted["phase"] == "promoted"
    assert "iuphar_class" in DeltaTable(paths.silver).to_pyarrow_table().column_names
    assert (
        yaml.safe_load(paths.config.read_bytes())["pipeline"]["target_classification"][
            "mode"
        ]
        == "enrich"
    )
    assert sha256_file(active_config) == active_before
    assert all(sha256_file(path) == digest for path, digest in profile_before.items())
    recovered = bind_target_rehearsal_recovery(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        active_configs_root=active,
        settings=settings,
    )
    assert recovered == binding
    rolled_back = rollback_target_migration(paths, deployment=recovered)
    assert rolled_back["phase"] == "rolled_back"
    for name, hashes in original.items():
        assert _tree_hashes(getattr(paths, name)) == hashes
    assert (paths.backup / "failed-silver").is_dir()
    assert (paths.backup / "failed-config").is_file()
    with _lock(occurrence):
        pass
    assert sha256_file(active_config) == active_before


def test_v31_refresh_promotes_and_restores_the_previous_enrich_bundle(rehearsal):
    paths, occurrence, _, active, _, fields, profile = rehearsal
    active_config = active / "entities/chembl/target.yaml"

    initial_binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, initial_binding)
    prepare_target_migration(
        paths, legacy_include_fields=fields, deployment=initial_binding
    )
    promote_target_migration(paths, deployment=initial_binding)
    active_config.write_bytes(paths.config.read_bytes())
    active_before = sha256_file(active_config)

    original = {
        name: _tree_hashes(getattr(paths, name))
        for name in ("silver", "gold", "assay", "config")
    }
    versions = {
        name: DeltaTable(str(getattr(paths, name))).version()
        for name in ("silver", "gold")
    }
    _, _, refreshed_bundle, _ = make_dependency_fixture.__wrapped__(occurrence)
    refreshed_profile = refreshed_bundle / "enrich-profile.json"
    deployment = yaml.safe_load(paths.config.read_bytes())
    classification = deployment["pipeline"]["target_classification"]
    assert classification["mode"] == "enrich"
    assert classification["snapshot_manifest_sha256"] == sha256_file(profile)
    classification["snapshot_manifest"] = refreshed_profile.relative_to(
        paths.workspace
    ).as_posix()
    classification["snapshot_manifest_sha256"] = sha256_file(refreshed_profile)
    paths.candidate_config.write_text(yaml.safe_dump(deployment), encoding="utf-8")

    paths = replace(paths, backup=occurrence / "refresh-backup")
    binding = _bind((paths, *rehearsal[1:]))
    assert binding.profile_sha256 != initial_binding.profile_sha256
    _build_rehearsal_candidates(paths, fields, binding, source_profile="V31")
    prepared = prepare_target_migration(
        paths, legacy_include_fields=fields, deployment=binding, source_profile="V31"
    )
    assert prepared["phase"] == "prepared"
    assert prepared["source_profile"] == prepared["destination_profile"] == "V31"
    assert prepared["source_contract_version"] == "3.1.0"
    assert prepared["destination_contract_version"] == "3.1.0"
    assert prepared["fk_restoration"]["status"] == "closed"

    promoted = promote_target_migration(
        paths, deployment=binding, source_profile="V31", destination_profile="V31"
    )
    assert promoted["phase"] == "promoted"
    assert sha256_file(paths.config) == binding.deployment_config_sha256
    assert _tree_hashes(paths.assay) == original["assay"]
    for name, version in versions.items():
        table = DeltaTable(str(getattr(paths, name)))
        assert table.version() == version + 1
        assert set(
            table.to_pyarrow_table()["target_class_profile_sha256"].to_pylist()
        ) == {binding.profile_sha256}

    restored = rollback_target_migration(
        paths, source_profile="V31", destination_profile="V31", deployment=binding
    )
    assert restored["phase"] == "rolled_back"
    for name, hashes in original.items():
        assert _tree_hashes(getattr(paths, name)) == hashes
    assert sha256_file(active_config) == active_before


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_v34_recovers_after_interruption_between_renames(rehearsal, layer, monkeypatch):
    from bioetl.infrastructure.storage import target_classification_migration as driver
    from bioetl.infrastructure.storage import target_migration_binding
    from bioetl.infrastructure.storage.target_migration_rehearsal import (
        StandaloneRehearsalEvidence,
    )

    paths, occurrence, copied, active, settings, fields, _ = rehearsal
    initial_config = yaml.safe_load(paths.candidate_config.read_bytes())
    initial_config["pipeline"]["target_classification"]["table_contract"] = "3.1.0"
    paths.candidate_config.write_text(yaml.safe_dump(initial_config), encoding="utf-8")
    initial = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, initial)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=initial)
    promote_target_migration(paths, deployment=initial)

    active_config = active / "entities/chembl/target.yaml"
    active_v37 = yaml.safe_load(paths.config.read_bytes())
    active_v37["pipeline"]["target_classification"]["table_contract"] = "3.7.0"
    active_config.write_text(yaml.safe_dump(active_v37), encoding="utf-8")
    active_digest = sha256_file(active_config)
    original_config = paths.config.read_bytes()
    original_digest = sha256_file(paths.config)
    monkeypatch.setattr(
        target_migration_binding, "_HISTORICAL_V31_CONFIG_SHA256", original_digest
    )
    baseline = {
        name: _tree_hashes(getattr(paths, name))
        for name in ("silver", "gold", "assay", "config")
    }
    next_config = yaml.safe_load(original_config)
    next_config["pipeline"]["target_classification"]["table_contract"] = "3.4.0"
    paths.candidate_config.write_text(yaml.safe_dump(next_config), encoding="utf-8")
    paths = replace(paths, backup=occurrence / "v34-backup")
    paths.config.write_bytes(b"# Modified source bytes\n" + original_config)
    with pytest.raises(ValueError, match="canonical bytes"):
        _bind((paths, *rehearsal[1:]))
    paths.config.write_bytes(original_config)
    binding = _bind((paths, *rehearsal[1:]))
    assert binding.original_config_sha256 == original_digest
    _build_rehearsal_candidates(paths, fields, binding, source_profile="V31")
    frozen = occurrence / "build-v31.json"
    built = occurrence / "build-v31/build-manifest.json"
    evidence = StandaloneRehearsalEvidence(
        frozen, sha256_file(frozen), built, sha256_file(built)
    )
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V34",
        standalone_evidence=evidence,
    )
    rename = driver._rename_no_replace

    def interrupt(source, destination):
        if source == getattr(paths, "candidate_" + layer):
            raise RuntimeError(f"interrupted publishing {layer}")
        rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(driver, "_rename_no_replace", interrupt)
        with pytest.raises(RuntimeError, match=f"interrupted publishing {layer}"):
            promote_target_migration(
                paths,
                deployment=binding,
                source_profile="V31",
                destination_profile="V34",
            )
    journal = json.loads((paths.backup / "journal.json").read_bytes())
    assert journal["phase"] == "promoting"
    assert journal["moved"][-1] == layer
    assert layer not in journal["activated"]
    assert not getattr(paths, layer).exists()

    def recover():
        return bind_target_rehearsal_recovery(
            paths,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=active,
        )

    pin = "_HISTORICAL_V31_CONFIG_SHA256"
    monkeypatch.setattr(target_migration_binding, pin, "f" * 64)
    with pytest.raises(ValueError, match="recovery configuration bytes differ"):
        recover()
    monkeypatch.setattr(target_migration_binding, pin, original_digest)
    assert json.loads((paths.backup / "journal.json").read_bytes()) == journal

    # The journal still has to describe the bytes that are actually stored.
    source_bytes = paths.config.read_bytes()
    paths.config.write_bytes(b"# tampered source bytes\n")
    with pytest.raises(ValueError, match="recovery configuration bytes differ"):
        recover()
    paths.config.write_bytes(source_bytes)

    for _ in range(2):
        recovery = recover()
        assert recovery == binding
        state = rollback_target_migration(
            paths, deployment=recovery, source_profile="V31", destination_profile="V34"
        )
        assert state["phase"] == "rolled_back"
        assert sha256_file(active_config) == active_digest
        for name, hashes in baseline.items():
            assert _tree_hashes(getattr(paths, name)) == hashes
        for name in ("silver", "gold"):
            table = DeltaTable(str(getattr(paths, name)), version=0)
            assert table.to_pyarrow_table().num_rows

    (paths.assay / "unexpected-file").write_bytes(b"assay modified after rollback")
    with pytest.raises(
        ValueError, match="restored assay bytes differ from the journal"
    ):
        rollback_target_migration(
            paths, deployment=recovery, source_profile="V31", destination_profile="V34"
        )


def test_rehearsal_refuses_dependency_outside_its_occurrence(rehearsal):
    paths, _, _, _, _, fields, profile = rehearsal
    external_bundle = paths.workspace / "external-bundle"
    copytree(profile.parent, external_bundle)
    external_profile = external_bundle / profile.name
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    classification = document["pipeline"]["target_classification"]
    classification["snapshot_manifest"] = external_profile.relative_to(
        paths.workspace
    ).as_posix()
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, binding)
    with pytest.raises(ValueError, match="dependency escapes the rehearsal root"):
        prepare_target_migration(
            paths, legacy_include_fields=fields, deployment=binding
        )
    assert not paths.backup.exists()
    assert sha256_file(external_profile) == binding.profile_sha256


def test_rehearsal_rollback_refuses_external_dependency_in_journal(rehearsal):
    paths, _, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, binding)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    promote_target_migration(paths, deployment=binding)
    journal_path = paths.backup / "journal.json"
    original_journal = journal_path.read_bytes()
    journal = orjson.loads(original_journal)
    external = paths.workspace / "external-dependency"
    backup = paths.backup / "dependencies" / external.name
    backup.write_bytes(b"outside the rehearsal")
    digest = sha256_file(backup)
    journal["dependencies"][external.name] = digest
    journal["dependency_backups"][backup.relative_to(paths.workspace).as_posix()] = (
        digest
    )
    journal_path.write_bytes(orjson.dumps(journal))
    before = _tree_hashes(paths.silver)
    with pytest.raises(ValueError, match="dependency escapes the rehearsal root"):
        rollback_target_migration(paths, deployment=binding)
    assert _tree_hashes(paths.silver) == before
    assert not external.exists()
    journal_path.write_bytes(original_journal)
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )


def test_rehearsal_rollback_rejects_downgraded_binding(rehearsal):
    paths, _, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, binding)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    promote_target_migration(paths, deployment=binding)
    journal_path = paths.backup / "journal.json"
    journal = orjson.loads(journal_path.read_bytes())
    external = paths.workspace / "external-dependency"
    backup = paths.backup / "dependencies" / external.name
    backup.write_bytes(b"outside the rehearsal")
    digest = sha256_file(backup)
    journal["dependencies"][external.name] = digest
    journal["dependency_backups"][backup.relative_to(paths.workspace).as_posix()] = (
        digest
    )
    journal["deployment_binding"] = {}
    journal_path.write_bytes(orjson.dumps(journal))
    before = _tree_hashes(paths.silver)
    with pytest.raises(ValueError, match="binding"):
        rollback_target_migration(paths, deployment=binding)
    with pytest.raises(ValueError, match="binding"):
        rollback_target_migration(paths)
    assert _tree_hashes(paths.silver) == before
    assert not external.exists()


def test_rehearsal_lock_and_freeze_cannot_escape_occurrence(rehearsal):
    paths, occurrence, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    outside = paths.workspace / "outside-inputs.json"
    with pytest.raises(ValueError, match="binding"):
        freeze_target_inputs(paths, legacy_include_fields=fields, output=outside)
    assert not outside.exists()
    _build_rehearsal_candidates(paths, fields, binding)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    assert (occurrence.parent / ".bioetl-target-migration.lock").is_file()
    assert not (paths.workspace / ".bioetl-target-migration.lock").exists()


def test_nested_rehearsal_roots_share_a_lock(rehearsal):
    from bioetl.infrastructure.storage.target_deployment_binding import (
        migration_lock_root,
    )

    paths, occurrence, _, _, _, _, _ = rehearsal
    binding = _bind(rehearsal)
    nested = occurrence / "nested"
    nested.mkdir()
    nested_paths = {
        "silver": nested / "silver",
        "gold": nested / "gold",
        "config": nested / "config",
    }
    inner = replace(binding, rehearsal_root=str(nested))
    outer_lock = migration_lock_root(
        nested_paths, workspace=paths.workspace, binding=binding
    )
    inner_lock = migration_lock_root(
        nested_paths, workspace=paths.workspace, binding=inner
    )
    assert outer_lock == inner_lock == occurrence.parent
    with _lock(outer_lock), pytest.raises(OSError):
        with _lock(inner_lock):
            pytest.fail("nested rehearsal acquired a different lock")


def test_rehearsal_lock_refuses_symlink(rehearsal):
    paths, occurrence, _, _, _, _, _ = rehearsal
    sentinel = paths.workspace / "outside-lock"
    sentinel.write_bytes(b"")
    symlink_for_test(occurrence / ".bioetl-target-migration.lock", sentinel)
    with pytest.raises((OSError, ValueError)):
        with _lock(occurrence):
            pytest.fail("migration acquired a redirected lock")
    assert sentinel.read_bytes() == b""


def test_rehearsal_journal_temp_symlink_cannot_write_outside(rehearsal):
    paths, _, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, binding)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    promote_target_migration(paths, deployment=binding)
    sentinel = paths.workspace / "outside-journal"
    sentinel.write_bytes(b"unchanged")
    symlink_for_test(paths.backup / "journal.tmp", sentinel)
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )
    assert sentinel.read_bytes() == b"unchanged"


def test_rehearsal_candidate_evidence_stays_in_occurrence(rehearsal):
    paths, occurrence, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    outside_manifest = paths.workspace / "outside-inputs.json"
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        freeze_target_inputs(
            paths,
            legacy_include_fields=fields,
            output=outside_manifest,
            deployment=binding,
        )
    assert not outside_manifest.exists()
    frozen = occurrence / "frozen-output.json"
    freeze_target_inputs(
        paths, legacy_include_fields=fields, output=frozen, deployment=binding
    )
    outside = paths.workspace / "outside-evidence"
    request = TargetCandidateBuildRequest(
        paths,
        frozen,
        sha256_file(frozen),
        outside,
        fields,
        "synthetic-output-rehearsal",
        "2026-11-16T00:00:00Z",
        binding,
    )
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        build_target_candidates(request)
    assert not outside.exists()
    assert not paths.candidate_silver.exists()


def test_source_version_change_between_phases_blocks_promotion(rehearsal):
    paths, occurrence, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    frozen = occurrence / "frozen-version.json"
    freeze_target_inputs(
        paths, legacy_include_fields=fields, output=frozen, deployment=binding
    )
    build_target_candidates(
        TargetCandidateBuildRequest(
            paths,
            frozen,
            sha256_file(frozen),
            occurrence / "build-version",
            fields,
            "synthetic-version-rehearsal",
            "2026-11-16T00:00:00Z",
            binding,
        )
    )
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    current = DeltaTable(paths.silver).to_pyarrow_table()
    write_deltalake(paths.silver, current, mode="append")
    with pytest.raises(ValueError, match="source table version changed"):
        promote_target_migration(paths, deployment=binding)
    assert "iuphar_class" not in DeltaTable(paths.gold).to_pyarrow_table().column_names
    journal = json.loads((paths.backup / "journal.json").read_text(encoding="utf-8"))
    assert journal["phase"] == "prepared"


@pytest.mark.parametrize("missing", ["silver", "all"])
def test_promotion_rejects_incomplete_delta_version_pins(rehearsal, missing):
    paths, _, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    _build_rehearsal_candidates(paths, fields, binding)
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    original = _tree_hashes(paths.silver)
    journal_path = paths.backup / "journal.json"
    journal = orjson.loads(journal_path.read_bytes())
    if missing == "all":
        journal["table_versions"] = {}
    else:
        journal["table_versions"].pop(missing)
    journal_path.write_bytes(orjson.dumps(journal))

    with pytest.raises(ValueError, match="source table version pins are incomplete"):
        promote_target_migration(paths, deployment=binding)
    assert _tree_hashes(paths.silver) == original
    assert orjson.loads(journal_path.read_bytes())["phase"] == "prepared"


def test_assay_cohort_change_on_a_full_copy_blocks_promotion(rehearsal):
    paths, occurrence, _, _, _, fields, _ = rehearsal
    binding = _bind(rehearsal)
    frozen = occurrence / "frozen-assay.json"
    freeze_target_inputs(
        paths, legacy_include_fields=fields, output=frozen, deployment=binding
    )
    build_target_candidates(
        TargetCandidateBuildRequest(
            paths,
            frozen,
            sha256_file(frozen),
            occurrence / "build-assay",
            fields,
            "synthetic-assay-rehearsal",
            "2026-11-16T00:00:00Z",
            binding,
        )
    )
    prepare_target_migration(paths, legacy_include_fields=fields, deployment=binding)
    data_file = next(paths.assay.rglob("*.parquet"))
    data_file.write_bytes(data_file.read_bytes() + b"\0")
    with pytest.raises(
        ValueError, match="assay reference cohort changed|no longer readable"
    ):
        promote_target_migration(paths, deployment=binding)
    mode = yaml.safe_load(paths.config.read_bytes())["pipeline"][
        "target_classification"
    ]["mode"]
    assert mode == "off"


def test_production_binder_cannot_accept_rehearsal_config_root(rehearsal):
    paths, _, copied, _, settings, _, _ = rehearsal
    with pytest.raises(ValueError, match="active config root"):
        bind_target_deployment(paths, settings=settings, configs_root=copied)


@pytest.mark.parametrize(
    "scenario,error",
    [
        ("non_test_mode", "isolated copied configs and data"),
        ("outside_data", "isolated copied configs and data"),
        ("active_configs", "isolated copied configs and data"),
        ("wrong_active_root", "workspace must match"),
        ("shared_root", "dedicated reports/local"),
        ("active_overlap", "overlap active canonical"),
        ("active_settings_overlap", "overlap active canonical"),
    ],
)
def test_recovery_rejects_nonisolated_resources(
    rehearsal, monkeypatch, scenario, error
):
    from bioetl.composition.bootstrap.cli import metrics

    paths, occurrence, copied, active, settings, _, _ = _v33_case(rehearsal)
    if scenario == "non_test_mode":
        settings = settings.model_copy(update={"test_mode": False})
    elif scenario == "outside_data":
        settings = settings.model_copy(update={"data_dir": paths.workspace / "data"})
    elif scenario == "active_configs":
        copied = active
    elif scenario == "wrong_active_root":
        active = copied
    elif scenario == "shared_root":
        occurrence = occurrence.parent
    elif scenario == "active_overlap":
        monkeypatch.setattr(
            metrics, "resolve_target_table_paths", lambda *_: (paths.silver, paths.gold)
        )
    elif scenario == "active_settings_overlap":
        monkeypatch.setattr(metrics, "get_settings", lambda: settings)

    with pytest.raises(ValueError, match=error):
        bind_target_rehearsal_recovery(
            paths,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=active,
        )
    assert not paths.backup.exists()


@pytest.mark.parametrize(
    "field",
    [
        "config",
        "silver",
        "gold",
        "assay",
        "backup",
        "candidate_config",
        "candidate_silver",
        "candidate_gold",
    ],
)
def test_rehearsal_cannot_mutate_an_active_or_external_resource(rehearsal, field):
    paths, occurrence, copied, active, settings, _, _ = rehearsal
    external = (
        active / "entities/chembl/target.yaml"
        if field == "config"
        else paths.workspace / ("active-" + field)
    )
    changed = replace(paths, **{field: external})
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        bind_target_rehearsal(
            changed,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=active,
        )
    assert not paths.backup.exists()


def test_old_copy_must_equal_canonical_config_bytes(rehearsal):
    paths, *_ = rehearsal
    paths.config.write_bytes(paths.config.read_bytes() + b"\n# drift\n")
    with pytest.raises(ValueError, match="canonical bytes"):
        _bind(rehearsal)


def test_old_copy_rejects_equivalent_yaml_with_different_line_endings(rehearsal):
    paths, *_ = rehearsal
    original = paths.config.read_bytes()
    lf_bytes = original.replace(b"\r\n", b"\n")
    other_endings = (
        lf_bytes if b"\r\n" in original else lf_bytes.replace(b"\n", b"\r\n")
    )
    assert other_endings != original
    assert yaml.safe_load(other_endings) == yaml.safe_load(original)

    paths.config.write_bytes(other_endings)
    with pytest.raises(ValueError, match="canonical bytes"):
        _bind(rehearsal)


def test_forged_rehearsal_scope_cannot_reach_canonical_resources(rehearsal):
    paths, _, _, active, _, _, _ = rehearsal
    binding = _bind(rehearsal)
    checked = paths.checked()
    checked["config"] = active / "entities/chembl/target.yaml"
    with pytest.raises(ValueError, match="inside the rehearsal root"):
        validate_deployment_binding(checked, binding)
    forged = replace(binding, rehearsal_root=str(paths.workspace))
    with pytest.raises(ValueError, match="dedicated reports/local"):
        validate_deployment_binding(paths.checked(), forged)


def test_production_binding_document_retains_legacy_shape(rehearsal):
    binding = replace(
        _bind(rehearsal), role="deployment", rehearsal_root="", approved_workspace=""
    )
    assert "role" not in binding.document()
    assert "rehearsal_root" not in binding.document()


@pytest.mark.parametrize("test_mode,inside", [(False, True), (True, False)])
def test_rehearsal_requires_explicit_isolated_settings(rehearsal, test_mode, inside):
    paths, occurrence, copied, active, settings, _, _ = rehearsal
    settings = settings.model_copy(
        update={
            "test_mode": test_mode,
            "data_dir": settings.data_dir
            if inside
            else paths.workspace / "active-data",
        }
    )
    with pytest.raises(ValueError, match="isolated test_mode"):
        bind_target_rehearsal(
            paths,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=active,
        )


def test_rehearsal_config_may_change_classification_only(rehearsal):
    paths, *_ = rehearsal
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    document["pipeline"]["batch_size"] += 1
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="only target_classification"):
        _bind(rehearsal)


def test_rehearsal_workspace_must_match_active_repository(rehearsal):
    paths, occurrence, copied, active, settings, _, _ = rehearsal
    with pytest.raises(ValueError, match="workspace must match"):
        bind_target_rehearsal(
            paths,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=copied,
        )


def test_rehearsal_rejects_the_active_configs_tree(rehearsal):
    paths, occurrence, _, active, settings, _, _ = rehearsal
    with pytest.raises(ValueError, match="load its copied configs tree"):
        bind_target_rehearsal(
            paths,
            rehearsal_root=occurrence,
            configs_root=active,
            settings=settings,
            active_configs_root=active,
        )


def test_rehearsal_requires_enrich(rehearsal):
    paths, *_ = rehearsal
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    document["pipeline"]["target_classification"] = {"mode": "off"}
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="must select enrich"):
        _bind(rehearsal)


def test_rehearsal_rejects_missing_admitted_profile(rehearsal, monkeypatch):
    from bioetl.composition.bootstrap.cli import metrics

    monkeypatch.setattr(metrics, "load_target_runtime_profile", lambda *a, **k: None)
    with pytest.raises(ValueError, match="no admitted profile"):
        _bind(rehearsal)


def test_rehearsal_rejects_another_physical_target(rehearsal, monkeypatch):
    from bioetl.composition.bootstrap.cli import metrics

    paths, _, _, _, settings, _, _ = rehearsal
    original = metrics.resolve_target_table_paths

    def different_target(active_settings, config):
        if active_settings is settings:
            return paths.silver.parent / "other", paths.gold
        return original(active_settings, config)

    monkeypatch.setattr(
        metrics,
        "resolve_target_table_paths",
        different_target,
    )
    with pytest.raises(ValueError, match="different physical target"):
        _bind(rehearsal)


def _same_shape(row: dict[str, object], target_id: str) -> dict[str, object]:
    updated = dict(row)
    updated["target_id"] = target_id
    if "entity_id" in updated:
        updated["entity_id"] = "chembl:" + target_id
    if "pref_name" in updated:
        updated["pref_name"] = "Adenosine receptor A2b"
    for field, value in (
        ("component_ids", '["1"]'),
        ("component_types", '["PROTEIN"]'),
        ("component_accessions", '["Q60614"]'),
    ):
        if field in updated:
            updated[field] = value
    return updated


def test_restored_assay_target_closes_migration_without_changing_assay(
    rehearsal, monkeypatch
):
    from bioetl.infrastructure.storage import target_candidates
    from bioetl.infrastructure.storage.target_fk_restoration import (
        publish_target_fk_restoration,
    )
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        TargetRecoveryInput,
    )
    from bioetl.infrastructure.storage.target_migration_row_ops import read_delta

    paths, occurrence, _, _, _, fields, _ = rehearsal
    silver_before = _tree_hashes(paths.silver)
    gold_before = _tree_hashes(paths.gold)
    silver_row = next(
        row for row in read_delta(paths.silver) if row["target_id"] == "CHEMBL1"
    )
    gold_row = read_delta(paths.gold)[0]
    restored_silver = _same_shape(silver_row, "CHEMBL2237")
    restored_gold = _same_shape(gold_row, "CHEMBL2237")
    for field in (
        "component_ids",
        "component_types",
        "component_accessions",
        "pref_name",
    ):
        if field in restored_silver and field in restored_gold:
            restored_gold[field] = restored_silver[field]
    source = occurrence / "recovery/CHEMBL2237.json"
    source.parent.mkdir()
    source.write_bytes(
        orjson.dumps(
            {
                "target_id": "CHEMBL2237",
                "silver": restored_silver,
                "gold": restored_gold,
            },
            option=orjson.OPT_SORT_KEYS,
        )
    )
    write_deltalake(
        paths.assay,
        pa.table({"target_id": ["CHEMBL1", None, "CHEMBL2237"]}),
        mode="overwrite",
    )
    assay_gap = _tree_hashes(paths.assay)
    recovery = TargetRecoveryInput(
        "CHEMBL2237",
        "verified_pipeline_output",
        source.resolve().relative_to(paths.workspace.resolve()).as_posix(),
        source,
        sha256_file(source),
        restored_silver,
        restored_gold,
    )
    destination = occurrence / "fk-restoration"
    manifest = publish_target_fk_restoration(
        silver=paths.silver,
        gold=paths.gold,
        assay=paths.assay,
        config=paths.config,
        recoveries=(recovery,),
        destination=destination,
        workspace=paths.workspace,
    )
    assert (
        publish_target_fk_restoration(
            silver=paths.silver,
            gold=paths.gold,
            assay=paths.assay,
            config=paths.config,
            recoveries=(recovery,),
            destination=destination,
            workspace=paths.workspace,
        ).read_bytes()
        == manifest.read_bytes()
    )
    assert _tree_hashes(paths.assay) == assay_gap
    assert _tree_hashes(paths.silver) == silver_before
    assert _tree_hashes(paths.gold) == gold_before
    binding = _bind(rehearsal)
    with pytest.raises(ValueError, match="foreign-key closure"):
        freeze_target_inputs(
            paths,
            legacy_include_fields=fields,
            output=occurrence / "frozen-open.json",
            deployment=binding,
        )
    frozen = occurrence / "frozen-restored.json"
    freeze_target_inputs(
        paths,
        legacy_include_fields=fields,
        output=frozen,
        restoration_manifest=manifest,
        deployment=binding,
    )
    request = TargetCandidateBuildRequest(
        paths,
        frozen,
        sha256_file(frozen),
        occurrence / "build-restored",
        fields,
        "synthetic-fk-restoration",
        "2026-11-23T00:00:00Z",
        binding,
    )
    classify = target_candidates._classify_candidate_rows

    def corrupt_restored_gold(*args, **kwargs):
        projections, silver, gold, row_ids = classify(*args, **kwargs)
        next(row for row in gold if row["target_id"] == "CHEMBL2237")["pref_name"] = (
            "not the verified restoration"
        )
        return projections, silver, gold, row_ids

    with monkeypatch.context() as patch:
        patch.setattr(
            target_candidates, "_classify_candidate_rows", corrupt_restored_gold
        )
        with pytest.raises(ValueError, match="restored target changed"):
            build_target_candidates(
                replace(request, output_dir=occurrence / "build-restored-tampered")
            )
    assert not paths.candidate_silver.exists()
    assert not paths.candidate_gold.exists()

    built = build_target_candidates(request)
    assert built["status"] == "complete"
    gold_ids = {
        row["target_id"]
        for row in DeltaTable(paths.candidate_gold).to_pyarrow_table().to_pylist()
    }
    assert gold_ids == {"CHEMBL1", "CHEMBL2237"}
    state = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        restoration_manifest=manifest,
    )
    assert state["phase"] == "prepared"
    assert _tree_hashes(paths.assay) == assay_gap
    assert any(name.endswith("CHEMBL2237.json") for name in state["dependencies"])
    assert _tree_hashes(paths.gold) == gold_before
    promoted = promote_target_migration(paths, deployment=binding)
    assert promoted["phase"] == "promoted"
    promoted_ids = {
        row["target_id"]
        for row in DeltaTable(paths.gold).to_pyarrow_table().to_pylist()
    }
    assert promoted_ids == {"CHEMBL1", "CHEMBL2237"}
    assert _tree_hashes(paths.assay) == assay_gap


def test_gold_filter_conflict_stays_a_blocker_and_writes_a_decision(tmp_path):
    from bioetl.infrastructure.storage.target_fk_restoration import (
        publish_target_fk_restoration,
    )
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        TargetRecoveryInput,
        current_target_ids,
    )
    from bioetl.infrastructure.storage.target_migration_row_ops import read_delta

    row = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "pref_name": "Known",
        "organism": "Homo sapiens",
        "organism_class": "multicellular",
        "component_accessions": '["P12345"]',
        "component_ids": '["1"]',
        "component_types": '["PROTEIN"]',
    }
    blocked = {
        **row,
        "target_id": "CHEMBL2411",
        "pref_name": "5-HT3 receptor",
        "organism": "Rattus norvegicus",
        "organism_class": "unicellular",
    }
    for name, rows in (
        ("silver", [row]),
        ("gold", [row]),
        ("assay", [{"target_id": "CHEMBL1"}, {"target_id": "CHEMBL2411"}]),
    ):
        write_deltalake(tmp_path / name, pa.Table.from_pylist(rows))
    source = tmp_path / "recovery/CHEMBL2411.json"
    source.parent.mkdir()
    source.write_bytes(
        orjson.dumps(
            {"target_id": "CHEMBL2411", "silver": blocked, "gold": blocked},
            option=orjson.OPT_SORT_KEYS,
        )
    )
    from bioetl.infrastructure.storage.target_classification_migration import (
        _tree_hashes,
    )

    before = {
        name: _tree_hashes(tmp_path / name) for name in ("silver", "gold", "assay")
    }
    destination = tmp_path / "blocked-restoration"
    with pytest.raises(ValueError, match="foreign-key closure"):
        publish_target_fk_restoration(
            silver=tmp_path / "silver",
            gold=tmp_path / "gold",
            assay=tmp_path / "assay",
            config=Path(__file__).resolve().parents[3]
            / "configs/entities/chembl/target.yaml",
            recoveries=(
                TargetRecoveryInput(
                    "CHEMBL2411",
                    "verified_pipeline_output",
                    source.relative_to(tmp_path).as_posix(),
                    source,
                    sha256_file(source),
                    blocked,
                    blocked,
                ),
            ),
            destination=destination,
            workspace=tmp_path,
        )
    decision = destination / "contract-decision.json"
    assert decision.is_file()
    payload = decision.read_bytes()
    assert b"blocked_pending_contract_reconciliation" in payload
    assert b"CHEMBL2411" in payload
    assert b"gold_filter" in payload
    assert not (destination / "gold").exists()
    assert {
        name: _tree_hashes(tmp_path / name) for name in ("silver", "gold", "assay")
    } == before
    assert current_target_ids(read_delta(tmp_path / "gold")) == {"CHEMBL1"}
    with pytest.raises(ValueError, match="foreign-key closure"):
        publish_target_fk_restoration(
            silver=tmp_path / "silver",
            gold=tmp_path / "gold",
            assay=tmp_path / "assay",
            config=Path(__file__).resolve().parents[3]
            / "configs/entities/chembl/target.yaml",
            recoveries=(
                TargetRecoveryInput(
                    "CHEMBL2411",
                    "verified_pipeline_output",
                    source.relative_to(tmp_path).as_posix(),
                    source,
                    sha256_file(source),
                    blocked,
                    blocked,
                ),
            ),
            destination=destination,
            workspace=tmp_path,
        )
    assert decision.read_bytes() == payload


def test_rehearsal_protects_active_destinations_from_overlap(rehearsal):
    from bioetl.composition.bootstrap.cli import metrics

    _, _, _, active, _, _, _ = rehearsal
    with pytest.raises(ValueError, match="overlap active canonical"):
        metrics._protect_active_resources(
            {"config": active / "entities/chembl/target.yaml"}, active
        )
    with pytest.raises(ValueError, match="overlap active canonical"):
        metrics._protect_active_resources(
            {"candidate_composite_config": active / "composites/target.yaml"}, active
        )


@pytest.mark.parametrize("layer", ["silver", "gold"])
def test_rehearsal_refuses_active_composite_storage(rehearsal, monkeypatch, layer):
    from bioetl.composition.bootstrap.cli import metrics
    from bioetl.composition.bootstrap.cli import metrics as target_rehearsal_protection

    _, occurrence, _, active, _, _, _ = rehearsal
    active_settings = Settings(
        _env_file=None, test_mode=True, data_dir=occurrence / "live"
    )
    monkeypatch.setattr(
        target_rehearsal_protection, "get_settings", lambda: active_settings
    )
    table = getattr(active_settings, f"{layer}_path") / "composite/target"
    table.mkdir(parents=True)
    sentinel = table / "sentinel"
    sentinel.write_bytes(b"active composite")
    with pytest.raises(ValueError, match="overlap active canonical"):
        metrics._protect_active_resources(
            {
                "composite_silver": table
                if layer == "silver"
                else occurrence / "isolated-silver",
                "composite_gold": table
                if layer == "gold"
                else occurrence / "isolated-gold",
            },
            active,
        )
    assert sentinel.read_bytes() == b"active composite"


def test_synthetic_v33_binding_is_confined_and_not_runtime_admission(rehearsal):
    from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
        bind_target_synthetic_v33_rehearsal,
    )
    from bioetl.infrastructure.adapters.iuphar import load_profile
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.iuphar_target_class.test_v33_producer_loader import (
        _synthetic_shadow_profile,
    )

    paths, occurrence, copied, active, settings, _, _ = rehearsal
    root, profile_document = _synthetic_shadow_profile(occurrence / "v33-profile")
    profile = root / "p0.json"
    digest = write_fixture_json(profile, profile_document)
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    document["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": profile.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": digest,
    }
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="requires executed.*acceptance"):
        load_profile(profile, digest, require_acceptance=True)
    binding = bind_target_synthetic_v33_rehearsal(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        settings=settings,
        active_configs_root=active,
    )
    assert binding.role == "rehearsal"
    assert binding.qualification == "synthetic"
    assert binding.profile_sha256 == digest
    assert binding.sealed_profile_sha256
    assert binding.sealed_biological_accuracy_accepted == "false"
    assert binding.sealed_live_admitted == "false"
    validate_deployment_binding(paths.checked(), binding)
    with pytest.raises(ValueError, match="restricted to rehearsal"):
        validate_deployment_binding(
            paths.checked(),
            replace(
                binding, role="deployment", rehearsal_root="", approved_workspace=""
            ),
        )


def test_synthetic_v33_binding_refuses_profile_outside_occurrence(rehearsal):
    from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
        bind_target_synthetic_v33_rehearsal,
    )
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.iuphar_target_class.test_v33_producer_loader import (
        _synthetic_shadow_profile,
    )

    paths, occurrence, copied, active, settings, _, _ = rehearsal
    root, profile_document = _synthetic_shadow_profile(paths.workspace / "outside")
    profile = root / "p0.json"
    digest = write_fixture_json(profile, profile_document)
    document = yaml.safe_load(paths.candidate_config.read_bytes())
    document["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": profile.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": digest,
    }
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="profile escapes the rehearsal root"):
        bind_target_synthetic_v33_rehearsal(
            paths,
            rehearsal_root=occurrence,
            configs_root=copied,
            settings=settings,
            active_configs_root=active,
        )


@pytest.mark.skipif(
    sys.platform == "win32", reason="synthetic V33 requires POSIX renames"
)
def test_synthetic_v33_builds_standalone_candidates_without_runtime_admission(
    rehearsal,
):
    from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
        bind_target_synthetic_v33_rehearsal,
    )
    from bioetl.infrastructure.adapters.iuphar import load_profile
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.iuphar_target_class.test_v33_producer_loader import (
        _synthetic_shadow_profile,
    )

    paths, occurrence, copied, active, settings, fields, _ = rehearsal
    initial = _bind(rehearsal)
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
