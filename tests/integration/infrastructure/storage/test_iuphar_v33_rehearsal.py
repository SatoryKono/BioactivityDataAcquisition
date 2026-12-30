"""Four-table synthetic Delta rehearsal through the journaled migration engine."""

from __future__ import annotations

import asyncio
import csv
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pyarrow as pa
import pytest
import yaml
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_bundle import (
    feature_bundle,
)
from bioetl.composition.bootstrap.assembly.target_classification_identity import (
    build_composite_runtime_policy,
)
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    build_composite_candidates,
)
from bioetl.composition.bootstrap.cli import metrics as target_rehearsal_protection
from bioetl.infrastructure.storage import target_synthetic_rehearsal_binding
from bioetl.infrastructure.storage.target_synthetic_rehearsal_binding import (
    bind_target_synthetic_v33_rehearsal,
)
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_run_id,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.profiles.chembl_target_classification import (
    target_v32_normalization_profile,
)
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.storage.delta.schema_ops import delta_schema_to_pyarrow
from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
from bioetl.infrastructure.storage import target_classification_migration as migration
from bioetl.infrastructure.storage.target_candidates import (
    TargetCandidateBuildRequest,
    build_target_candidates,
    freeze_target_inputs,
)
from bioetl.infrastructure.storage.target_classification_migration import (
    _tree_hashes,
    prepare_target_migration,
    promote_target_migration,
    rollback_target_migration,
)
from bioetl.infrastructure.storage.target_composite_candidates import (
    CompositeCandidateRequest,
    freeze_composite_inputs,
)
from bioetl.infrastructure.storage.target_migration_rehearsal import (
    CompositeRehearsalEvidence,
)
from bioetl.infrastructure.storage.target_migration_rehearsal_access import (
    read_synthetic_v33_rehearsal,
)
from bioetl.infrastructure.storage.target_migration_rehearsal_receipt import (
    build_v33_rehearsal_receipt,
)
from bioetl.infrastructure.storage.target_migration_row_ops import scoped_target_hash
from bioetl.infrastructure.storage.target_migration_synthetic import (
    load_synthetic_rehearsal_profile,
)
from iuphar_target_class.stage0.io import sha256_file
from scripts.ops import target_classification_migration as cli
from scripts.ops import target_classification_rehearsal_receipt as receipt_cli
from tests.helpers.iuphar_snapshot import write_fixture_json
from tests.unit.composition.test_target_migration_rehearsal import (
    _bind,
    _build_rehearsal_candidates,
)
from tests.unit.infrastructure.storage.test_target_migration_composite import (
    SOURCE_ANCHORS,
    _rehash,
    _scenario,
)
from tests.unit.iuphar_target_class.test_v33_producer_loader import (
    _synthetic_shadow_profile,
)

pytest_plugins = ("tests.unit.composition.test_target_migration_rehearsal",)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        sys.platform == "win32", reason="synthetic V33 requires secure POSIX renames"
    ),
]
_STARTED = datetime(2026, 11, 23, tzinfo=UTC)


