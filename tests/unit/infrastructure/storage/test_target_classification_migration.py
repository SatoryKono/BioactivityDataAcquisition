"""Target migration preserves paired directories through partial failures."""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
from dataclasses import replace
import shutil
import subprocess
import sys

import pyarrow as pa
import pytest
import yaml
from deltalake import DeltaTable, write_deltalake

from bioetl.domain.behavior.identity_service import EntityIdentityGenerator
from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_FIELDS
from bioetl.infrastructure.adapters.iuphar import _raw_candidate_qualification
from bioetl.infrastructure.adapters.iuphar._extended_qualification import (
    load_isolated_extended_qualification,
)
from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    render_raw_candidate,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    KERNEL_EXTENDED_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    export_canonical_cohort,
)
from bioetl.infrastructure.storage import target_classification_migration as migration
from bioetl.infrastructure.storage.target_candidate_qualification import (
    CandidateQualificationInput,
)
from bioetl.infrastructure.storage.target_migration_validation import (
    compare_target_rows,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline_io import (
    read_bioetl_target_kernel_csv_v2,
    write_isolated_candidate_qualification,
)
from iuphar_target_class.reference_catalog import Limits
from iuphar_target_class.stage0.io import (
    canonical_csv_bytes,
    canonical_json_bytes,
    sha256_bytes,
)
from iuphar_target_class.stage0.v2 import (
    Stage0MaterialV2,
    Stage0V2Request,
    publish_stage0_v2,
)
from scripts.ops.generate_iuphar_extended_candidate import HEADERS, build, encoded
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle, write_fixture_json

pytestmark = pytest.mark.unit


@pytest.fixture
def offline_candidate(paths):
    output, _ = synthetic_snapshot_bundle(paths.workspace / "offline")

    def reference(path):
        return {"path": path.name, "sha256": migration.sha256_file(path)}

    files = []
    for name in (
        "reviewed.json",
        "policy.json",
        "_IUPHAR_target.csv",
        "_IUPHAR_family.csv",
    ):
        file = output / name
        file.write_bytes(name.encode())
        files.append(file)
    snapshot = output / "extended.json"
    write_fixture_json(
        snapshot,
        {
            "artifact": "bioetl_iuphar_extended_snapshot_candidate",
            "schema_version": 1,
            "format": "gtopdb_extended_candidate_v1",
            "base_snapshot": reference(output / "snapshot.json"),
            "reviewed_inputs": reference(files[0]),
            "admission_policy": reference(files[1]),
            "supplemental_csvs": {file.name: reference(file) for file in files[2:]},
            "normalization_sha256": "0" * 64,
        },
    )
    profile = output / "extended-profile.json"
    write_fixture_json(
        profile,
        {
            "artifact": "bioetl_iuphar_extended_candidate_profile",
            "schema_version": 1,
            "snapshot": reference(snapshot),
            "acceptance": None,
        },
    )
    return profile, migration.sha256_file(profile), files[1]


@pytest.fixture
def paths(tmp_path, monkeypatch):
    names = ("silver", "gold", "assay", "candidate_silver", "candidate_gold")
    for name in names:
        folder = tmp_path / name
        (folder / "_delta_log").mkdir(parents=True)
        (folder / "_delta_log/000.json").write_text(name)
        (folder / "part.parquet").write_bytes(name.encode())
    for name in ("config", "candidate_config"):
        (tmp_path / (name + ".yaml")).write_text(
            yaml.safe_dump(
                {
                    "fixture": name,
                    "pipeline": {"target_classification": {"mode": "off"}},
                }
            )
        )
    monkeypatch.setattr(migration, "assert_no_managed_writers", lambda: None)
    # These tests isolate filesystem recovery; actual deployment policy has
    # independent loader/resolver regressions.
    monkeypatch.setattr(migration, "validate_deployment_binding", lambda *_: None)
    monkeypatch.setattr(
        migration,
        "validate_target_candidate",
        lambda *_, **__: {"synthetic_test": True},
    )
    return migration.TargetMigrationPaths(
        tmp_path,
        tmp_path / "silver",
        tmp_path / "gold",
        tmp_path / "assay",
        tmp_path / "config.yaml",
        tmp_path / "candidate_silver",
        tmp_path / "candidate_gold",
        tmp_path / "candidate_config.yaml",
        tmp_path / "backup",
    )


def test_live_v32_promotion_is_refused_before_the_tables_move(paths):
    document = yaml.safe_load(paths.candidate_config.read_text())
    document["pipeline"]["target_classification"]["table_contract"] = "3.2.0"
    paths.candidate_config.write_text(yaml.safe_dump(document))
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    with pytest.raises(ValueError, match="live target promotion is refused"):
        migration.promote_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"


def test_promote_and_rollback_restore_physical_logs_data_and_config(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    assert (paths.backup / "copy-silver/_delta_log/000.json").read_text() == "silver"
    migration.promote_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"candidate_silver"
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "candidate_config"
    migration.rollback_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    assert (paths.gold / "_delta_log/000.json").read_text() == "gold"
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "config"
    assert (paths.backup / "failed-silver/part.parquet").exists()


def test_offline_candidate_closure_is_backed_up_and_restored(paths, offline_candidate):
    profile, digest, policy = offline_candidate
    state = migration.prepare_target_migration(
        paths, legacy_include_fields=("target_id",), offline_candidate=(profile, digest)
    )
    relative = policy.relative_to(paths.workspace).as_posix()
    original = policy.read_bytes()
    assert state["dependencies"][relative] == migration.sha256_file(policy)
    assert (paths.backup / "dependencies" / relative).read_bytes() == original
    assert json.loads(profile.read_bytes())["acceptance"] is None
    migration.promote_target_migration(paths)
    policy.unlink()
    migration.rollback_target_migration(paths)
    assert policy.read_bytes() == original


def test_literal_candidate_sources_are_pinned_and_preserved(paths):
    source_root = Path(__file__).resolve().parents[4] / "configs/reference/iuphar"
    relative_files = (
        "extended-v1/candidate-profile.json",
        "extended-v1/snapshot.json",
        "2026.3.1/sources/reviewed/_IUPHAR_target.csv",
        "2026.3.1/sources/reviewed/_IUPHAR_family.csv",
    )
    root = paths.workspace / "iuphar"
    for name in relative_files:
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_root / name, destination)
    profile = root / relative_files[0]
    state = migration.prepare_target_migration(
        paths,
        legacy_include_fields=("target_id",),
        offline_candidate=(profile, migration.sha256_file(profile)),
    )
    for name in relative_files:
        file = root / name
        relative = file.relative_to(paths.workspace).as_posix()
        assert state["dependencies"][relative] == migration.sha256_file(file)
        assert (
            paths.backup / "dependencies" / relative
        ).read_bytes() == file.read_bytes()
    (root / relative_files[-1]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="digest mismatch"):
        migration.promote_target_migration(paths)


@pytest.fixture
def qualification_candidate_sources(paths, monkeypatch, include_raw):
    """Build the Silver row and reviewed/raw candidate profiles for replay."""
    from bioetl.infrastructure.storage import (
        target_classification_migration_ops as migration_ops,
    )

    binding_calls = []
    verify_binding = migration_ops.verify_qualification_silver_binding

    def checked_binding(*args):
        binding_calls.append(args[1])
        return verify_binding(*args)

    monkeypatch.setattr(
        migration_ops, "verify_qualification_silver_binding", checked_binding
    )
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "pref_name": "Target",
        "organism": "Homo sapiens",
        "component_accessions": ["P00533" if include_raw else "P12345"],
        "target_gene_synonyms": ["GENE1"],
    }
    silver_row = {
        **business,
        "entity_id": "technical",
        "content_hash": "hash",
        "_run_id": "run",
        **dict.fromkeys(TARGET_CLASSIFICATION_FIELDS, "old-output"),
        "iuphar_target_id": "3",
    }
    shutil.rmtree(paths.silver)
    write_deltalake(str(paths.silver), pa.Table.from_pylist([silver_row]))
    root = paths.workspace / "iuphar"
    source = root / "2026.3.1/sources/reviewed"
    source.mkdir(parents=True)
    for name, headers in HEADERS.items():
        with (source / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=headers)
            writer.writeheader()
            writer.writerow(
                {
                    "family_id": "0320" if include_raw else "01",
                    "family_name": "Family",
                    "target_id": "1797" if include_raw else "3",
                    "type": "literal type",
                    "Type_name": "distinct name",
                    "type_index": "3-02",
                }
            )
            if include_raw and name == "_IUPHAR_target.csv":
                writer.writerow(
                    {
                        "family_id": "0320",
                        "family_name": "Family",
                        "target_id": "999999",
                        "type": "literal type",
                        "Type_name": "distinct name",
                        "type_index": "3-02",
                    }
                )
    snapshot, profile = build(source)
    candidate_dir = root / "extended-v1"
    candidate_dir.mkdir()
    (candidate_dir / "snapshot.json").write_bytes(encoded(snapshot))
    profile_path = candidate_dir / "candidate-profile.json"
    profile_path.write_bytes(encoded(profile))
    limits = Limits(100, 10)
    pin = migration.sha256_file(profile_path)
    raw_profile = None
    raw_pin = None
    raw_source = None
    if include_raw:
        raw_source = root / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
        raw_source.parent.mkdir(parents=True)
        original = (
            Path(__file__).resolve().parents[4]
            / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
        )
        with original.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream)
            version, headers = next(reader), next(reader)
            target_index = headers.index("Target id")
            egfr = next(row for row in reader if row[target_index] == "1797")
        with raw_source.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerows((version, headers, egfr))
        monkeypatch.setattr(
            _raw_candidate_qualification,
            "RAW_SHA256",
            migration.sha256_file(raw_source),
        )
        raw_directory = root / f"raw-species-v{include_raw}"
        raw_directory.mkdir()
        raw_bytes, raw_snapshot = render_raw_candidate(
            raw_source, limits=limits, version=include_raw
        )
        raw_profile = raw_directory / "candidate-profile.json"
        raw_profile.write_bytes(raw_bytes)
        (raw_directory / "snapshot.json").write_bytes(raw_snapshot)
        raw_pin = migration.sha256_file(raw_profile)
    return (
        binding_calls,
        business,
        silver_row,
        root,
        profile_path,
        pin,
        limits,
        raw_profile,
        raw_pin,
        raw_source,
    )


