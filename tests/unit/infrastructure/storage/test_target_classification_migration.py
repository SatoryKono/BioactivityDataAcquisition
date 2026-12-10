"""Target migration preserves paired directories through partial failures."""

from __future__ import annotations

import csv
import io
import json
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
import errno


from bioetl.infrastructure.storage import (
    target_classification_migration_bundle as bundle,
)
from bioetl.infrastructure.storage import (
    target_migration_restore_pairs as restore_pairs,
)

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
    monkeypatch.setattr(
        "bioetl.infrastructure.storage.target_migration_writer_commands.assert_no_managed_writers",
        lambda: None,
    )
    # These tests isolate filesystem recovery; actual deployment policy has
    # independent loader/resolver regressions.
    monkeypatch.setattr(migration, "validate_deployment_binding", lambda *_: None)
    monkeypatch.setattr(
        "bioetl.infrastructure.storage.target_migration_prepared_checks.validate_deployment_binding",
        lambda *_: None,
    )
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
    rename = migration._rename_no_replace

    def interrupted(source, destination):
        if source == paths.candidate_gold:
            raise PermissionError("simulated Windows sharing violation")
        return rename(source, destination)

    monkeypatch.setattr(migration, "_rename_no_replace", interrupted)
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
    import meteorjson as orjson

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