def _four_table_case(case, source_profile="V31"):
    paths, occurrence, copied, active, settings, fields, _ = case
    initial = _bind(case)
    _build_rehearsal_candidates(paths, fields, initial)
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=initial,
        runtime_policy=build_composite_runtime_policy(),
    )
    promote_target_migration(
        paths, deployment=initial, runtime_policy=build_composite_runtime_policy()
    )
    _make_source_history(paths, fields, source_profile)
    if source_profile == "V32":
        config = yaml.safe_load(paths.config.read_bytes())
        config["pipeline"]["target_classification"]["table_contract"] = "3.2.0"
        paths.config.write_text(yaml.safe_dump(config), encoding="utf-8")
    (active / "entities/chembl/target.yaml").write_bytes(paths.config.read_bytes())

    scenario = _scenario(
        occurrence / "composite-source", source=source_profile, checkpoint=True
    )
    paths = replace(
        paths,
        backup=occurrence / "v33-backup",
        composite_silver=scenario.paths["composite_silver"],
        composite_gold=scenario.paths["composite_gold"],
        candidate_composite_silver=occurrence / "new-composite-silver",
        candidate_composite_gold=occurrence / "new-composite-gold",
    )
    for layer in ("silver", "gold"):
        path = getattr(paths, f"composite_{layer}")
        table = DeltaTable(path)
        rows = read_delta_records(table)[: 2 if layer == "silver" else 1]
        for index, row in enumerate(rows):
            row["target_class_profile_sha256"] = initial.profile_sha256
            if layer == "silver":
                row["chembl.target.taxonomy_id"] = "9606"
                row["uniprot.protein.accession"] = "P12345" if index == 0 else "P99999"
                row["chembl.target.target_type"] = " SINGLE PROTEIN "
                features = feature_bundle(row, {})
                row["target_classification_completeness"] = features["completeness"]
                row["target_classification_absent_features"] = json.dumps(
                    list(features["absent"]), separators=(",", ":")
                )
        schema = delta_schema_to_pyarrow(table.schema())
        if layer == "silver":
            _rehash(rows)
            schema = pa.schema(
                [
                    *schema,
                    *(
                        pa.field(name, pa.string())
                        for name in (
                            "chembl.target.taxonomy_id",
                            "uniprot.protein.accession",
                            "chembl.target.target_type",
                        )
                    ),
                ]
            )
        write_deltalake(
            path,
            pa.Table.from_pylist(rows, schema=schema),
            mode="overwrite",
            schema_mode="merge",
        )

    root, profile_document = _synthetic_shadow_profile(occurrence / "v33-profile")
    profile_path = root / "p0.json"
    digest = write_fixture_json(profile_path, profile_document)
    document = yaml.safe_load(paths.config.read_bytes())
    document["pipeline"]["target_classification"] = {
        "mode": "enrich",
        "table_contract": "3.3.0",
        "snapshot_manifest": profile_path.relative_to(paths.workspace).as_posix(),
        "snapshot_manifest_sha256": digest,
    }
    paths.candidate_config.write_text(yaml.safe_dump(document), encoding="utf-8")
    binding = bind_target_synthetic_v33_rehearsal(
        paths,
        rehearsal_root=occurrence,
        configs_root=copied,
        settings=settings,
        active_configs_root=active,
    )
    manifest = occurrence / "v33-inputs.json"
    freeze_target_inputs(
        paths,
        legacy_include_fields=fields,
        output=manifest,
        source_profile=source_profile,
        deployment=binding,
    )
    output = occurrence / "standalone-build"
    build_target_candidates(
        TargetCandidateBuildRequest(
            paths,
            manifest,
            sha256_file(manifest),
            output,
            fields,
            "standalone-v33",
            _STARTED.isoformat(),
            binding,
            source_profile=source_profile,
        )
    )
    checked = paths.checked(allow_composite=True)
    profile = load_synthetic_rehearsal_profile(checked, paths.workspace, binding)
    run_id = "composite-v33"
    silver = read_delta_records(DeltaTable(paths.composite_silver))
    oracle = _expected_fixture_classifications(profile.profile_sha256)
    _check_fixture_oracle_sources(root, silver, oracle)
    anchors = {
        str(row["entity_id"]): SOURCE_ANCHORS[str(row["entity_id"])] for row in silver
    }
    evidence_dir = occurrence / "composite-evidence"
    request = CompositeCandidateRequest(
        paths=checked,
        workspace=paths.workspace,
        rehearsal_root=occurrence,
        evidence_dir=evidence_dir,
        frozen_inputs=freeze_composite_inputs(checked),
        source_profile=source_profile,
        source_profile_sha256=initial.profile_sha256,
        profile=profile,
        classification_oracle=oracle,
        source_anchor_oracle=anchors,
        run_id=run_id,
        attempt_id="attempt-1",
        started_at=_STARTED,
    )
    asyncio.run(build_composite_candidates(request))
    composite_manifest = (
        evidence_dir / composite_classification_run_id(run_id) / "manifest.json"
    )
    standalone_manifest = output / "build-manifest.json"
    evidence = CompositeRehearsalEvidence(
        manifest,
        sha256_file(manifest),
        standalone_manifest,
        sha256_file(standalone_manifest),
        composite_manifest,
        sha256_file(composite_manifest),
        "attempt-1",
        oracle,
        anchors,
    )
    return paths, fields, binding, evidence