@pytest.fixture
def saved_candidate_qualification(paths, include_raw, qualification_candidate_sources):
    """Freeze the cohort and persist the candidate qualification to replay."""
    (
        binding_calls,
        business,
        silver_row,
        root,
        profile_path,
        pin,
        limits,
        raw_profile,
        raw_pin,
        raw_source,
    ) = qualification_candidate_sources
    qualification = load_isolated_extended_qualification(
        profile_path,
        pin,
        usage="isolated_qualification",
        limits=limits,
        raw_profile=raw_profile,
        raw_profile_sha256=raw_pin,
    )
    provenance = RunProvenance(
        qualification.snapshot.snapshot_id,
        "normalization",
        "rules",
        "3.1.0",
        "2026-01-01",
        "2026-01-01",
    )
    normalized = root / "normalized.arrow"
    table = pa.Table.from_pylist([business])
    with pa.OSFile(str(normalized), "wb") as stream:
        with pa.ipc.new_stream(stream, table.schema) as writer:
            writer.write_table(table)
    export = CohortExportRequest(
        source_path=normalized,
        source_sha256=migration.sha256_file(normalized),
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="test",
        environment="test",
        input_contract_version=KERNEL_EXTENDED_V1,
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    conversion = export_canonical_cohort(export, output_dir=root / "conversion")
    cohort = conversion.canonical_path
    canonical = cohort.read_bytes()
    cohort_source = cohort.relative_to(paths.workspace).as_posix()
    ledger_source = conversion.conversion_ledger_path.relative_to(
        paths.workspace
    ).as_posix()
    stage = publish_stage0_v2(
        Stage0V2Request(
            "synthetic-cohort",
            "test",
            "test",
            (
                Stage0MaterialV2(
                    cohort_source,
                    conversion.canonical_sha256,
                    "cohort",
                    CANONICAL_FORMAT_V2,
                    "protein",
                    ledger_source,
                ),
                Stage0MaterialV2(
                    ledger_source,
                    conversion.conversion_ledger_sha256,
                    "evidence",
                    "ledger",
                ),
                Stage0MaterialV2(
                    conversion.raw_copy_path.relative_to(paths.workspace).as_posix(),
                    conversion.raw_sha256,
                    "evidence",
                    "raw",
                ),
            ),
        ),
        repo_root=paths.workspace,
        output_dir=root / "stage0",
    )
    silver = DeltaTable(str(paths.silver))
    frozen = root / "frozen-inputs.json"
    frozen.write_bytes(
        encoded(
            {
                "artifact": "bioetl_target_candidate_inputs",
                "schema_version": 1,
                "inputs": {
                    "silver": {
                        "uri": paths.silver.resolve().as_uri(),
                        "version": silver.version(),
                        "table_id": silver.metadata().id,
                        "files": migration._tree_hashes(paths.silver),
                    }
                },
                "cohorts": {"silver": [["CHEMBL1", None]]},
            }
        )
    )
    rows = read_bioetl_target_kernel_csv_v2(
        canonical, source_path=cohort_source, target_kind="protein"
    )
    output = root / "qualification.json"
    output_hash = write_isolated_candidate_qualification(
        output,
        root=paths.workspace,
        rows=rows,
        snapshot=qualification.snapshot,
        source_snapshot=qualification.candidate.snapshot_bytes,
        provenance=provenance,
        run_id="run",
        raw_source_snapshot=qualification.raw_snapshot_bytes,
    )
    ledger = json.loads(output.read_bytes())["reference_companion"]["source_snapshot"][
        "type_ledger"
    ]
    assert len(ledger) == (3 if include_raw else 2)
    assert all(item["type"] == "literal type" for item in ledger)
    assert all(item["Type_name"] == "distinct name" for item in ledger)
    assert all(item["status"] == "unresolved" for item in ledger)
    assert all(item["provenance"]["source_sha256"] for item in ledger)
    if include_raw:
        saved = json.loads(output.read_bytes())
        companion = saved["reference_companion"]
        assert (
            companion["identity_edges"]
            == companion["raw_source_snapshot"]["identity_edges"]
        )
        assert saved["classification"][0]["matched_target_id"] == "1797"
        assert saved["classification"][0]["iuphar_family_id"] == "0320"
        assert saved["classification"][0]["iuphar_type_name"] == "distinct name"
        assert saved["classification"][0]["iuphar_type_index"] == "3-02"
        assert qualification.snapshot.lookup[("id", "999999")]
    assert output_hash == migration.sha256_file(output)
    with pytest.raises(FileExistsError):
        write_isolated_candidate_qualification(
            output,
            root=paths.workspace,
            rows=rows,
            snapshot=qualification.snapshot,
            source_snapshot=qualification.candidate.snapshot_bytes,
            provenance=provenance,
            run_id="run",
            raw_source_snapshot=qualification.raw_snapshot_bytes,
        )
    request = CandidateQualificationInput(
        profile_path,
        pin,
        cohort,
        migration.sha256_file(cohort),
        output,
        migration.sha256_file(output),
        limits,
        provenance,
        "run",
        "protein",
        frozen,
        migration.sha256_file(frozen),
        stage,
        migration.sha256_file(stage),
        cohort_source,
        raw_profile=raw_profile,
        raw_profile_sha256=raw_pin,
    )
    return (
        binding_calls,
        business,
        silver_row,
        export,
        conversion,
        canonical,
        raw_source,
        request,
    )


@pytest.mark.parametrize("include_raw", [0, 1, 2])
def test_migration_replays_saved_candidate_qualification(
    paths, include_raw, saved_candidate_qualification
):
    (
        binding_calls,
        business,
        silver_row,
        export,
        conversion,
        canonical,
        raw_source,
        request,
    ) = saved_candidate_qualification
    root = paths.workspace / "iuphar"
    cohort = request.cohort
    output = request.output
    frozen = request.frozen_inputs
    stage = request.stage0_manifest
    raw_profile = request.raw_profile
    raw_pin = request.raw_profile_sha256
    original = output.read_bytes()
    altered_projection = json.loads(original)
    altered_projection["reference_companion"]["rows"][0]["projection"]["taxon"] = (
        "10090"
    )
    output.write_bytes(encoded(altered_projection))
    with pytest.raises(ValueError, match="projection scope mismatch"):
        migration.prepare_target_migration(
            paths,
            legacy_include_fields=("target_id",),
            candidate_qualification=replace(
                request, output_sha256=migration.sha256_file(output)
            ),
        )
    assert not paths.backup.exists()
    output.write_bytes(original)
    altered = json.loads(original)
    altered["classification"][0]["iuphar_family_id"] = "fabricated"
    output.write_bytes(encoded(altered))
    with pytest.raises(ValueError, match="independent replay"):
        migration.prepare_target_migration(
            paths,
            legacy_include_fields=("target_id",),
            candidate_qualification=replace(
                request, output_sha256=migration.sha256_file(output)
            ),
        )
    assert not paths.backup.exists()
    output.write_bytes(original)
    cohort.write_bytes(canonical.replace(b"Target", b"Other"))
    with pytest.raises(ValueError, match="differs from frozen Stage-0 cohort"):
        migration.prepare_target_migration(
            paths,
            legacy_include_fields=("target_id",),
            candidate_qualification=replace(
                request,
                cohort_sha256=migration.sha256_file(cohort),
            ),
        )
    assert not paths.backup.exists()
    cohort.write_bytes(canonical)
    output.write_bytes(original)
    if not include_raw:
        altered_source = root / "altered.arrow"
        altered_table = pa.Table.from_pylist([{**business, "pref_name": "Other"}])
        with pa.OSFile(str(altered_source), "wb") as stream:
            with pa.ipc.new_stream(stream, altered_table.schema) as writer:
                writer.write_table(altered_table)
        altered_export = replace(
            export,
            source_path=altered_source,
            source_sha256=migration.sha256_file(altered_source),
        )
        forged = export_canonical_cohort(altered_export, output_dir=root / "forged")
        reader = csv.DictReader(io.StringIO(canonical.decode(), newline=""))
        fields = tuple(reader.fieldnames or ())
        forged_row = next(reader)
        channels = json.loads(forged_row["identity_channels"])
        for channel in channels:
            channel["source_hash"] = forged.raw_sha256
        forged_row["identity_channels"] = json.dumps(channels)
        forged_bytes = canonical_csv_bytes(fields, [forged_row])
        forged.canonical_path.write_bytes(forged_bytes)
        forged_ledger = json.loads(forged.conversion_ledger_path.read_bytes())
        forged_ledger["canonical"]["sha256"] = sha256_bytes(forged_bytes)
        forged_ledger["canonical"]["byte_count"] = len(forged_bytes)
        forged_ledger["records"][0]["canonical_row_sha256"] = sha256_bytes(
            canonical_json_bytes(forged_row)
        )
        forged.conversion_ledger_path.write_bytes(canonical_json_bytes(forged_ledger))
        forged_cohort = forged.canonical_path.relative_to(paths.workspace).as_posix()
        forged_ledger_source = forged.conversion_ledger_path.relative_to(
            paths.workspace
        ).as_posix()
        forged_stage = publish_stage0_v2(
            Stage0V2Request(
                "forged-cohort",
                "test",
                "test",
                (
                    Stage0MaterialV2(
                        forged_cohort,
                        sha256_bytes(forged_bytes),
                        "cohort",
                        CANONICAL_FORMAT_V2,
                        "protein",
                        forged_ledger_source,
                    ),
                    Stage0MaterialV2(
                        forged_ledger_source,
                        migration.sha256_file(forged.conversion_ledger_path),
                        "evidence",
                        "ledger",
                    ),
                    Stage0MaterialV2(
                        forged.raw_copy_path.relative_to(paths.workspace).as_posix(),
                        forged.raw_sha256,
                        "evidence",
                        "raw",
                    ),
                ),
            ),
            repo_root=paths.workspace,
            output_dir=root / "forged-stage0",
        )
        with pytest.raises(
            ValueError, match="conversion differs from frozen raw source"
        ):
            migration.prepare_target_migration(
                paths,
                legacy_include_fields=("target_id",),
                candidate_qualification=replace(
                    request,
                    cohort=forged.canonical_path,
                    cohort_sha256=sha256_bytes(forged_bytes),
                    stage0_manifest=forged_stage,
                    stage0_manifest_sha256=migration.sha256_file(forged_stage),
                    stage0_cohort_source=forged_cohort,
                ),
            )
        assert not paths.backup.exists()
    state = migration.prepare_target_migration(
        paths, legacy_include_fields=("target_id",), candidate_qualification=request
    )
    assert state["candidate_qualification"]["output_sha256"] == request.output_sha256
    for path in (frozen, stage, *stage.parent.rglob("*.bin")):
        relative = path.relative_to(paths.workspace).as_posix()
        assert state["dependencies"][relative] == migration.sha256_file(path)
        assert (
            paths.backup / "dependencies" / relative
        ).read_bytes() == path.read_bytes()
    raw_copy_name = conversion.raw_copy_path.relative_to(paths.workspace).as_posix()
    copy_entry = next(
        item
        for item in json.loads(stage.read_bytes())["copies"]
        if item["source_path"] == raw_copy_name
    )
    frozen_copy = stage.parent / copy_entry["copy_path"]
    frozen_bytes = frozen_copy.read_bytes()
    frozen_copy.write_bytes(frozen_bytes + b"changed")
    with pytest.raises(ValueError, match="digest mismatch"):
        migration.promote_target_migration(paths)
    frozen_copy.write_bytes(frozen_bytes)
    if raw_profile is not None:
        assert state["candidate_qualification"]["raw_profile_sha256"] == raw_pin
        for path in (raw_profile, raw_profile.parent / "snapshot.json", raw_source):
            relative = path.relative_to(paths.workspace).as_posix()
            assert state["dependencies"][relative] == migration.sha256_file(path)
            assert (
                paths.backup / "dependencies" / relative
            ).read_bytes() == path.read_bytes()
        raw_bytes = raw_source.read_bytes()
        raw_source.write_bytes(raw_bytes + b"\n")
        with pytest.raises(ValueError, match="digest mismatch"):
            migration.promote_target_migration(paths)
        raw_source.write_bytes(raw_bytes)
    output.write_bytes(encoded(altered))
    with pytest.raises(ValueError, match="digest mismatch"):
        migration.promote_target_migration(paths)
    output.write_bytes(original)
    write_deltalake(
        str(paths.silver),
        pa.Table.from_pylist([{**silver_row, "pref_name": "Modified"}]),
        mode="overwrite",
    )
    with pytest.raises(ValueError, match="differs from frozen migration inputs"):
        migration.promote_target_migration(paths)
    shutil.rmtree(paths.silver)
    shutil.copytree(paths.backup / "copy-silver", paths.silver)
    state = migration.promote_target_migration(paths)
    assert state["phase"] == "promoted"
    assert binding_calls == [paths.silver] * 2


@pytest.mark.parametrize("include_raw", [0])
def test_old_qualification_journal_requires_frozen_binding(
    paths, include_raw, saved_candidate_qualification
):
    request = saved_candidate_qualification[-1]
    migration.prepare_target_migration(
        paths, legacy_include_fields=("target_id",), candidate_qualification=request
    )
    journal_path = paths.backup / "journal.json"
    journal = json.loads(journal_path.read_bytes())
    for field in (
        "frozen_inputs",
        "frozen_inputs_sha256",
        "stage0_manifest",
        "stage0_manifest_sha256",
        "stage0_cohort_source",
    ):
        journal["candidate_qualification"].pop(field)
    journal_path.write_bytes(encoded(journal))
    with pytest.raises(ValueError, match="prepare a new bound qualification"):
        migration.promote_target_migration(paths)
    assert paths.silver.exists()
    assert not (paths.backup / "original-silver").exists()


@pytest.mark.parametrize("mode", ["shadow", "enrich"])
def test_offline_candidate_cannot_be_activated(paths, offline_candidate, mode):
    profile, digest, _ = offline_candidate
    paths.candidate_config.write_text(
        yaml.safe_dump(
            {
                "pipeline": {
                    "target_classification": {
                        "mode": mode,
                        "snapshot_manifest": str(profile),
                        "snapshot_manifest_sha256": digest,
                    }
                }
            }
        )
    )
    with pytest.raises(ValueError):
        migration.prepare_target_migration(
            paths,
            legacy_include_fields=("target_id",),
            offline_candidate=(profile, digest),
        )
    assert not paths.backup.exists()


@pytest.mark.parametrize("tamper", ["pin", "source", "backup"])
def test_offline_candidate_tampering_blocks_migration(paths, offline_candidate, tamper):
    profile, digest, policy = offline_candidate
    if tamper == "pin":
        digest = "0" * 64
    if tamper == "source":
        policy.write_bytes(b"tampered")
    if tamper != "backup":
        with pytest.raises(ValueError, match="digest mismatch"):
            migration.prepare_target_migration(
                paths,
                legacy_include_fields=("target_id",),
                offline_candidate=(profile, digest),
            )
        assert not paths.backup.exists()
        return
    migration.prepare_target_migration(
        paths, legacy_include_fields=("target_id",), offline_candidate=(profile, digest)
    )
    (paths.backup / "dependencies" / policy.relative_to(paths.workspace)).write_bytes(
        b"tampered"
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        migration.promote_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"


def test_candidate_change_after_validation_refuses_mutation(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    (paths.candidate_gold / "part.parquet").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="candidate bytes changed"):
        migration.promote_target_migration(paths)
    assert (paths.gold / "part.parquet").read_bytes() == b"gold"
    assert not (paths.backup / "original-silver").exists()


def test_lexical_parent_alias_cannot_hide_a_backup_inside_canonical_table(paths):
    nested = paths.workspace / "reports" / ".." / "silver" / "backup"
    with pytest.raises(ValueError, match="disjoint"):
        replace(paths, backup=nested).checked()
    assert not (paths.silver / "backup").exists()


def test_lexical_aliases_are_resolved_before_identity_comparisons(paths):
    alias = paths.workspace / "silver" / ".." / "gold"
    with pytest.raises(ValueError, match="disjoint"):
        replace(paths, candidate_silver=alias).checked()


def test_second_table_activation_failure_restores_first_table(paths, monkeypatch):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    rename = Path.rename

    def interrupted(source, destination):
        if source == paths.candidate_gold:
            raise PermissionError("simulated Windows sharing violation")
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", interrupted)
    with pytest.raises(PermissionError):
        migration.promote_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    assert (paths.gold / "part.parquet").read_bytes() == b"gold"
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "config"


def test_assay_cohort_change_after_prepare_blocks_promotion(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    (paths.assay / "part.parquet").write_bytes(b"replacement-cohort")
    with pytest.raises(ValueError, match="assay reference cohort changed"):
        migration.promote_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    assert not (paths.backup / "original-silver").exists()


def test_uninstalled_v32_transition_writes_nothing(paths):
    with pytest.raises(ValueError, match="3.2.0 is not installed"):
        migration.prepare_target_migration(
            paths,
            legacy_include_fields=("target_id",),
            destination_profile="V32",
        )
    assert not paths.backup.exists()


def test_target_id_pin_uses_the_windows_safe_delta_reader(monkeypatch):
    from types import SimpleNamespace

    def scan(_table, columns=None):
        assert columns == ["target_id", "_is_current"]
        return [
            {"target_id": "CHEMBL1", "_is_current": True},
            {"target_id": None, "_is_current": True},
            {"target_id": "CHEMBL2", "_is_current": False},
        ]

    monkeypatch.setattr(
        "bioetl.infrastructure.storage.delta.table_ops.read_delta_records",
        scan,
    )
    table = SimpleNamespace(
        schema=lambda: SimpleNamespace(
            fields=[
                SimpleNamespace(name="target_id"),
                SimpleNamespace(name="_is_current"),
            ]
        ),
        to_pyarrow_table=lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("native delta scan")
        ),
    )

    assert migration._target_ids(table) == {"CHEMBL1"}


def test_schema_v1_journal_promotes_and_reports_without_v2_fields(paths):
    import orjson

    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    journal = orjson.loads((paths.backup / "journal.json").read_bytes())
    journal["schema_version"] = 1
    for key in (
        "source_profile",
        "destination_profile",
        "source_contract_version",
        "destination_contract_version",
        "table_versions",
        "candidate_profiles",
        "config_contract_version",
        "destination_config_contract_version",
        "dependency_schema_versions",
        "fk_restoration",
    ):
        journal.pop(key, None)
    (paths.backup / "journal.json").write_bytes(orjson.dumps(journal))
    state = migration.promote_target_migration(paths)
    assert state["phase"] == "promoted"
    assert migration.migration_status(state) == {
        "source_profile": "V30",
        "destination_profile": "V31",
        "source_contract_version": "3.0.0",
        "destination_contract_version": "3.1.0",
        "fk_restoration": "unrecorded",
    }
    migration.rollback_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"


def test_deployment_role_cannot_promote_without_rf013(paths):
    from bioetl.infrastructure.storage.target_deployment_binding import (
        TargetDeploymentBinding,
    )

    binding = TargetDeploymentBinding(
        str(paths.config),
        "a" * 64,
        "b" * 64,
        str(paths.silver),
        str(paths.gold),
        "c" * 64,
        "d" * 64,
    )
    with pytest.raises(ValueError, match="reserved for RF-013"):
        migration.promote_target_migration(paths, deployment=binding)
    assert not paths.backup.exists()


def test_canonical_change_after_backup_is_not_overwritten(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    (paths.gold / "part.parquet").write_bytes(b"new legitimate writer")
    with pytest.raises(ValueError, match="canonical bytes changed"):
        migration.promote_target_migration(paths)
    assert (paths.gold / "part.parquet").read_bytes() == b"new legitimate writer"


def test_live_writer_blocks_even_preparation(paths, monkeypatch):
    def busy():
        raise RuntimeError("managed writer active")

    monkeypatch.setattr(migration, "assert_no_managed_writers", busy)
    with pytest.raises(RuntimeError, match="managed writer"):
        migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    assert not paths.backup.exists()


def test_interrupted_rollback_can_resume_after_other_pairs_were_restored(
    paths, monkeypatch
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    rename = Path.rename

    def interrupted(source, destination):
        if source == paths.backup / "original-silver":
            raise PermissionError("simulated interrupted rollback")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupted)
        with pytest.raises(PermissionError, match="interrupted rollback"):
            migration.rollback_target_migration(paths)
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "config"
    assert (paths.gold / "part.parquet").read_bytes() == b"gold"
    migration.rollback_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    assert (
        paths.backup / "failed-silver/part.parquet"
    ).read_bytes() == b"candidate_silver"


def test_rollback_preserves_existing_displaced_config(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    displaced = paths.backup / "failed-config"
    displaced.write_bytes(b"previous recovery evidence")
    candidate = paths.config.read_bytes()

    with pytest.raises(ValueError, match="preservation path already exists"):
        migration.rollback_target_migration(paths)

    assert displaced.read_bytes() == b"previous recovery evidence"
    assert paths.config.read_bytes() == candidate
    assert (paths.backup / "original-config").exists()


@pytest.mark.parametrize("name", ["silver", "gold", "config"])
@pytest.mark.parametrize("candidate_move", [False, True])
def test_promotion_rename_failure_restores_original_bundle(
    paths, monkeypatch, name, candidate_move
):
    original = {
        key: migration._tree_hashes(getattr(paths, key))
        for key in ("silver", "gold", "config")
    }
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    rename = Path.rename
    failed_source = getattr(paths, ("candidate_" if candidate_move else "") + name)

    def interrupted(source, destination):
        if source == failed_source:
            raise PermissionError("simulated promotion failure")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupted)
        with pytest.raises(PermissionError, match="simulated promotion failure"):
            migration.promote_target_migration(paths)

    for key, hashes in original.items():
        assert migration._tree_hashes(getattr(paths, key)) == hashes
    assert (
        json.loads((paths.backup / "journal.json").read_bytes())["phase"]
        == "rolled_back"
    )


def test_full_cohort_required_and_new_class_does_not_change_legacy_hash():
    fields = ("target_id", "pref_name")
    identity = EntityIdentityGenerator(content_hash_include_fields=set(fields))
    old = {"target_id": "CHEMBL1", "pref_name": "Fixture"}
    old["content_hash"] = identity.compute_content_hash("chembl", old)
    candidate = {**old, "iuphar_class": "Receptor", "content_hash": "new-v31-hash"}
    assert (
        compare_target_rows([old], [candidate], fields)["legacy_hashes_verified"] == 1
    )
    with pytest.raises(ValueError, match="full canonical cohort"):
        compare_target_rows([old, {**old, "target_id": "CHEMBL2"}], [candidate], fields)
    with pytest.raises(ValueError, match="legacy business field"):
        compare_target_rows([old], [{**candidate, "pref_name": "changed"}], fields)


@pytest.mark.parametrize("changed", [False, True])
def test_rollback_restores_missing_dependency_and_rejects_changed_bytes(
    paths, monkeypatch, changed
):
    dependency = paths.workspace / "old-profile.json"
    dependency.write_bytes(b"pinned dependency")
    digest = migration.sha256_file(dependency)
    monkeypatch.setattr(
        migration, "collect_target_dependencies", lambda **_: {dependency.name: digest}
    )
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    dependency.unlink()
    if changed:
        dependency.write_bytes(b"another legitimate profile")
        with pytest.raises(ValueError, match="digest mismatch"):
            migration.rollback_target_migration(paths)
        assert dependency.read_bytes() == b"another legitimate profile"
        assert (paths.silver / "part.parquet").read_bytes() == b"candidate_silver"
    else:
        state = migration.rollback_target_migration(paths)
        assert dependency.read_bytes() == b"pinned dependency"
        assert state["restored_dependencies"] == [dependency.name]


def test_migration_lock_is_released_after_process_exit(paths):
    script = (
        "import os, sys\nfrom pathlib import Path\n"
        "from bioetl.infrastructure.storage import target_classification_migration as m\n"
        "m.assert_no_managed_writers = lambda: None\n"
        "with m._lock(Path(sys.argv[1])):\n    os._exit(0)\n"
    )
    subprocess.run(
        [sys.executable, "-c", script, str(paths.workspace)], check=True, timeout=30
    )
    with migration._lock(paths.workspace):
        with pytest.raises(OSError):
            with migration._lock(paths.workspace):
                pytest.fail("a concurrent migration acquired the lock")


def test_migration_lock_closes_descriptor_when_stream_open_fails(paths, monkeypatch):
    descriptor = None

    def fail_fdopen(fd, *args):
        nonlocal descriptor
        descriptor = fd
        raise OSError("injected fdopen failure")

    monkeypatch.setattr(migration.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="injected fdopen failure"):
        with migration._lock(paths.workspace):
            pytest.fail("lock should not be acquired")
    assert descriptor is not None
    with pytest.raises(OSError):
        os.fstat(descriptor)


def test_scd_history_is_preserved_and_duplicate_current_versions_are_rejected():
    fields = ("target_id", "pref_name")
    identity = EntityIdentityGenerator(content_hash_include_fields=set(fields))
    base = {"target_id": "CHEMBL1", "pref_name": "Fixture"}
    base["content_hash"] = identity.compute_content_hash("chembl", base)
    old = [
        {
            **base,
            "_version": 1,
            "_is_current": False,
            "_valid_from": "2025-01-01T00:00:00Z",
            "_valid_to": "2026-01-01T00:00:00Z",
        },
        {
            **base,
            "_version": 2,
            "_is_current": True,
            "_valid_from": "2026-01-01T00:00:00Z",
            "_valid_to": None,
        },
    ]
    new = [{**row, "iuphar_class": "Receptor", "content_hash": "v31"} for row in old]
    assert compare_target_rows(old, new, fields)["legacy_hashes_verified"] == 2
    with pytest.raises(ValueError, match="unique current"):
        compare_target_rows(old, [{**row, "_is_current": True} for row in new], fields)
    with pytest.raises(ValueError, match="full canonical cohort"):
        compare_target_rows(old, new[1:], fields)