@pytest.mark.parametrize("name", ["silver", "config"])
def test_promotion_never_overwrites_concurrent_original_backup(
    paths, monkeypatch, name
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    occupied = paths.backup / ("original-" + name)
    save = migration._save
    recorded = {}

    def create_concurrent_backup(backup, state):
        save(backup, state)
        if (
            state["phase"] == "promoting"
            and state["moved"][-1:] == [name]
            and name not in state["activated"]
        ):
            if name == "config":
                occupied.write_bytes(b"concurrent backup")
            else:
                occupied.mkdir()
            recorded["inode"] = occupied.stat().st_ino

    monkeypatch.setattr(migration, "_save", create_concurrent_backup)
    with pytest.raises(ValueError, match="original rollback bytes changed"):
        migration.promote_target_migration(paths)
    assert occupied.stat().st_ino == recorded["inode"]
    if name == "config":
        assert occupied.read_bytes() == b"concurrent backup"
    else:
        assert list(occupied.iterdir()) == []
    assert migration._tree_hashes(getattr(paths, name)) == migration._tree_hashes(
        paths.backup / ("copy-" + name)
    )


@pytest.mark.parametrize("name", ["silver", "gold", "config"])
@pytest.mark.parametrize("direction", ["to_backup", "from_backup"])
@pytest.mark.parametrize("error", [errno.ENOTSUP, errno.EXDEV])
@pytest.mark.parametrize("destination_state", ["occupied", "absent"])
def test_promotion_refuses_unsupported_rollback_rename_before_moves(
    paths, monkeypatch, name, direction, error, destination_state
):
    live_paths = {}
    for key in ("silver", "gold", "config"):
        original = getattr(paths, key)
        parent = paths.workspace / ("live-" + key)
        parent.mkdir()
        live_paths[key] = original.rename(parent / original.name)
    paths = replace(paths, **live_paths)
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    journal = (paths.backup / "journal.json").read_bytes()
    hashes = {
        key: migration._tree_hashes(getattr(paths, key))
        for key in (
            "silver",
            "gold",
            "config",
            "candidate_silver",
            "candidate_gold",
            "candidate_config",
        )
    }
    rename = bundle._rename_no_replace
    parent = getattr(paths, name).parent

    def unsupported(source, destination):
        outbound = source.is_relative_to(parent) and destination.is_relative_to(
            paths.backup
        )
        inbound = source.is_relative_to(paths.backup) and destination.is_relative_to(
            parent
        )
        requested_direction = (direction == "to_backup" and outbound) or (
            direction == "from_backup" and inbound
        )
        if requested_direction and destination.exists() == (
            destination_state == "occupied"
        ):
            raise OSError(error, "simulated unsupported rollback rename")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(bundle, "_rename_no_replace", unsupported)
        with pytest.raises(OSError, match="unsupported rollback rename"):
            migration.promote_target_migration(paths)

    assert (paths.backup / "journal.json").read_bytes() == journal
    for key, expected in hashes.items():
        assert migration._tree_hashes(getattr(paths, key)) == expected
    for key in ("silver", "gold", "config"):
        assert not (paths.backup / ("original-" + key)).exists()
        assert not (paths.backup / ("failed-" + key)).exists()
    for parent in (paths.backup, *(getattr(paths, key).parent for key in live_paths)):
        assert not list(parent.glob(".target-rollback-probe-*"))
    assert migration.promote_target_migration(paths)["phase"] == "promoted"
    assert migration.rollback_target_migration(paths)["phase"] == "rolled_back"


@pytest.mark.parametrize("kind", ["file", "directory"])
@pytest.mark.parametrize("direction", ["to_backup", "from_backup"])
@pytest.mark.parametrize("misreports_exists", [False, True])
def test_promotion_refuses_rename_that_overwrites_existing_path(
    paths, monkeypatch, kind, direction, misreports_exists
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    original = {
        key: migration._tree_hashes(getattr(paths, key))
        for key in ("silver", "gold", "config")
    }
    journal = (paths.backup / "journal.json").read_bytes()
    rename = bundle._rename_no_replace

    def unsafe_rename(source, destination):
        correct_type = source.is_file() if kind == "file" else source.is_dir()
        inbound = source.is_relative_to(paths.backup)
        if (
            destination.exists()
            and correct_type
            and (direction == "from_backup") == inbound
        ):
            if destination.is_dir():
                destination.rmdir()
            else:
                destination.unlink()
            source.rename(destination)
            if misreports_exists:
                raise FileExistsError("simulated false no-replace rejection")
        else:
            rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(bundle, "_rename_no_replace", unsafe_rename)
        with pytest.raises(OSError, match="no-replace"):
            migration.promote_target_migration(paths)

    for key, expected in original.items():
        assert migration._tree_hashes(getattr(paths, key)) == expected
    assert (paths.backup / "journal.json").read_bytes() == journal
    assert not (paths.backup / "original-silver").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX renameat2 capability")
def test_promotion_refuses_missing_renameat2_before_moves(paths, monkeypatch):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    original = migration._tree_hashes(paths.silver)
    journal = (paths.backup / "journal.json").read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(bundle.ctypes, "CDLL", lambda *_, **__: object())
        with pytest.raises(OSError, match="no-replace rename unavailable"):
            migration.promote_target_migration(paths)

    assert migration._tree_hashes(paths.silver) == original
    assert (paths.backup / "journal.json").read_bytes() == journal
    assert not (paths.backup / "original-silver").exists()


def test_live_writer_blocks_even_preparation(paths, monkeypatch):
    def busy():
        raise RuntimeError("managed writer active")

    monkeypatch.setattr(
        "bioetl.infrastructure.storage.target_migration_writer_commands.assert_no_managed_writers",
        busy,
    )
    with pytest.raises(RuntimeError, match="managed writer"):
        migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    assert not paths.backup.exists()


def test_interrupted_rollback_can_resume_after_other_pairs_were_restored(
    paths, monkeypatch
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    rename = restore_pairs._rename_no_replace

    def interrupted(source, destination):
        if source == paths.backup / "original-silver":
            raise PermissionError("simulated interrupted rollback")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(restore_pairs, "_rename_no_replace", interrupted)
        with pytest.raises(PermissionError, match="interrupted rollback"):
            migration.rollback_target_migration(paths)
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "config"
    assert (paths.gold / "part.parquet").read_bytes() == b"gold"
    migration.rollback_target_migration(paths)
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    assert (
        paths.backup / "failed-silver/part.parquet"
    ).read_bytes() == b"candidate_silver"


@pytest.mark.parametrize("name", ["silver", "gold", "config"])
def test_rollback_recovers_missing_original_from_verified_copy(paths, name):
    original = {
        key: migration._tree_hashes(getattr(paths, key))
        for key in ("silver", "gold", "config")
    }
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    candidate = migration._tree_hashes(getattr(paths, name))
    displaced_original = paths.backup / ("original-" + name)
    if displaced_original.is_dir():
        shutil.rmtree(displaced_original)
    else:
        displaced_original.unlink()

    state = migration.rollback_target_migration(paths)

    assert state["phase"] == "rolled_back"
    for key, hashes in original.items():
        assert migration._tree_hashes(getattr(paths, key)) == hashes
    assert migration._tree_hashes(paths.backup / ("copy-" + name)) == original[name]
    assert migration._tree_hashes(paths.backup / ("failed-" + name)) == candidate


def test_rollback_recovers_a_real_delta_table_from_verified_copy(tmp_path, monkeypatch):
    from deltalake import DeltaTable

    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from tests.unit.composition.test_target_migration_rehearsal import (
        _bind,
        _build_rehearsal_candidates,
        rehearsal,
    )

    case = rehearsal.__wrapped__(tmp_path, monkeypatch)
    paths, _, _, _, _, fields, _ = case
    original = migration._tree_hashes(paths.silver)
    table = DeltaTable(paths.silver)
    original_id, original_version = table.metadata().id, table.version()
    del table
    binding = _bind(case)
    _build_rehearsal_candidates(paths, fields, binding)
    migration.prepare_target_migration(
        paths, legacy_include_fields=fields, deployment=binding
    )
    migration.promote_target_migration(paths, deployment=binding)
    candidate = migration._tree_hashes(paths.silver)
    shutil.rmtree(paths.backup / "original-silver")

    assert (
        migration.rollback_target_migration(paths, deployment=binding)["phase"]
        == "rolled_back"
    )

    restored = DeltaTable(paths.silver)
    assert (restored.metadata().id, restored.version()) == (
        original_id,
        original_version,
    )
    assert {row["target_id"] for row in read_delta_records(restored)} == {
        "CHEMBL1",
        "CHEMBL2",
    }
    assert migration._tree_hashes(paths.silver) == original
    assert migration._tree_hashes(paths.backup / "copy-silver") == original
    assert migration._tree_hashes(paths.backup / "failed-silver") == candidate


@pytest.mark.parametrize("name", ["silver", "gold", "config"])
def test_rollback_rejects_tampered_fallback_before_restoring_any_pair(paths, name):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    candidates = {
        key: migration._tree_hashes(getattr(paths, key))
        for key in ("silver", "gold", "config")
    }
    displaced_original = paths.backup / ("original-" + name)
    copy = paths.backup / ("copy-" + name)
    if displaced_original.is_dir():
        shutil.rmtree(displaced_original)
        (copy / "part.parquet").write_bytes(b"tampered backup")
    else:
        displaced_original.unlink()
        copy.write_bytes(b"tampered backup")

    with pytest.raises(ValueError, match="rollback.*bytes|backup.*hash"):
        migration.rollback_target_migration(paths)

    for key, hashes in candidates.items():
        assert migration._tree_hashes(getattr(paths, key)) == hashes
        assert not (paths.backup / ("failed-" + key)).exists()
    assert (
        json.loads((paths.backup / "journal.json").read_bytes())["phase"] == "promoted"
    )


@pytest.mark.parametrize("name", ["config", "silver"])
@pytest.mark.parametrize("failure", ["copy", "publish", "journal"])
def test_rollback_retries_interrupted_copy_restore(paths, monkeypatch, name, failure):
    live = getattr(paths, name)
    original = migration._tree_hashes(live)
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    candidate = migration._tree_hashes(live)
    displaced_original = paths.backup / ("original-" + name)
    physical_copy = paths.backup / ("copy-" + name)
    failed = paths.backup / ("failed-" + name)
    if displaced_original.is_dir():
        shutil.rmtree(displaced_original)
    else:
        displaced_original.unlink()

    with monkeypatch.context() as patch:
        if failure == "copy" and name == "config":
            copyfile = shutil.copyfile

            def interrupted_copy(source, destination, *args, **kwargs):
                if source == physical_copy:
                    Path(destination).write_bytes(b"partial copy")
                    raise OSError("interrupted copy restore")
                return copyfile(source, destination, *args, **kwargs)

            patch.setattr(shutil, "copyfile", interrupted_copy)
        elif failure == "copy":
            copytree = shutil.copytree

            def interrupted_tree(source, destination, *args, **kwargs):
                if source == physical_copy:
                    Path(destination).mkdir()
                    (Path(destination) / "partial").write_bytes(b"partial copy")
                    raise OSError("interrupted copy restore")
                return copytree(source, destination, *args, **kwargs)

            patch.setattr(shutil, "copytree", interrupted_tree)
        elif failure == "publish":
            move = restore_pairs._rename_no_replace

            def interrupted_publish(source, destination):
                if destination == live:
                    raise OSError("interrupted copy restore")
                return move(source, destination)

            patch.setattr(restore_pairs, "_rename_no_replace", interrupted_publish)
        else:
            save = restore_pairs._save

            def interrupted_journal(backup, state):
                if name in state.get("restored", []):
                    raise OSError("interrupted copy restore")
                save(backup, state)

            patch.setattr(restore_pairs, "_save", interrupted_journal)
        with pytest.raises(OSError, match="interrupted copy restore"):
            migration.rollback_target_migration(paths)

    assert migration._tree_hashes(physical_copy) == original
    if failure == "copy":
        assert migration._tree_hashes(live) == candidate
    else:
        assert migration._tree_hashes(failed) == candidate
        if failure == "publish":
            assert not live.exists()
        else:
            assert migration._tree_hashes(live) == original
            journal = json.loads((paths.backup / "journal.json").read_bytes())
            assert name not in journal.get("restored", [])

    state = migration.rollback_target_migration(paths)
    assert state["phase"] == "rolled_back"
    assert migration._tree_hashes(live) == original
    assert migration._tree_hashes(physical_copy) == original
    assert migration._tree_hashes(failed) == candidate


def test_completed_rollback_replay_verifies_state_without_writes(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    (paths.backup / "original-config").unlink()
    state = migration.rollback_target_migration(paths)
    journal = (paths.backup / "journal.json").read_bytes()

    assert migration.rollback_target_migration(paths) == state
    assert (paths.backup / "journal.json").read_bytes() == journal

    paths.config.write_bytes(b"changed after rollback")
    with pytest.raises(ValueError, match="restored rollback bytes changed"):
        migration.rollback_target_migration(paths)
    assert paths.config.read_bytes() == b"changed after rollback"
    assert (paths.backup / "journal.json").read_bytes() == journal


def test_completed_rollback_replay_rejects_incomplete_journal(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    migration.rollback_target_migration(paths)
    journal_path = paths.backup / "journal.json"
    journal = json.loads(journal_path.read_bytes())
    journal["restored"].pop()
    journal_path.write_text(json.dumps(journal))

    with pytest.raises(ValueError, match="incomplete restored pairs"):
        migration.rollback_target_migration(paths)


def test_rollback_rejects_stale_journal_with_unrecorded_move(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    journal_path = paths.backup / "journal.json"
    journal = json.loads(journal_path.read_bytes())
    journal["phase"] = "promoting"
    journal_path.write_text(json.dumps(journal))
    paths.silver.rename(paths.backup / "original-silver")

    with pytest.raises(ValueError, match="journal is stale"):
        migration.rollback_target_migration(paths)
    assert json.loads(journal_path.read_bytes())["phase"] == "promoting"
    assert (paths.backup / "original-silver/part.parquet").read_bytes() == b"silver"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory-descriptor guard")
def test_rename_refuses_ancestor_link_substituted_after_path_check(paths):
    safe_parent = paths.workspace / "parent"
    safe_parent.mkdir()
    safe_source = safe_parent / "silver"
    safe_source.mkdir()
    (safe_source / "content").write_bytes(b"safe")
    outside = paths.workspace / "external"
    (outside / "silver").mkdir(parents=True)
    sentinel = outside / "silver/content"
    sentinel.write_bytes(b"outside")
    bundle._check_path(safe_source, paths.workspace)
    safe_parent.rename(paths.workspace / "original-parent")
    safe_parent.symlink_to(outside, target_is_directory=True)

    with pytest.raises(OSError):
        bundle._rename_no_replace(safe_source, paths.workspace / "destination")
    assert sentinel.read_bytes() == b"outside"
    assert not (paths.workspace / "destination").exists()
    assert (paths.workspace / "original-parent/silver/content").read_bytes() == b"safe"


@pytest.mark.parametrize(
    "problem",
    [
        "changed_live",
        "existing_displaced",
        "changed_original",
        "missing_copy",
        "symlink_copy",
        "forged_restored",
        "unsupported_journal",
    ],
)
def test_rollback_refuses_ambiguous_or_unverified_recovery_state(paths, problem):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    original = paths.backup / "original-config"
    physical_copy = paths.backup / "copy-config"
    failed = paths.backup / "failed-config"
    if problem == "changed_original":
        original.write_bytes(b"unverified original")
    else:
        original.unlink()
    if problem == "changed_live":
        paths.config.write_bytes(b"unverified live config")
    elif problem == "existing_displaced":
        failed.write_bytes(b"existing recovery evidence")
    elif problem == "missing_copy":
        physical_copy.unlink()
    elif problem == "symlink_copy":
        physical_copy.unlink()
        try:
            physical_copy.symlink_to(paths.config)
        except OSError as exc:
            pytest.skip(f"symlink unavailable: {exc}")
    elif problem in {"forged_restored", "unsupported_journal"}:
        journal_path = paths.backup / "journal.json"
        journal = json.loads(journal_path.read_bytes())
        if problem == "forged_restored":
            journal["restored"] = ["config"]
        else:
            journal["schema_version"] = 999
        journal_path.write_text(json.dumps(journal))
    live_before = paths.config.read_bytes()
    failed_before = failed.read_bytes() if failed.exists() else None

    with pytest.raises(ValueError):
        migration.rollback_target_migration(paths)

    assert paths.config.read_bytes() == live_before
    assert (failed.read_bytes() if failed.exists() else None) == failed_before
    assert (paths.gold / "part.parquet").read_bytes() == b"candidate_gold"
    assert (paths.silver / "part.parquet").read_bytes() == b"candidate_silver"


def test_rollback_rejects_a_corrupted_staging_copy(paths, monkeypatch):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    (paths.backup / "original-config").unlink()
    candidate = paths.config.read_bytes()
    copyfile = shutil.copyfile

    def corrupt_stage(source, destination, *args, **kwargs):
        result = copyfile(source, destination, *args, **kwargs)
        if source == paths.backup / "copy-config":
            Path(destination).write_bytes(b"corrupt staging copy")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copyfile", corrupt_stage)
        with pytest.raises(ValueError, match="staged rollback backup bytes changed"):
            migration.rollback_target_migration(paths)

    assert paths.config.read_bytes() == candidate
    assert not (paths.backup / "failed-config").exists()
    assert migration.rollback_target_migration(paths)["phase"] == "rolled_back"


@pytest.mark.parametrize("changed", ["original", "stage", "candidate"])
def test_rollback_rechecks_bytes_after_preserving_candidate(
    paths, monkeypatch, changed
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    original = paths.backup / "original-config"
    failed = paths.backup / "failed-config"
    candidate = paths.config.read_bytes()
    if changed != "original":
        original.unlink()
    rename = bundle._rename_no_replace

    def tamper_after_preserve(source, destination):
        rename(source, destination)
        if destination == failed:
            if changed == "original":
                original.write_bytes(b"changed original")
            elif changed == "stage":
                staged = next(paths.backup.glob(".restore-config-*/payload"))
                staged.write_bytes(b"changed staged bytes")
            else:
                failed.write_bytes(b"changed candidate")

    with monkeypatch.context() as patch:
        patch.setattr(bundle, "_rename_no_replace", tamper_after_preserve)
        with pytest.raises(ValueError, match="rollback.*bytes changed"):
            migration.rollback_target_migration(paths)

    assert not paths.config.exists()
    assert failed.read_bytes() == (
        b"changed candidate" if changed == "candidate" else candidate
    )
    if changed == "stage":
        assert migration.rollback_target_migration(paths)["phase"] == "rolled_back"


def test_rollback_does_not_overwrite_a_concurrent_live_path(paths, monkeypatch):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    candidate = paths.config.read_bytes()
    (paths.backup / "original-config").unlink()
    rename = restore_pairs._rename_no_replace

    def concurrent_replacement(source, destination):
        if destination == paths.config:
            destination.write_bytes(b"concurrent unverified config")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(restore_pairs, "_rename_no_replace", concurrent_replacement)
        with pytest.raises(FileExistsError):
            migration.rollback_target_migration(paths)

    assert paths.config.read_bytes() == b"concurrent unverified config"
    assert (paths.backup / "failed-config").read_bytes() == candidate
    with pytest.raises(ValueError, match="preservation path already exists"):
        migration.rollback_target_migration(paths)
    assert paths.config.read_bytes() == b"concurrent unverified config"


def test_rollback_ignores_an_abandoned_unverified_staging_directory(paths):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    migration.promote_target_migration(paths)
    (paths.backup / "original-config").unlink()
    orphan = paths.backup / ".restore-config-abandoned" / "payload"
    orphan.parent.mkdir()
    orphan.write_bytes(b"unverified abandoned staging bytes")

    assert migration.rollback_target_migration(paths)["phase"] == "rolled_back"
    assert yaml.safe_load(paths.config.read_bytes())["fixture"] == "config"
    assert orphan.read_bytes() == b"unverified abandoned staging bytes"


@pytest.mark.parametrize("crash", ["after_move_record", "after_activation"])
def test_rollback_recovers_promotion_journal_crash_boundaries(
    paths, monkeypatch, crash
):
    migration.prepare_target_migration(paths, legacy_include_fields=("target_id",))
    save = migration._save

    def interrupted_save(backup, state):
        if state["phase"] == "promoting" and state["moved"] == ["silver"]:
            if crash == "after_move_record" and not state["activated"]:
                save(backup, state)
                raise RuntimeError("simulated process stop")
            if crash == "after_activation" and state["activated"] == ["silver"]:
                raise RuntimeError("simulated process stop")
        save(backup, state)

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_save", interrupted_save)
        with pytest.raises(RuntimeError, match="simulated process stop"):
            migration.promote_target_migration(paths)

    journal = json.loads((paths.backup / "journal.json").read_bytes())
    assert journal["phase"] == "promoting"
    assert journal["moved"] == ["silver"]
    assert journal["activated"] == []
    if crash == "after_activation":
        shutil.rmtree(paths.backup / "original-silver")
    state = migration.rollback_target_migration(paths)
    assert state["phase"] == "rolled_back"
    assert (paths.silver / "part.parquet").read_bytes() == b"silver"
    if crash == "after_activation":
        assert (
            paths.backup / "failed-silver/part.parquet"
        ).read_bytes() == b"candidate_silver"
    else:
        assert not (paths.backup / "failed-silver").exists()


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
    rename = migration._rename_no_replace
    failed_source = getattr(paths, ("candidate_" if candidate_move else "") + name)

    def interrupted(source, destination):
        if source == failed_source:
            raise PermissionError("simulated promotion failure")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_rename_no_replace", interrupted)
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


def test_migration_lock_closes_descriptor_when_stream_open_fails(paths, monkeypatch):
    import os

    descriptor = None

    def fail_fdopen(fd, *_args, **_kwargs):
        nonlocal descriptor
        descriptor = fd
        raise OSError("injected fdopen failure")

    monkeypatch.setattr(os, "fdopen", fail_fdopen)
    with (
        pytest.raises(OSError, match="injected fdopen failure"),
        migration._lock(paths.workspace),
    ):
        pytest.fail("lock should not be acquired")
    assert descriptor is not None
    with pytest.raises(OSError):
        os.fstat(descriptor)


def test_migration_lock_is_released_after_process_exit(paths):
    script = (
        "import os, sys\nfrom pathlib import Path\n"
        "from bioetl.infrastructure.storage import target_classification_migration as m\n"
        "from bioetl.infrastructure.storage import target_migration_writer_commands as v\n"
        "v.assert_no_managed_writers = lambda: None\n"
        "with m._lock(Path(sys.argv[1])):\n    os._exit(0)\n"
    )
    subprocess.run(
        [sys.executable, "-c", script, str(paths.workspace)], check=True, timeout=30
    )
    with migration._lock(paths.workspace):
        with pytest.raises(OSError):
            with migration._lock(paths.workspace):
                pytest.fail("a concurrent migration acquired the lock")


@pytest.mark.skipif(sys.platform == "win32", reason="synthetic V33 is POSIX-only")
def test_migration_lock_survives_lock_file_removal(paths):
    with migration._lock(paths.workspace):
        (paths.workspace / ".bioetl-target-migration.lock").unlink()
        with pytest.raises(OSError):
            with migration._lock(paths.workspace):
                pytest.fail("a replacement file bypassed the held migration lock")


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