def _check_fixture_oracle_sources(root, silver, oracle):
    """Cross-check bounded expectations against raw fixture bytes, not output rows."""
    with (root / "sources/acquisition/official-fixture.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        assert next(stream).startswith("# GtoPdb Version:")
        raw = list(csv.DictReader(stream))
    assert len(raw) == 1
    assert {name: raw[0][name] for name in ("Type", "Target id", "Family id")} == {
        "Type": "gpcr",
        "Target id": "1",
        "Family id": "1",
    }
    accessions = {row["entity_id"]: row["uniprot.protein.accession"] for row in silver}
    assert accessions == {"entity:1": "P12345", "entity:2": "P99999"}
    assert raw[0]["Human SwissProt"] == accessions["entity:1"]
    assert accessions["entity:2"] != raw[0]["Human SwissProt"]
    review = json.loads((root / "extended-review.json").read_bytes())
    membership = review["memberships"]
    assert len(membership) == 1
    assert {key: membership[0][key] for key in ("target_id", "family_id", "taxon")} == {
        "target_id": "1",
        "family_id": "1",
        "taxon": "9606",
    }
    assert {
        key: oracle["entity:1"][key]
        for key in ("iuphar_match_status", "iuphar_target_id", "iuphar_family_id")
    } == {
        "iuphar_match_status": "matched",
        "iuphar_target_id": "1",
        "iuphar_family_id": "1",
    }
    assert oracle["entity:2"]["iuphar_match_status"] == "not_found"
    assert oracle["entity:2"]["iuphar_target_id"] is None


def _expected_fixture_classifications(profile_sha256):
    """Hand-specified expectations for the two synthetic reference targets."""
    fields = target_classification_fields_for_version("3.3.0")

    def compact(value):
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    matched = dict.fromkeys(fields)
    matched.update(
        iuphar_target_id="1",
        iuphar_class="Receptor",
        iuphar_match_status="matched",
        iuphar_annotation_status="partial",
        effective_class="Receptor",
        effective_source="iuphar_normalized",
        decision_status="resolved",
        target_class_profile_sha256=profile_sha256,
        iuphar_source_completeness="family_only",
        iuphar_family_ids=compact(["1"]),
        iuphar_subclasses=compact(["G protein-coupled receptors"]),
        iuphar_family_paths=compact(
            [{"family_id": "1", "root_to_leaf": ["688", "694", "1"]}]
        ),
        local_status="not_supported",
        local_subclasses="[]",
        local_rule_ids="[]",
        effective_subclasses=compact(["G protein-coupled receptors"]),
        conflict_codes=compact(["partial_annotation"]),
        classification_evidence_refs=compact(
            {
                "local_evidence_ids": [],
                "match_evidence_ids": [
                    "composite.target:CHEMBL1/iuphar_mapping/1/0004",
                    "composite.target:CHEMBL1/iuphar_raw/1/0003",
                    "composite.target:CHEMBL1/match/1/0001",
                    "composite.target:CHEMBL1/match/primary_uniprot/0002",
                ],
            }
        ),
        iuphar_family_name="synthetic family",
        iuphar_family_id="1",
    )
    unmatched = dict.fromkeys(fields)
    unmatched.update(
        iuphar_match_status="not_found",
        effective_source="none",
        decision_status="unresolved",
        target_class_profile_sha256=profile_sha256,
        iuphar_source_completeness="unannotated",
        iuphar_family_ids="[]",
        iuphar_subclasses="[]",
        iuphar_family_paths="[]",
        local_status="not_supported",
        local_subclasses="[]",
        local_rule_ids="[]",
        effective_subclasses="[]",
        conflict_codes="[]",
        classification_evidence_refs=compact(
            {
                "local_evidence_ids": [],
                "match_evidence_ids": [
                    "composite.target:CHEMBL2/match/primary_uniprot/0001"
                ],
            }
        ),
    )
    return {"entity:1": matched, "entity:2": unmatched}


def _make_source_history(paths, fields, source_profile):
    """Construct V31/V32 sources including a closed Gold SCD row."""
    detail = (
        tuple(
            sorted(
                set(target_classification_fields_for_version("3.2.0"))
                - set(target_classification_fields_for_version("3.1.0"))
            )
        )
        if source_profile == "V32"
        else ()
    )
    for layer in ("silver", "gold"):
        path = getattr(paths, layer)
        table = DeltaTable(path)
        rows = read_delta_records(table)
        schema = delta_schema_to_pyarrow(table.schema())
        for row in rows:
            row.update(dict.fromkeys(detail))
            if detail:
                row["content_hash"] = scoped_target_hash(
                    row,
                    (*fields, *target_classification_fields_for_version("3.2.0")),
                    target_v32_normalization_profile(),
                )
        new_fields = [pa.field(name, pa.string()) for name in detail]
        if layer == "gold":
            original = rows[0]
            rows = [
                {
                    **original,
                    "_valid_from": "2026-01-01T00:00:00Z",
                    "_valid_to": "2026-06-01T00:00:00Z",
                    "_is_current": False,
                    "_version": 1,
                },
                {
                    **original,
                    "_valid_from": "2026-06-01T00:00:00Z",
                    "_valid_to": None,
                    "_is_current": True,
                    "_version": 2,
                },
            ]
            new_fields.extend(
                (
                    pa.field("_valid_from", pa.string()),
                    pa.field("_valid_to", pa.string()),
                    pa.field("_is_current", pa.bool_()),
                    pa.field("_version", pa.int64()),
                )
            )
        if new_fields:
            write_deltalake(
                path,
                pa.Table.from_pylist(rows, schema=pa.schema([*schema, *new_fields])),
                mode="overwrite",
                schema_mode="merge",
            )


def _bind_receipt_workspace(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Bind the real receipt digest to the same synthetic workspace as the spec."""
    source = workspace / "src/example.py"
    for relative in (
        "src/example.py",
        "tests/test_example.py",
        "scripts/ops/example.py",
        "scripts/__init__.py",
        "scripts/engineering/__init__.py",
        "scripts/engineering/common/__init__.py",
        "scripts/engineering/common/repo_paths.py",
        "pyproject.toml",
        "uv.lock",
    ):
        path = workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(b"# synthetic rehearsal\n")
    monkeypatch.setattr(receipt_cli, "_REPO", workspace)
    # The default argument captured the host checkout at import time.
    monkeypatch.setattr(
        receipt_cli, "code_digest", partial(receipt_cli.code_digest, repo=workspace)
    )
    return source


@pytest.mark.parametrize("source_profile", ["V31", "V32"])
def test_four_tables_promote_and_restore_exact_bytes(
    rehearsal, source_profile, monkeypatch
):
    paths, fields, binding, evidence = _four_table_case(rehearsal, source_profile)
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    before = {name: _tree_hashes(getattr(paths, name)) for name in names}
    candidates = {
        name: _tree_hashes(getattr(paths, f"candidate_{name}")) for name in names
    }
    old_closed = next(
        row
        for row in read_delta_records(DeltaTable(paths.gold))
        if not row["_is_current"]
    )
    new_closed = next(
        row
        for row in read_delta_records(DeltaTable(paths.candidate_gold))
        if not row["_is_current"]
    )
    assert all(new_closed[name] == value for name, value in old_closed.items())
    assert all(new_closed[name] is None for name in set(new_closed) - set(old_closed))
    state = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile=source_profile,
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    assert state["phase"] == "prepared"
    assert set(state["table_versions"]) == {
        "silver",
        "gold",
        "composite_silver",
        "composite_gold",
        "assay",
    }
    with read_synthetic_v33_rehearsal(paths, deployment=binding) as visible:
        assert {name: _tree_hashes(path) for name, path in visible.items()} == before
    promoted = promote_target_migration(
        paths,
        deployment=binding,
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    assert promoted["phase"] == "promoted"
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == candidates
    with read_synthetic_v33_rehearsal(paths, deployment=binding) as visible:
        assert {
            name: _tree_hashes(path) for name, path in visible.items()
        } == candidates
    restored = rollback_target_migration(paths, deployment=binding)
    assert restored["phase"] == "rolled_back"
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == before
    with read_synthetic_v33_rehearsal(paths, deployment=binding) as visible:
        assert {name: _tree_hashes(path) for name, path in visible.items()} == before
    spec = Path(binding.rehearsal_root) / "receipt-spec.json"
    receipt = spec.with_name("rehearsal-receipt.json")
    spec.write_text(
        json.dumps(
            {"paths": asdict(paths), "deployment": binding.document()}, default=str
        )
    )
    common = ["--spec", str(spec), "--receipt", str(receipt)]
    with pytest.raises(ValueError, match="receipt spec escapes the approved workspace"):
        receipt_cli.main(["write", *common])
    assert not receipt.exists()
    source = _bind_receipt_workspace(paths.workspace, monkeypatch)
    active = rehearsal[3]
    monkeypatch.setattr(receipt_cli, "resolve_configs_root", lambda: active)
    active_settings = Settings(_env_file=None, data_dir=paths.workspace / "active-data")
    monkeypatch.setattr(
        target_rehearsal_protection, "get_settings", lambda: active_settings
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            target_rehearsal_protection,
            "get_settings",
            lambda: Settings(_env_file=None, data_dir=spec.parent / "active-data"),
        )
        with pytest.raises(ValueError, match="overlap active canonical"):
            receipt_cli.main(["write", *common])
    assert not receipt.exists()
    assert receipt_cli.main(["write", *common]) == 0
    document = json.loads(receipt.read_bytes())
    assert document["source_profile"] == source_profile
    assert document["qualification"] == "synthetic_not_admitted"
    sealed = document["sealed_profile"]
    assert sealed["profile_sha256"] == binding.sealed_profile_sha256
    assert sealed["acceptance_sha256"] == binding.sealed_acceptance_sha256
    assert sealed["biological_accuracy_accepted"] is False
    assert sealed["live_admitted"] is False
    assert sealed["scope_id"] == binding.sealed_scope_id
    assert set(document["table_versions"]) == set(names) - {"config"}
    assert receipt_cli.main(["verify", *common]) == 0
    with pytest.raises(ValueError, match="already exists"):
        receipt_cli.main(["write", *common])
    original_source = source.read_bytes()
    try:
        source.write_bytes(original_source + b"# changed\n")
        with pytest.raises(ValueError, match="receipt differs from physical evidence"):
            receipt_cli.main(["verify", *common])
    finally:
        source.write_bytes(original_source)
    old_log = next((paths.backup / "failed-gold" / "_delta_log").glob("*.json"))
    original = old_log.read_bytes()
    try:
        old_log.write_bytes(original + b" ")
        with pytest.raises(ValueError, match="resource bytes"):
            receipt_cli.main(["verify", *common])
    finally:
        old_log.write_bytes(original)
    assert receipt_cli.main(["verify", *common]) == 0


@pytest.mark.parametrize("interrupted", [False, True])
def test_cli_recovers_original_binding_and_missing_profile(
    rehearsal, monkeypatch, interrupted
):
    """The public CLI restores after promotion or an interrupted config rename."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    _, occurrence, _, active, isolated, _, _ = rehearsal
    settings = Settings(_env_file=None, data_dir=paths.workspace / "active-data")
    monkeypatch.setattr(cli, "resolve_configs_root", lambda: active)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(target_rehearsal_protection, "get_settings", lambda: settings)
    monkeypatch.setattr(
        target_synthetic_rehearsal_binding, "get_settings", lambda: settings
    )
    plan = occurrence / "v33-plan.json"
    plan.write_text(
        json.dumps(
            {
                "paths": {
                    key: value
                    for key, value in asdict(paths).items()
                    if value is not None
                },
                "source_profile": "V31",
                "destination_profile": "V33",
                "legacy_include_fields": fields,
                "deployment": binding.document(),
                "rehearsal_data_dir": isolated.data_dir,
                "rehearsal_evidence": asdict(evidence),
            },
            default=str,
        ),
        encoding="utf-8",
    )
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    before = {name: _tree_hashes(getattr(paths, name)) for name in names}
    candidate_config = yaml.safe_load(paths.candidate_config.read_bytes())
    profile = (
        paths.workspace
        / candidate_config["pipeline"]["target_classification"]["snapshot_manifest"]
    )
    common = ["--synthetic-rehearsal", "--plan", str(plan)]
    assert cli.main(["prepare", *common]) == 0

    class SimulatedCrash(BaseException):
        pass

    if interrupted:
        rename = migration._rename_no_replace
        calls = 0

        def crash_after_old_config(source, destination):
            nonlocal calls
            rename(source, destination)
            calls += 1
            if calls == 9:
                raise SimulatedCrash

        with monkeypatch.context() as patch:
            patch.setattr(migration, "_rename_no_replace", crash_after_old_config)
            with pytest.raises(SimulatedCrash):
                cli.main(["promote", *common])
        assert not paths.config.exists()
    else:
        assert cli.main(["promote", *common]) == 0

    original_config = occurrence / "v33-backup" / "copy-config"
    assert sha256_file(original_config) == binding.original_config_sha256
    if interrupted:
        # The renamed original is sufficient even if its extra backup was lost.
        original_config.unlink()
    else:
        # Two surviving originals must agree before recovery can touch tables.
        original_bytes = original_config.read_bytes()
        original_config.write_bytes(original_bytes + b"\n# altered\n")
        with pytest.raises(ValueError, match="independently identify original"):
            cli.main(["rollback", *common])
        original_config.write_bytes(original_bytes)
        # Recover the activated YAML from its independently pinned dependency copy.
        paths.config.unlink()
    canonical = active / "entities/chembl/target.yaml"
    canonical.write_bytes(canonical.read_bytes() + b"\n# operator annotation\n")
    (paths.workspace / binding.sealed_profile_path).with_name("meta.json").unlink()
    profile_bytes = profile.read_bytes()
    profile.unlink()
    assert cli.main(["rollback", *common]) == 0
    assert profile.read_bytes() == profile_bytes
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == before


def test_rehearsal_reader_refuses_interrupted_cutover(rehearsal, monkeypatch):
    """Participating readers never enter while a bundle is being switched."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    before = {name: _tree_hashes(getattr(paths, name)) for name in names}
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )

    def independent_reader():
        source = """
import errno, json, sys
from pathlib import Path
from bioetl.infrastructure.storage.target_classification_migration_bundle import TargetMigrationPaths
from bioetl.infrastructure.storage.target_deployment_binding import TargetDeploymentBinding
from bioetl.infrastructure.storage.target_migration_rehearsal_access import read_synthetic_v33_rehearsal
spec = json.load(sys.stdin)
paths = TargetMigrationPaths(**{k: Path(v) if v is not None else None for k, v in spec['paths'].items()})
binding = TargetDeploymentBinding(**spec['binding'])
try:
    with read_synthetic_v33_rehearsal(paths, deployment=binding):
        print('readable')
except OSError as exc:
    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
        raise
    print('locked')
except ValueError as exc:
    if 'recovery required' not in str(exc):
        raise
    print('recovery required')
"""
        result = subprocess.run(
            [sys.executable, "-c", source],
            input=json.dumps(
                {"paths": asdict(paths), "binding": binding.document()}, default=str
            ),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        return result.stdout.strip()

    assert independent_reader() == "readable"
    with read_synthetic_v33_rehearsal(paths, deployment=binding):
        assert independent_reader() == "locked"
        with pytest.raises(OSError):
            promote_target_migration(
                paths,
                deployment=binding,
                rehearsal_evidence=evidence,
                runtime_policy=build_composite_runtime_policy(),
            )

    class SimulatedCrash(BaseException):
        pass

    original_rename = migration._rename_no_replace
    count = 0

    def interrupt(source, destination):
        nonlocal count
        original_rename(source, destination)
        count += 1
        if count == 2:
            assert independent_reader() == "locked"
            raise SimulatedCrash

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_rename_no_replace", interrupt)
        with pytest.raises(SimulatedCrash):
            promote_target_migration(
                paths,
                deployment=binding,
                rehearsal_evidence=evidence,
                runtime_policy=build_composite_runtime_policy(),
            )

    with pytest.raises(ValueError, match="recovery required"):
        with read_synthetic_v33_rehearsal(paths, deployment=binding):
            pytest.fail("reader entered an interrupted bundle")
    assert independent_reader() == "recovery required"
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )
    with read_synthetic_v33_rehearsal(paths, deployment=binding) as visible:
        assert {name: _tree_hashes(path) for name, path in visible.items()} == before
    assert independent_reader() == "readable"


@pytest.mark.timeout(600)
def test_four_table_crashes_restore_and_replay(rehearsal, monkeypatch):
    """Exercise all rename and journal boundaries before replaying the cutover."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    before = {name: _tree_hashes(getattr(paths, name)) for name in names}
    before_assay = _tree_hashes(paths.assay)
    candidates = {
        name: _tree_hashes(getattr(paths, f"candidate_{name}")) for name in names
    }

    class SimulatedCrash(BaseException):
        pass

    boundaries = [
        ("_rename_no_replace", index) for index in range(1, 2 * len(names) + 1)
    ] + [("_save", index) for index in range(1, 2 * len(names) + 3)]
    for operation, boundary in boundaries:
        original_operation = getattr(migration, operation)
        paths = replace(
            paths, backup=paths.backup.parent / f"crash-{operation}-{boundary}"
        )
        prepare_target_migration(
            paths,
            legacy_include_fields=fields,
            deployment=binding,
            source_profile="V31",
            destination_profile="V33",
            rehearsal_evidence=evidence,
            runtime_policy=build_composite_runtime_policy(),
        )
        count = 0

        def crash_at_boundary(
            *args, _boundary=boundary, _original=original_operation, **kwargs
        ):
            nonlocal count
            count += 1
            if count == _boundary:
                raise SimulatedCrash
            _original(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(migration, operation, crash_at_boundary)
            with pytest.raises(SimulatedCrash):
                promote_target_migration(
                    paths,
                    deployment=binding,
                    rehearsal_evidence=evidence,
                    runtime_policy=build_composite_runtime_policy(),
                )

        journal = json.loads((paths.backup / "journal.json").read_bytes())
        if journal["phase"] != "prepared":
            restored = rollback_target_migration(paths, deployment=binding)
            assert restored["phase"] == "rolled_back", (operation, boundary)
        assert {name: _tree_hashes(getattr(paths, name)) for name in names} == before
        assert _tree_hashes(paths.assay) == before_assay
        for name in names:
            candidate = getattr(paths, f"candidate_{name}")
            if not candidate.exists():
                displaced = paths.backup / f"failed-{name}"
                if name == "config":
                    shutil.copyfile(displaced, candidate)
                else:
                    shutil.copytree(displaced, candidate)
            assert _tree_hashes(candidate) == candidates[name]

    paths = replace(paths, backup=paths.backup.parent / "replayed")
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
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
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == candidates
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == before


def test_rollback_refuses_journal_with_forged_unmoved_config(rehearsal):
    """A modified journal cannot declare the active V33 config an old config."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    promote_target_migration(
        paths,
        deployment=binding,
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    promoted = {name: _tree_hashes(getattr(paths, name)) for name in names}
    journal_path = paths.backup / "journal.json"
    journal = json.loads(journal_path.read_bytes())
    journal["phase"] = "promoting"
    journal["moved"] = list(names[:-1])
    journal["activated"] = list(names[:-1])
    journal["original_hashes"]["config"] = journal["candidate_hashes"]["config"]
    journal_path.write_text(json.dumps(journal), encoding="utf-8")

    with pytest.raises(ValueError, match="independent binding"):
        rollback_target_migration(paths, deployment=binding)
    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == promoted


def test_promote_failure_restores_candidate_dependency_and_can_retry(
    rehearsal, monkeypatch
):
    """An I/O failure after the config rename must not publish incomplete recovery."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    before = {name: _tree_hashes(getattr(paths, name)) for name in names}
    candidate_config = paths.candidate_config.read_bytes()
    prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    rename = migration._rename_no_replace
    calls = 0

    def fail_after_candidate_config(source, destination):
        nonlocal calls
        rename(source, destination)
        calls += 1
        if calls == 2 * len(names):
            raise OSError("injected failure after candidate config rename")

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_rename_no_replace", fail_after_candidate_config)
        with pytest.raises(OSError, match="injected failure"):
            promote_target_migration(
                paths,
                deployment=binding,
                rehearsal_evidence=evidence,
                runtime_policy=build_composite_runtime_policy(),
            )

    assert {name: _tree_hashes(getattr(paths, name)) for name in names} == before
    assert paths.candidate_config.read_bytes() == candidate_config
    assert (
        rollback_target_migration(paths, deployment=binding)["phase"] == "rolled_back"
    )


def test_lock_refuses_replaced_parent_without_writing_active_data(
    tmp_path, monkeypatch
):
    """Revalidate directory ancestry when opening a previously checked lock root."""
    monkeypatch.setattr(migration, "assert_no_managed_writers", lambda: None)
    active = tmp_path / "active"
    active.mkdir()
    reported_root = tmp_path / "reports" / "local"
    reported_root.parent.mkdir()
    reported_root.symlink_to(active, target_is_directory=True)
    with pytest.raises(OSError):
        with migration._lock(reported_root):
            pytest.fail("lock entered an active directory through a symlink")
    assert not (active / ".bioetl-target-migration.lock").exists()


def test_receipt_does_not_attest_journal_events_without_independent_witness(rehearsal):
    """A coherent mutable journal is a state claim, not proof of event execution."""
    paths, fields, binding, evidence = _four_table_case(rehearsal)
    state = prepare_target_migration(
        paths,
        legacy_include_fields=fields,
        deployment=binding,
        source_profile="V31",
        destination_profile="V33",
        rehearsal_evidence=evidence,
        runtime_policy=build_composite_runtime_policy(),
    )
    names = ("silver", "gold", "composite_silver", "composite_gold", "config")
    for name in names:
        source = getattr(paths, f"candidate_{name}")
        target = paths.backup / f"failed-{name}"
        if name == "config":
            shutil.copyfile(source, target)
        else:
            shutil.copytree(source, target)
    state["phase"] = "rolled_back"
    state["moved"] = list(names)
    state["activated"] = list(names)
    state["restored"] = list(reversed(names))
    (paths.backup / "journal.json").write_text(json.dumps(state), encoding="utf-8")

    receipt = build_v33_rehearsal_receipt(
        paths, deployment=binding, code_sha256="a" * 64
    )
    assert receipt["status"] == "restored_bundle_verified"
    assert any("journal" in limitation for limitation in receipt["limitations"])
