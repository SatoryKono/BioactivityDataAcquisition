"""Role-separated admission verifies original, converted and evidence bytes."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pytest

from iuphar_target_class.bioetl_input import (
    project_target_fields,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    KERNEL_EXTENDED_V1,
    KERNEL_V1,
    CanonicalFormatVersion,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V1,
    CANONICAL_FORMAT_V2,
    CSV_SOURCE_FORMAT,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
    export_canonical_cohort,
)
from iuphar_target_class.pipeline_acceptance import (
    SourceImport,
    VolumePlan,
    load_admitted_cohort,
)
from iuphar_target_class.pipeline_io import (
    BIOETL_TARGET_KERNEL_CSV_V1,
    BIOETL_TARGET_KERNEL_CSV_V2,
    read_bioetl_target_kernel_csv_v1,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from iuphar_target_class.stage0.models import ProvenanceClaim
from iuphar_target_class.stage0.v2 import (
    Stage0MaterialV2,
    Stage0V2Request,
    _verify_conversion_rows,
    publish_stage0_v2,
    verify_stage0_v2,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "source", [".env", ".ENV.local", "config.env", "evidence/secret.EnV"]
)
def test_material_rejects_environment_identities_without_opening_files(source: str):
    with pytest.raises(ValueError, match="environment files"):
        Stage0MaterialV2(source, "a" * 64, "evidence", "text/plain")


def _source(tmp_path: Path, **updates: str) -> tuple[Path, dict[str, str]]:
    row = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "Fixture",
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
        "target_protein_synonyms": "alias1|alias2",
        "target_ec_numbers": "1.1.1.1",
        **updates,
    }
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(row), lineterminator="\n")
    writer.writeheader()
    writer.writerow(row)
    source = tmp_path / "normalized.csv"
    source.write_bytes(stream.getvalue().encode())
    return source, row


def _export(
    tmp_path: Path,
    *,
    canonical_format_version: CanonicalFormatVersion = CANONICAL_FORMAT_V1,
    input_contract_version: Literal[
        "chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"
    ] = KERNEL_V1,
    **updates: str,
):
    source, row = _source(tmp_path, **updates)
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic technical mapping only",
        "unit-test",
        input_contract_version=input_contract_version,
        canonical_format_version=canonical_format_version,
    )
    return (
        export_canonical_cohort(request, output_dir=tmp_path / "export"),
        request,
        row,
    )


def _bundle(
    tmp_path: Path,
    *,
    canonical_format_version: CanonicalFormatVersion = CANONICAL_FORMAT_V1,
    input_contract_version: Literal[
        "chembl_target_kernel_v1", "chembl_target_kernel_extended_v1"
    ] = KERNEL_V1,
    **updates: str,
):
    export, _, _ = _export(
        tmp_path,
        canonical_format_version=canonical_format_version,
        input_contract_version=input_contract_version,
        **updates,
    )
    proof = tmp_path / "review.txt"
    proof.write_bytes(b"synthetic engineering evidence, not biological review")
    kernel_format = (
        BIOETL_TARGET_KERNEL_CSV_V2
        if canonical_format_version == CANONICAL_FORMAT_V2
        else BIOETL_TARGET_KERNEL_CSV_V1
    )
    ledger_format = (
        "bioetl_target_cohort_conversion_v2"
        if canonical_format_version == CANONICAL_FORMAT_V2
        else "bioetl_target_cohort_conversion_v1"
    )
    materials = (
        Stage0MaterialV2(
            "export/cohort.csv",
            export.canonical_sha256,
            "cohort",
            kernel_format,
            "protein",
            "export/conversion-ledger.json",
        ),
        Stage0MaterialV2(
            "export/raw-source.bin", export.raw_sha256, "evidence", CSV_SOURCE_FORMAT
        ),
        Stage0MaterialV2(
            "export/conversion-ledger.json",
            export.conversion_ledger_sha256,
            "evidence",
            ledger_format,
        ),
        Stage0MaterialV2("review.txt", sha256_file(proof), "evidence", "text/plain"),
    )
    request = Stage0V2Request(
        "synthetic-cohort",
        "synthetic software test scope",
        "unit-test",
        materials,
        (
            ProvenanceClaim(
                "target_all",
                "review.txt",
                sha256_file(proof),
                "synthetic test",
                "test fixture",
            ),
        ),
    )
    manifest = publish_stage0_v2(
        request, repo_root=tmp_path, output_dir=tmp_path / "stage0"
    )
    plan = VolumePlan(
        sha256_file(manifest),
        ("export/cohort.csv",),
        1,
        "synthetic software test scope",
        "unit-test",
        (SourceImport("export/cohort.csv", kernel_format, "protein"),),
    )
    return manifest, plan, export


def test_extended_v2_export_admission_preserves_source_bound_channels(tmp_path: Path):
    from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
    from iuphar_target_class.matching import CatalogTarget
    from iuphar_target_class.models import RunProvenance
    from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
    from iuphar_target_class.reference_catalog import (
        Coverage,
        IdentityEdge,
        Limits,
        Provenance,
        ReferenceCatalog,
        Scope,
    )

    manifest, plan, export = _bundle(
        tmp_path,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
        ensembl_gene_id="ENSG00000146648",
        entrez_gene_id="1956",
        hgnc_name="EGFR",
        gene_name="EGFR",
    )
    ledger = json.loads(export.conversion_ledger_path.read_bytes())
    assert ledger["schema_version"] == 2
    assert ledger["producer_version"] == "bioetl-target-cohort-export-v2"
    assert ledger["input_contract_version"] == KERNEL_EXTENDED_V1
    assert ledger["biological_accuracy_accepted"] is False
    cohort = load_admitted_cohort(manifest, plan)
    fields = cohort.rows[0].fields
    assert fields["ensembl_gene_id"] == fields["ensembl_gene"] == "ENSG00000146648"
    assert fields["entrez_gene_id"] == fields["entrez_gene"] == "1956"
    assert fields["input_contract_version"] == KERNEL_EXTENDED_V1
    channels = json.loads(fields["identity_channels"])
    assert all(channel["source_hash"] == export.raw_sha256 for channel in channels)
    assert all(channel["source_record"] == "1" for channel in channels)
    assert ledger["records"][0]["input_contract_version"] == KERNEL_EXTENDED_V1
    source = Provenance("synthetic", "row", "hash", "test-only")
    values = (
        (Scope("ensembl", "gene_id", "9606", "target"), "ENSG00000146648"),
        (Scope("entrez", "gene_id", "9606", "target"), "1956"),
        (Scope("hgnc", "name", "9606", "target"), "EGFR"),
        (Scope("gene", "gene_name", "9606", "target"), "EGFR"),
    )
    reference = ReferenceCatalog(
        tuple(IdentityEdge("1", scope, value, source) for scope, value in values),
        (),
        (),
        (),
        tuple(Coverage(scope, True, source) for scope, _ in values),
        (),
        Limits(10, 10),
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=True,
        catalog=(
            CatalogTarget(
                "1",
                ("P12345",),
                None,
                None,
                "9606",
                (),
                (),
                ensembl_gene_ids=("ENSG00000146648",),
                entrez_gene_ids=("1956",),
                hgnc_names=("EGFR",),
                gene_names=("EGFR",),
            ),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    result = (
        classify_batch(
            cohort.rows,
            snapshot=replace(snapshot, reference_catalog=reference),
            provenance=RunProvenance(
                "fixture",
                "fixture",
                "fixture",
                "fixture",
                "t",
                "t",
                matching_policy_version=EXTENDED_POLICY_VERSION,
            ),
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.input_validation_status == "valid"
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    channels[0]["source_hash"] = "0" * 64
    stream = io.StringIO(newline="")
    reader = csv.DictReader(io.StringIO(export.canonical_path.read_text()))
    row = next(reader)
    row["identity_channels"] = json.dumps(channels)
    writer = csv.DictWriter(stream, fieldnames=reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerow(row)
    ledger["records"][0]["canonical_row_sha256"] = sha256_bytes(
        canonical_json_bytes(row)
    )
    with pytest.raises(ValueError, match="identity channels lack source binding"):
        _verify_conversion_rows(stream.getvalue().encode(), ledger)


def test_extended_v2_rejects_classifier_owned_source_fields(tmp_path: Path):
    with pytest.raises(ValueError, match="classification outputs"):
        _export(
            tmp_path,
            canonical_format_version=CANONICAL_FORMAT_V2,
            input_contract_version=KERNEL_EXTENDED_V1,
            iuphar_family_id="0320",
        )


def test_extended_export_admitted_with_explicit_independent_id(tmp_path: Path):
    source, _ = _source(tmp_path, independent_id="42")
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic mapping",
        "unit-test",
        direct_iuphar_id_column="independent_id",
        input_contract_version="chembl_target_kernel_extended_v1",
    )
    export = export_canonical_cohort(request, output_dir=tmp_path / "export")
    ledger = json.loads(export.conversion_ledger_path.read_bytes())
    assert ledger["schema_version"] == 2
    materials = (
        Stage0MaterialV2(
            "export/cohort.csv",
            export.canonical_sha256,
            "cohort",
            BIOETL_TARGET_KERNEL_CSV_V1,
            "protein",
            "export/conversion-ledger.json",
        ),
        Stage0MaterialV2(
            "export/raw-source.bin", export.raw_sha256, "evidence", CSV_SOURCE_FORMAT
        ),
        Stage0MaterialV2(
            "export/conversion-ledger.json",
            export.conversion_ledger_sha256,
            "evidence",
            "conversion-v2",
        ),
    )
    manifest = publish_stage0_v2(
        Stage0V2Request("test", "test", "test", materials),
        repo_root=tmp_path,
        output_dir=tmp_path / "stage0",
    )
    plan = VolumePlan(
        sha256_file(manifest),
        ("export/cohort.csv",),
        1,
        "test",
        "test",
        (SourceImport("export/cohort.csv", BIOETL_TARGET_KERNEL_CSV_V1, "protein"),),
    )
    verify_stage0_v2(manifest, plan.manifest_sha256, plan.selected_source_paths)
    cohort = load_admitted_cohort(manifest, plan)
    assert cohort.rows[0].fields["target_id"] == "42"
    ledger["records"][0]["input_contract_version"] = "tampered"
    with pytest.raises(ValueError, match="row binding mismatch"):
        _verify_conversion_rows(export.canonical_path.read_bytes(), ledger)


def test_extended_export_does_not_infer_direct_id(tmp_path: Path):
    source, _ = _source(tmp_path, independent_id="42")
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "test",
        "test",
        input_contract_version="chembl_target_kernel_extended_v1",
    )
    export = export_canonical_cohort(request, output_dir=tmp_path / "export")
    rows = read_bioetl_target_kernel_csv_v1(
        export.canonical_path.read_bytes(),
        source_path="cohort.csv",
        target_kind="protein",
    )
    assert rows[0].fields["target_id"] == ""


@pytest.mark.parametrize(
    "column",
    [
        "iuphar_target_id",
        "classification.iuphar_target_id",
        "classification__iuphar_class",
        "seed.iuphar_target_id",
        "seed__iuphar_family_id",
        "qualified_seed_class",
        "x.target_id",
    ],
)
def test_extended_export_rejects_classifier_owned_direct_id(
    tmp_path: Path, column: str
):
    source, _ = _source(tmp_path, **{column: "42"})
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "test",
        "test",
        direct_iuphar_id_column=column,
        input_contract_version="chembl_target_kernel_extended_v1",
    )
    with pytest.raises(ValueError):
        export_canonical_cohort(request, output_dir=tmp_path / "export")


def test_large_business_field_survives_export_stage0_and_canonical_import(
    tmp_path: Path,
):
    original_limit = csv.field_size_limit()
    large_value = 'large,quoted"value\n' * 12000
    manifest, plan, export = _bundle(tmp_path, target_protein_synonyms=large_value)
    frozen = verify_stage0_v2(
        manifest, plan.manifest_sha256, plan.selected_source_paths
    )
    cohort = load_admitted_cohort(manifest, plan)
    business = json.loads(cohort.rows[0].fields["source_business_data"])
    assert business["target_protein_synonyms"] == large_value
    assert export.raw_sha256 == sha256_file(tmp_path / "normalized.csv")
    assert dict(frozen.cohort_digests)["export/cohort.csv"] == export.canonical_sha256
    assert len(cohort.rows) == 1
    assert csv.field_size_limit() == original_limit


def test_v2_selects_all_cohort_and_keeps_bound_evidence_separate(tmp_path: Path):
    manifest, plan, _ = _bundle(tmp_path)
    cohort = load_admitted_cohort(manifest, plan)
    assert len(cohort.rows) == 1
    assert cohort.rows[0].input_row_id == "chembl.target:CHEMBL1"
    assert len(cohort.source_digests) == 1 and len(cohort.evidence_digests) == 3
    assert cohort.schema_version == 2
    assert len(cohort.cohort_manifest_sha256) == 64
    assert len(cohort.conversion_ledger_sha256) == 64
    document = json.loads(manifest.read_bytes())
    assert document["provenance_bindings"][0]["source_role"] == "evidence"
    assert document["biological_accuracy_accepted"] is False


def test_canonical_v2_export_admits_through_stage0_load_admitted_cohort(
    tmp_path: Path,
) -> None:
    """Governed path: export v2 → Stage-0 publish/verify → load_admitted_cohort."""
    manifest, plan, export = _bundle(
        tmp_path,
        canonical_format_version=CANONICAL_FORMAT_V2,
        ensembl_gene_id="ENSG00000146648",
        entrez_gene_id="1956",
        hgnc_name="EGFR",
        gene_name="EGFR",
    )
    ledger = json.loads(export.conversion_ledger_path.read_bytes())
    assert ledger["schema_version"] == 2
    assert ledger["canonical"]["format_version"] == BIOETL_TARGET_KERNEL_CSV_V2
    frozen = verify_stage0_v2(
        manifest, plan.manifest_sha256, plan.selected_source_paths
    )
    cohort = load_admitted_cohort(manifest, plan)
    assert dict(frozen.cohort_digests)["export/cohort.csv"] == export.canonical_sha256
    assert len(cohort.rows) == 1
    assert cohort.rows[0].fields["ensembl_gene_id"] == "ENSG00000146648"
    assert cohort.rows[0].fields["entrez_gene_id"] == "1956"
    assert cohort.rows[0].fields["hgnc_name"] == "EGFR"
    assert cohort.rows[0].fields["gene_name"] == "EGFR"
    assert cohort.schema_version == 2


def test_canonical_v2_material_rejects_ledger_schema_mismatch(tmp_path: Path) -> None:
    export, _, _ = _export(tmp_path, canonical_format_version=CANONICAL_FORMAT_V2)
    with pytest.raises(ValueError, match="cohort needs an explicit protein import"):
        Stage0MaterialV2(
            "export/cohort.csv",
            export.canonical_sha256,
            "cohort",
            "chembl_target_csv_v1",
            "protein",
            "export/conversion-ledger.json",
        )
    materials = (
        Stage0MaterialV2(
            "export/cohort.csv",
            export.canonical_sha256,
            "cohort",
            BIOETL_TARGET_KERNEL_CSV_V1,
            "protein",
            "export/conversion-ledger.json",
        ),
        Stage0MaterialV2(
            "export/raw-source.bin", export.raw_sha256, "evidence", CSV_SOURCE_FORMAT
        ),
        Stage0MaterialV2(
            "export/conversion-ledger.json",
            export.conversion_ledger_sha256,
            "evidence",
            "bioetl_target_cohort_conversion_v2",
        ),
    )
    request = Stage0V2Request(
        "synthetic-cohort",
        "synthetic software test scope",
        "unit-test",
        materials,
    )
    with pytest.raises(ValueError, match="unsupported cohort conversion ledger"):
        publish_stage0_v2(request, repo_root=tmp_path, output_dir=tmp_path / "bad")


def test_tampered_unselected_evidence_fails_closed(tmp_path: Path):
    manifest, plan, _ = _bundle(tmp_path)
    document = json.loads(manifest.read_bytes())
    proof = next(
        row for row in document["copies"] if row["source_path"] == "review.txt"
    )
    (manifest.parent / proof["copy_path"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="byte count|bytes differ"):
        load_admitted_cohort(manifest, plan)


def test_evidence_cannot_be_selected_as_a_cohort(tmp_path: Path):
    manifest, plan, _ = _bundle(tmp_path)
    with pytest.raises(ValueError, match="complete pinned Stage-0 cohort"):
        load_admitted_cohort(
            manifest, replace(plan, selected_source_paths=("review.txt",))
        )


def test_raw_and_canonical_hashes_are_distinct_and_source_unchanged(tmp_path: Path):
    from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
        _restore_normalized_silver_types,
    )

    export, request, row = _export(tmp_path)
    assert (
        sha256_file(request.source_path) == request.source_sha256 == export.raw_sha256
    )
    assert export.canonical_sha256 != export.raw_sha256
    assert export.raw_copy_path.read_bytes() == request.source_path.read_bytes()
    typed = _restore_normalized_silver_types(row)
    parsed = next(csv.DictReader(io.StringIO(export.canonical_path.read_text())))
    assert {name: parsed[name] for name in project_target_fields(typed, "9606")} == {
        name: value or ""
        for name, value in project_target_fields(typed, "9606").items()
    }
    assert parsed["target_id"] == "" and parsed["target_chembl_id"] == "CHEMBL1"


def test_csv_and_arrow_sources_share_typed_source_business_data(tmp_path: Path):
    source, row = _source(
        tmp_path,
        species_group_flag="False",
        primary_component_id="12.0",
        target_description="",
    )
    csv_request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic typed CSV mapping",
        "unit-test",
    )
    csv_export = export_canonical_cohort(csv_request, output_dir=tmp_path / "csv")
    table = pa.Table.from_pylist(
        [
            {
                **row,
                "taxonomy_id": 9606,
                "species_group_flag": False,
                "primary_component_id": 12.0,
                "target_description": None,
            }
        ]
    )
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    arrow_source = tmp_path / "source.arrow"
    arrow_source.write_bytes(sink.getvalue().to_pybytes())
    arrow_request = CohortExportRequest(
        arrow_source,
        sha256_file(arrow_source),
        ARROW_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic typed Arrow mapping",
        "unit-test",
    )
    arrow_export = export_canonical_cohort(arrow_request, output_dir=tmp_path / "arrow")
    assert (
        csv_export.canonical_path.read_bytes()
        == arrow_export.canonical_path.read_bytes()
    )
    business = json.loads(
        next(csv.DictReader(io.StringIO(csv_export.canonical_path.read_text())))[
            "source_business_data"
        ]
    )
    assert business["taxonomy_id"] == 9606
    assert business["species_group_flag"] is False
    assert business["primary_component_id"] == 12.0
    assert "target_description" not in business


def test_full_silver_nullables_match_runtime_absent_projection(tmp_path: Path):
    """Silver schema nulls must share the runtime business-field projection."""
    from bioetl.infrastructure.schemas.silver_chembl_core import CHEMBL_TARGET_SCHEMA

    runtime = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "pref_name": "Fixture",
        "organism": "Homo sapiens",
        "component_accessions": '["P12345"]',
        "target_protein_synonyms": "alias1|alias2",
        "target_ec_numbers": "1.1.1.1",
    }
    silver = {
        field.name: None
        for field in CHEMBL_TARGET_SCHEMA
        if not field.name.startswith("_")
        and field.name not in {"entity_id", "content_hash"}
    }
    silver.update(runtime)
    assert "protein_classifications" in silver
    assert silver["protein_classifications"] is None
    assert project_target_fields(runtime, "9606") == project_target_fields(
        silver, "9606"
    )
    business = json.loads(project_target_fields(silver, "9606")["source_business_data"])
    assert "protein_classifications" not in business
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(
        stream,
        fieldnames=list(silver),
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerow(
        {
            key: "" if value is None else value
            for key, value in silver.items()
            if key not in {"entity_id", "content_hash"} and not str(key).startswith("_")
        }
    )
    source = tmp_path / "full-silver.csv"
    source.write_bytes(stream.getvalue().encode())
    export = export_canonical_cohort(
        CohortExportRequest(
            source,
            sha256_file(source),
            CSV_SOURCE_FORMAT,
            NORMALIZED_TARGET_SCHEMA,
            "full Silver nullable round-trip",
            "unit-test",
        ),
        output_dir=tmp_path / "export",
    )
    imported = next(
        csv.DictReader(io.StringIO(export.canonical_path.read_text(encoding="utf-8")))
    )
    assert (
        imported["source_business_data"]
        == project_target_fields(runtime, "9606")["source_business_data"]
    )
    assert "protein_classifications" not in json.loads(imported["source_business_data"])


@pytest.mark.parametrize(
    "updates",
    [
        {"taxonomy_id": "Homo sapiens"},
        {"taxonomy_id": "09606"},
        {"taxonomy_id": "9６06"},
        {"taxonomy_id": "9٦06"},
        {"target_id": "CHEMBL１"},
        {"target_id": "CHEMBL١"},
        {"target_type": "PROTEIN COMPLEX"},
        {"import_profile": "forged"},
        {"iuphar_class": "Enzyme"},
    ],
)
def test_export_refuses_unqualified_or_reserved_inputs(
    tmp_path: Path, updates: dict[str, str]
):
    with pytest.raises(ValueError):
        _export(tmp_path, **updates)
    assert not (tmp_path / "export").exists()


@pytest.mark.parametrize("identity", ["1１", "1١"])
def test_direct_iuphar_identity_rejects_mixed_unicode_digits(
    tmp_path: Path, identity: str
):
    source, _ = _source(tmp_path, confirmed_iuphar_id=identity)
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic source field mapping",
        "unit-test",
        direct_iuphar_id_column="confirmed_iuphar_id",
    )
    with pytest.raises(ValueError, match="positive ASCII text"):
        export_canonical_cohort(request, output_dir=tmp_path / "export")
    assert sha256_file(source) == request.source_sha256
    assert not (tmp_path / "export").exists()


def test_duplicate_ids_preserve_rejection_ledger_without_choosing_first(tmp_path: Path):
    source, _ = _source(tmp_path)
    raw = source.read_bytes()
    source.write_bytes(raw + raw.splitlines(keepends=True)[1])
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic mapping",
        "unit-test",
    )
    with pytest.raises(ValueError, match="duplicate target identity"):
        export_canonical_cohort(request, output_dir=tmp_path / "rejected")
    ledger = json.loads((tmp_path / "rejected/conversion-ledger.json").read_bytes())
    assert ledger["status"] == "REJECTED"
    assert ledger["diagnostic"]["source_record"] == 2
    assert not (tmp_path / "rejected/cohort.csv").exists()


def test_explicit_iuphar_mapping_never_uses_chembl_identity(tmp_path: Path):
    source, _ = _source(tmp_path, confirmed_iuphar_id="12")
    request = CohortExportRequest(
        source,
        sha256_file(source),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic source field mapping",
        "unit-test",
        direct_iuphar_id_column="confirmed_iuphar_id",
    )
    export = export_canonical_cohort(request, output_dir=tmp_path / "export")
    rows = read_bioetl_target_kernel_csv_v1(
        export.canonical_path.read_bytes(),
        source_path="cohort.csv",
        target_kind="protein",
    )
    assert rows[0].fields["target_id"] == "12"
    with pytest.raises(ValueError, match="ChEMBL identity"):
        export_canonical_cohort(
            replace(request, direct_iuphar_id_column="target_id"),
            output_dir=tmp_path / "invalid",
        )


def test_arrow_source_retains_raw_snapshot_and_equivalent_projection(tmp_path: Path):
    _, row = _source(tmp_path)
    table = pa.Table.from_pylist([{**row, "taxonomy_id": 9606}])
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    source = tmp_path / "source.arrow"
    source.write_bytes(sink.getvalue().to_pybytes())
    request = CohortExportRequest(
        source,
        sha256_file(source),
        ARROW_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic normalized Arrow snapshot",
        "unit-test",
    )
    export = export_canonical_cohort(request, output_dir=tmp_path / "export")
    assert export.raw_copy_path.read_bytes() == source.read_bytes()
    assert export.row_ids == ("chembl.target:CHEMBL1",)


def test_v2_publisher_never_overwrites_occurrence(tmp_path: Path):
    manifest, plan, _ = _bundle(tmp_path)
    before = manifest.read_bytes()
    assert verify_stage0_v2(manifest, plan.manifest_sha256, plan.selected_source_paths)
    with pytest.raises(FileExistsError):
        _bundle(tmp_path)
    assert manifest.read_bytes() == before


def test_v2_pipeline_proof_binds_runtime_projection_to_admitted_source(tmp_path: Path):
    """Exercise a persisted adapter result, not a manually assembled proof."""
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        LocalTargetClassificationEvidenceStore,
        load_profile,
    )
    from iuphar_target_class.integration_acceptance import _execution_bindings
    from iuphar_target_class.models import RunProvenance
    from iuphar_target_class.pipeline import classify_batch
    from iuphar_target_class.pipeline_proof import verify_stored_pipeline_proof
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.infrastructure.adapters.iuphar.test_exact_scope_bundle import (
        _fixture,
    )

    provider, _, profile, _ = _fixture(tmp_path / "provider")
    profile["acceptance"] = None
    profile_path = provider / "candidate.json"
    loaded = load_profile(
        profile_path,
        write_fixture_json(profile_path, profile),
        require_acceptance=False,
    )
    manifest, plan, _ = _bundle(
        tmp_path,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
        ensembl_gene_id="ENSG00000000001",
    )
    cohort = load_admitted_cohort(manifest, plan)
    row = cohort.rows[0]
    business = json.loads(row.fields["source_business_data"])
    run_id, started = "actual-adapter", "2026-11-16T00:01:00Z"
    adapter = IupharTargetClassificationAdapter(loaded, table_contract="3.3.0")
    result = adapter.classify_record(
        business, input_row_id=row.input_row_id, run_id=run_id, run_started_at=started
    )
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "store",
        mode="shadow",
        snapshot_manifest_sha256=loaded.snapshot.snapshot_manifest_sha256,
        profile_sha256=loaded.profile_sha256,
        normalization_version=loaded.normalization_version,
        rules_version=loaded.rules_version,
        classification_schema_version=loaded.classification_schema_version,
        matching_policy_version=loaded.matching_policy_version,
    )
    store.publish_result(result, run_id=run_id, batch_id="batch-0")
    store.finalize_run(run_id=run_id, expected_row_ids=(row.input_row_id,))
    proof = tmp_path / "store" / run_id / "manifest.json"
    proof_document = json.loads(proof.read_bytes())
    facts = {
        key: proof_document[key]
        for key in (
            "run_id",
            "mode",
            "snapshot_manifest_sha256",
            "profile_sha256",
            "normalization_version",
            "rules_version",
            "classification_schema_version",
            "matching_policy_version",
            "row_count",
        )
    }
    facts.update(
        evidence_manifest_uri=proof.resolve().as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
    )
    report = tmp_path / "report.json"
    report.write_bytes(
        canonical_json_bytes(
            {
                "schema_version": "pipeline_run_report_v2",
                "identity": {
                    "pipeline": "chembl_target",
                    "run_id": run_id,
                    "status": "success",
                },
                "observations": {
                    "Target Classification": {
                        "verdict": "OK",
                        "reason": "verified_target_classification_evidence",
                        "facts": facts,
                    }
                },
            }
        )
    )
    provenance = RunProvenance(
        loaded.snapshot.snapshot.snapshot_id,
        loaded.normalization_version,
        loaded.rules_version,
        loaded.classification_schema_version,
        loaded.snapshot.retrieved_at,
        started,
        matching_policy_version=loaded.matching_policy_version,
    )
    batch = classify_batch(
        cohort.rows,
        snapshot=loaded.snapshot.snapshot,
        provenance=provenance,
        run_id=run_id,
        extended_reference=loaded.extended_reference,
        require_extended_reference=True,
    )
    bindings = _execution_bindings(
        cohort, batch, loaded.snapshot.species_taxon_ids, extended=True
    )

    def verify(expected):
        return verify_stored_pipeline_proof(
            proof,
            loaded.snapshot.snapshot_manifest_sha256,
            report,
            provenance,
            expected_execution=expected,
            expected_profile_sha256=loaded.profile_sha256,
        )

    assert verify(bindings) == sha256_file(proof)
    altered = dict(bindings[0].raw_fields)
    altered["ensembl_gene"] = "ENSG00000000002"
    with pytest.raises(ValueError, match="input differs"):
        verify((replace(bindings[0], raw_fields=altered),))
    altered = dict(bindings[0].raw_fields)
    channels = json.loads(altered["identity_channels"])
    channels[0]["source_hash"] = "0" * 64
    altered["identity_channels"] = canonical_json_bytes(channels).decode("utf-8")
    with pytest.raises(ValueError, match="input differs"):
        verify((replace(bindings[0], raw_fields=altered),))


def test_stage0_conversion_replay_rejects_self_consistent_forged_cohort(tmp_path: Path):
    from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import (
        verify_stage0_canonical_conversion,
    )
    from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
        render_canonical_target_rows,
    )

    good = tmp_path / "good"
    good.mkdir()
    manifest, plan, _ = _bundle(
        good,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
        ensembl_gene_id="ENSG00000000001",
    )
    verify_stage0_canonical_conversion(
        manifest, plan.manifest_sha256, plan.selected_source_paths
    )

    bad = tmp_path / "bad"
    bad.mkdir()
    export, request, row = _export(
        bad,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
        ensembl_gene_id="ENSG00000000001",
    )
    forged, row_ids, records = render_canonical_target_rows(
        ({**row, "ensembl_gene_id": "ENSG00000000002"},), request=request
    )
    export.canonical_path.write_bytes(forged)
    ledger = json.loads(export.conversion_ledger_path.read_bytes())
    ledger["canonical"].update(
        sha256=sha256_bytes(forged),
        byte_count=len(forged),
        row_count=len(row_ids),
        row_ids=list(row_ids),
    )
    ledger["records"] = records
    export.conversion_ledger_path.write_bytes(canonical_json_bytes(ledger))
    materials = (
        Stage0MaterialV2(
            "export/cohort.csv",
            sha256_file(export.canonical_path),
            "cohort",
            BIOETL_TARGET_KERNEL_CSV_V2,
            "protein",
            "export/conversion-ledger.json",
        ),
        Stage0MaterialV2(
            "export/raw-source.bin",
            sha256_file(export.raw_copy_path),
            "evidence",
            CSV_SOURCE_FORMAT,
        ),
        Stage0MaterialV2(
            "export/conversion-ledger.json",
            sha256_file(export.conversion_ledger_path),
            "evidence",
            "bioetl_target_cohort_conversion_v2",
        ),
    )
    forged_manifest = publish_stage0_v2(
        Stage0V2Request("forged", "synthetic mapping", "unit-test", materials),
        repo_root=bad,
        output_dir=bad / "stage0",
    )
    selected = ("export/cohort.csv",)
    digest = sha256_file(forged_manifest)
    assert verify_stage0_v2(forged_manifest, digest, selected)
    with pytest.raises(ValueError, match="conversion differs from its raw source"):
        verify_stage0_canonical_conversion(forged_manifest, digest, selected)
