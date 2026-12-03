"""EX-008 remainders: baselines, extended CSV, ledger, and fail-closed fixtures."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pyarrow as pa
import pytest

from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    CANONICAL_FORMAT_V2,
    COHORT_PRODUCER_V2,
    CSV_SOURCE_FORMAT,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
)
from bioetl.infrastructure.adapters.iuphar.cohort_projection import (
    export_canonical_cohort,
)
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import (
    EXTENDED_RESULT_FIELDS,
    ProviderAnnotation,
    RawTargetRow,
    RunProvenance,
)
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.pipeline_io import (
    BIOETL_TARGET_KERNEL_CSV_V2,
    OUTPUT_ARTIFACT_NAMES,
    read_bioetl_target_kernel_csv_v1,
    read_bioetl_target_kernel_csv_v2,
    render_batch,
    render_candidate_reference_companion,
    render_isolated_candidate_qualification,
)
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    ExactScopeReference,
    FamilyDefinition,
    FamilyName,
    resolve_reference_annotations,
)
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)
from iuphar_target_class.stage0.io import sha256_bytes

pytestmark = pytest.mark.unit

_BASELINES = Path(__file__).with_name("baselines") / "ex008_historical_outputs"
_PINNED = {
    "snapshot_id": "ex008-pin-snap",
    "mapping_version": "ex008-pin-map",
    "run_id": "ex008-pin-run",
    "retrieved_at": "2020-01-01T00:00:00Z",
    "run_started_at": "2020-01-01T00:00:00Z",
    "normalization_version": "ex008-norm",
    "rules_version": "ex008-rules",
    "schema_version": "3.1.0",
}
_RAW_PAYLOAD = '{"id":"1","type":"gpcr"}'


def _snapshot() -> IndexedSnapshot:
    return IndexedSnapshot.build(
        snapshot_id=_PINNED["snapshot_id"],
        mapping_version=_PINNED["mapping_version"],
        complete=True,
        catalog=(
            CatalogTarget(
                "1",
                ("P00533",),
                "EGFR",
                "1956",
                "9606",
                ("EGFR",),
                (),
                ensembl_gene_ids=("ENSG00000146648",),
                entrez_gene_ids=("1956",),
                hgnc_names=("EGFR",),
                gene_names=("EGFR",),
            ),
        ),
        annotations={
            "1": ProviderAnnotation(
                "1",
                "gpcr",
                (),
                hashlib.sha256(_RAW_PAYLOAD.encode()).hexdigest(),
                "9606",
                _RAW_PAYLOAD,
            )
        },
        family_nodes=(FamilyNode("family", (), ""),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )


def _provenance(**updates: str) -> RunProvenance:
    values = dict(_PINNED)
    values.update(updates)
    return RunProvenance(
        values["snapshot_id"],
        values["normalization_version"],
        values["rules_version"],
        values["schema_version"],
        values["retrieved_at"],
        values["run_started_at"],
        matching_policy_version=values.get("matching_policy_version"),
    )


def _batch(
    row: RawTargetRow | None = None,
    *,
    ref: ExactScopeReference | None = None,
    provenance: RunProvenance | None = None,
):
    return classify_batch(
        (
            row
            or RawTargetRow(
                "egfr:1",
                {
                    "uniprot": "P00533",
                    "organism": "9606",
                    "name": "EGFR",
                    "ensembl_gene_id": "ENSG00000146648",
                    "entrez_gene_id": "1956",
                    "hgnc_name": "EGFR",
                    "gene_name": "EGFR",
                },
                "protein",
            ),
        ),
        snapshot=_snapshot(),
        provenance=provenance or _provenance(),
        run_id=_PINNED["run_id"],
        extended_reference=ref,
        require_extended_reference=ref is not None,
    )


def test_candidate_companion_preserves_memberships_and_provenance():
    provenance = Provenance("fixture", "row", "hash", "rule")
    reference = AcceptedReference(
        "v1",
        ReferenceCatalog(
            (),
            (Membership("1", "0320", "9606", "target", None, provenance),),
            (),
            (
                TypeAssertion(
                    "1", "Receptor", "1-02", "9606", "target", None, provenance
                ),
            ),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("0320", "EGFR family", provenance),),
    )
    batch = _batch()
    projection = resolve_reference_annotations(
        ("1",), reference, taxon="9606", entity="target"
    )
    batch = replace(
        batch, rows=(replace(batch.rows[0], reference_projection=projection),)
    )
    companion = json.loads(
        render_candidate_reference_companion(batch, reference=reference)
    )
    assert len(companion["rows"]) == 1
    assert companion["rows"][0]["projection"]["iuphar_family_id"] == "0320"
    assert companion["memberships"][0]["provenance"]["decision_ref"] == "rule"
    assert companion["acceptance"] is None
    altered = replace(projection, iuphar_type_name="fabricated")
    bad = replace(batch, rows=(replace(batch.rows[0], reference_projection=altered),))
    with pytest.raises(ValueError, match="projection does not match"):
        render_candidate_reference_companion(bad, reference=reference)


def test_candidate_companion_isolates_invalid_rows():
    provenance = Provenance("fixture", "row", "hash", "rule")
    reference = AcceptedReference(
        "v1",
        ReferenceCatalog(
            (),
            (Membership("1", "0320", "9606", "target", None, provenance),),
            (),
            (),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("0320", "EGFR family", provenance),),
    )
    valid = _batch().rows[0]
    projection = resolve_reference_annotations(
        ("1",), reference, taxon="9606", entity="target"
    )
    invalid = _batch(RawTargetRow("", {"uniprot": "P00533"}, None)).rows[0]
    batch = replace(
        _batch(), rows=(replace(valid, reference_projection=projection), invalid)
    )
    rows = json.loads(render_candidate_reference_companion(batch, reference=reference))[
        "rows"
    ]
    assert rows[0]["projection"]["iuphar_family_id"] == "0320"
    assert rows[1]["projection"] is None
    missing = replace(batch, rows=(replace(valid, reference_projection=None),))
    with pytest.raises(ValueError, match="candidate reference projection is missing"):
        render_candidate_reference_companion(missing, reference=reference)


def test_isolated_candidate_output_keeps_one_row_and_full_reference():
    origin = Provenance("fixture", "row", "hash", "rule")
    source_snapshot = json.dumps(
        {
            "artifact": "bioetl_iuphar_extended_candidate_snapshot",
            "schema_version": 2,
            "type_ledger": [
                {"type": "kinase", "Type_name": "enzyme", "status": "unresolved"}
            ],
        }
    ).encode()
    snapshot_id = "isolated-candidate:" + hashlib.sha256(source_snapshot).hexdigest()
    reference = AcceptedReference(
        "v1",
        ReferenceCatalog(
            (),
            (Membership("1", "0320", "9606", "target", None, origin),),
            (),
            (TypeAssertion("1", "Receptor", "1-02", "9606", "target", None, origin),),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("0320", "EGFR family", origin),),
    )
    snapshot = replace(
        _snapshot(),
        snapshot_id=snapshot_id,
        complete=False,
        admission_complete=False,
        reference_catalog=reference.catalog,
        accepted_reference=reference,
    )
    row = RawTargetRow("egfr:1", {"uniprot": "P00533", "organism": "9606"}, "protein")
    output = render_isolated_candidate_qualification(
        (row,),
        snapshot=snapshot,
        source_snapshot=source_snapshot,
        provenance=_provenance(snapshot_id=snapshot_id),
        run_id=_PINNED["run_id"],
    )
    document = json.loads(output)
    assert document["acceptance"] is None
    assert document["snapshot_id"] == snapshot.snapshot_id
    assert len(document["classification"]) == 1
    assert document["classification"][0]["iuphar_family_id"] == "0320"
    assert document["classification"][0]["iuphar_type_name"] == "Receptor"
    candidate_without_v33 = json.loads(
        render_isolated_candidate_qualification(
            (row,),
            snapshot=snapshot,
            source_snapshot=source_snapshot,
            provenance=replace(
                _provenance(snapshot_id=snapshot_id), schema_version=None
            ),
            run_id=_PINNED["run_id"],
        )
    )
    assert candidate_without_v33["classification"][0]["iuphar_family_id"] == "0320"
    assert document["reference_companion"]["source_snapshot"]["type_ledger"][0] == {
        "type": "kinase",
        "Type_name": "enzyme",
        "status": "unresolved",
    }
    assert (
        document["reference_companion"]["memberships"][0]["provenance"]["decision_ref"]
        == "rule"
    )
    assert output == render_isolated_candidate_qualification(
        (row,),
        snapshot=snapshot,
        source_snapshot=source_snapshot,
        provenance=_provenance(snapshot_id=snapshot_id),
        run_id=_PINNED["run_id"],
    )
    with pytest.raises(ValueError, match="incomplete reference snapshot"):
        render_isolated_candidate_qualification(
            (row,),
            snapshot=replace(snapshot, complete=True),
            source_snapshot=source_snapshot,
            provenance=_provenance(snapshot_id=snapshot_id),
            run_id=_PINNED["run_id"],
        )


def _reference(*, types=None, memberships=None) -> ExactScopeReference:
    p = Provenance("fixture", "row", "hash", "decision")
    return ExactScopeReference(
        _PINNED["snapshot_id"],
        "ex008-dictionary",
        ReferenceCatalog(
            (),
            tuple(
                memberships
                if memberships is not None
                else (Membership("1", "0320", "9606", "protein", None, p),)
            ),
            (),
            tuple(
                types
                if types is not None
                else (
                    TypeAssertion("1", "Receptor", "1-02", "9606", "protein", None, p),
                )
            ),
            (),
            (),
            Limits(20, 20),
        ),
        (FamilyName("0320", "Catalytic receptors", p),),
    )


def _write_csv(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue().encode()


def test_t64_historical_six_outputs_are_byte_identical_to_pinned_baselines() -> None:
    artifacts = render_batch(_batch(), output_version="3.1.0")
    assert tuple(artifacts) == OUTPUT_ARTIFACT_NAMES
    for name, payload in artifacts.items():
        baseline = (_BASELINES / name).read_bytes()
        assert payload == baseline, name
    row = json.loads(artifacts["classification.json"])[0]
    assert EXTENDED_RESULT_FIELDS.isdisjoint(row)
    assert render_batch(_batch(), output_version="3.0.0") == artifacts


def test_adapter_projection_requires_exact_reference_for_v33_values() -> None:
    from bioetl.infrastructure.adapters.iuphar.detail_projection import row_result

    reference = _reference()
    batch = _batch(
        RawTargetRow(
            "row:egfr",
            {"uniprot": "P00533", "organism": "9606", "name": "EGFR"},
            "protein",
        ),
        ref=reference,
        provenance=_provenance(schema_version="3.3.0"),
    )
    result = row_result(
        batch,
        "a" * 64,
        include_detail=True,
        include_extended=True,
        extended_reference=reference,
    )
    assert result.projection["iuphar_family_id"] == "0320"
    rendered = {artifact.name: artifact.payload for artifact in result.artifacts}
    assert json.loads(rendered["classification.json"])[0]["iuphar_type_index"] == "1-02"
    with pytest.raises(ValueError, match="reference validation unavailable"):
        row_result(batch, "a" * 64, include_detail=True, include_extended=True)
    tampered_row = replace(
        batch.rows[0], result=replace(batch.rows[0].result, iuphar_family_id="999")
    )
    with pytest.raises(ValueError, match="not accepted"):
        row_result(
            replace(batch, rows=(tampered_row,)),
            "a" * 64,
            include_detail=True,
            include_extended=True,
            extended_reference=reference,
        )


def test_extended_canonical_csv_v2_preserves_ids_and_keeps_v1_unchanged() -> None:
    headers = (
        "input_row_id",
        "target_kind",
        "target_chembl_id",
        "target_id",
        "uniprot",
        "organism",
        "name",
        "ensembl_gene_id",
        "entrez_gene_id",
        "hgnc_name",
        "gene_name",
    )
    content = _write_csv(
        headers,
        [
            (
                "row:1",
                "protein",
                "CHEMBL203",
                "1",
                "P00533",
                "9606",
                "EGFR",
                "ENSG00000146648",
                "1956",
                "EGFR",
                "EGFR",
            )
        ],
    )
    rows = read_bioetl_target_kernel_csv_v2(
        content, source_path="extended.csv", target_kind="protein"
    )
    assert rows[0].fields["import_profile"] == BIOETL_TARGET_KERNEL_CSV_V2
    assert rows[0].fields["ensembl_gene_id"] == "ENSG00000146648"
    assert rows[0].fields["entrez_gene_id"] == "1956"
    with pytest.raises(ValueError, match="bioetl_target_kernel_csv_v1 header"):
        read_bioetl_target_kernel_csv_v1(
            content, source_path="extended.csv", target_kind="protein"
        )
    with pytest.raises(ValueError, match="unsupported classification output version"):
        render_batch(_batch(), output_version="9.9.9")


def test_t65_runtime_silver_csv_arrow_to_classify_render_preserves_extended_ids(
    tmp_path: Path,
) -> None:
    source_row = {
        "target_id": "CHEMBL203",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "pref_name": "Epidermal growth factor receptor",
        "organism": "Homo sapiens",
        "component_accessions": '["P00533"]',
        "ensembl_gene_id": "ENSG00000146648",
        "entrez_gene_id": "1956",
        "hgnc_name": "EGFR",
        "gene_name": "EGFR",
    }
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(source_row), lineterminator="\n")
    writer.writeheader()
    writer.writerow({key: str(value) for key, value in source_row.items()})
    csv_bytes = stream.getvalue().encode()
    csv_path = tmp_path / "silver.csv"
    csv_path.write_bytes(csv_bytes)
    csv_export = export_canonical_cohort(
        CohortExportRequest(
            csv_path,
            sha256_bytes(csv_bytes),
            CSV_SOURCE_FORMAT,
            NORMALIZED_TARGET_SCHEMA,
            "synthetic extended mapping only",
            "unit-test",
            canonical_format_version=CANONICAL_FORMAT_V2,
        ),
        output_dir=tmp_path / "csv-export",
    )
    table = pa.Table.from_pylist([{**source_row, "taxonomy_id": 9606}])
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer_ipc:
        writer_ipc.write_table(table)
    arrow_bytes = sink.getvalue().to_pybytes()
    arrow_path = tmp_path / "silver.arrow"
    arrow_path.write_bytes(arrow_bytes)
    arrow_export = export_canonical_cohort(
        CohortExportRequest(
            arrow_path,
            sha256_bytes(arrow_bytes),
            ARROW_SOURCE_FORMAT,
            NORMALIZED_TARGET_SCHEMA,
            "synthetic extended mapping only",
            "unit-test",
            canonical_format_version=CANONICAL_FORMAT_V2,
        ),
        output_dir=tmp_path / "arrow-export",
    )
    assert csv_export.canonical_sha256 == arrow_export.canonical_sha256
    ledger = json.loads(csv_export.conversion_ledger_path.read_bytes())
    assert ledger["producer_version"] == COHORT_PRODUCER_V2
    assert ledger["canonical"]["format_version"] == BIOETL_TARGET_KERNEL_CSV_V2
    assert ledger["final_profile_identity"] is None
    canonical = csv_export.canonical_path.read_bytes()
    rows = read_bioetl_target_kernel_csv_v2(
        canonical, source_path="cohort.csv", target_kind="protein"
    )
    assert rows[0].fields["ensembl_gene_id"] == "ENSG00000146648"
    assert rows[0].fields["entrez_gene_id"] == "1956"
    assert rows[0].fields["hgnc_name"] == "EGFR"
    assert rows[0].fields["gene_name"] == "EGFR"
    # Extended matching needs a bound reference catalog; identity preservation
    # here is proven through canonical bytes and a standard UniProt match.
    ref = _reference()
    batch = classify_batch(
        rows,
        snapshot=_snapshot(),
        provenance=_provenance(),
        run_id="ex008-e2e",
        extended_reference=ref,
        require_extended_reference=True,
    )
    rendered = render_batch(batch, output_version="3.3.0", extended_reference=ref)
    classified = json.loads(rendered["classification.json"])[0]
    assert classified["iuphar_family_id"] == "0320"
    assert classified["match_status"] == "matched"
    assert classified["raw_fields"]["ensembl_gene_id"] == "ENSG00000146648"
    # T70: export destination stays outside the source and ledger is read back.
    assert (
        csv_export.conversion_ledger_path.read_bytes()
        == (tmp_path / "csv-export" / "conversion-ledger.json").read_bytes()
    )


def test_t70_publication_collision_and_digest_mismatch_fail_closed(
    tmp_path: Path,
) -> None:
    source_row = {
        "target_id": "CHEMBL203",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "pref_name": "EGFR",
        "organism": "Homo sapiens",
        "component_accessions": '["P00533"]',
    }
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(source_row), lineterminator="\n")
    writer.writeheader()
    writer.writerow(source_row)
    payload = stream.getvalue().encode()
    source = tmp_path / "normalized.csv"
    source.write_bytes(payload)
    request = CohortExportRequest(
        source,
        sha256_bytes(payload),
        CSV_SOURCE_FORMAT,
        NORMALIZED_TARGET_SCHEMA,
        "synthetic",
        "unit-test",
        canonical_format_version=CANONICAL_FORMAT_V2,
    )
    export_canonical_cohort(request, output_dir=tmp_path / "once")
    with pytest.raises(FileExistsError):
        export_canonical_cohort(request, output_dir=tmp_path / "once")
    with pytest.raises(ValueError, match="digest mismatch"):
        export_canonical_cohort(
            cast(CohortExportRequest, replace(request, source_sha256="0" * 64)),
            output_dir=tmp_path / "digest",
        )


def test_negative_half_pair_and_invalid_input_have_no_annotations() -> None:
    p = Provenance("fixture", "row", "hash", "decision")
    half = _reference(
        types=(TypeAssertion("1", "Receptor", "", "9606", "protein", None, p),)
    )
    batch = _batch(ref=half)
    rendered = render_batch(batch, output_version="3.3.0", extended_reference=half)
    row = json.loads(rendered["classification.json"])[0]
    assert row["iuphar_type_name"] is None
    assert row["iuphar_type_index"] is None
    assert row["type_scope"] is None
    invalid = _batch(
        RawTargetRow("", {"uniprot": "P00533"}, None),
        provenance=_provenance(),
    )
    invalid_row = json.loads(render_batch(invalid)["classification.json"])[0]
    assert invalid_row["input_validation_status"] == "invalid_input"
    assert invalid_row["iuphar_class"] is None
    assert invalid_row["ec_numbers"] is None


def test_t55_source_permutation_keeps_decision_but_not_exact_replay_identity() -> None:
    left = _batch(
        RawTargetRow(
            "row:a",
            {
                "uniprot": "P00533",
                "organism": "9606",
                "name": "EGFR",
                "source_path": "a.csv",
                "source_sha256": "a" * 64,
            },
            "protein",
        )
    )
    right = _batch(
        RawTargetRow(
            "row:a",
            {
                "uniprot": "P00533",
                "organism": "9606",
                "name": "EGFR",
                "source_path": "b.csv",
                "source_sha256": "b" * 64,
            },
            "protein",
        )
    )
    left_row = json.loads(render_batch(left)["classification.json"])[0]
    right_row = json.loads(render_batch(right)["classification.json"])[0]
    assert left_row["effective_class"] == right_row["effective_class"]
    assert left_row["matched_target_id"] == right_row["matched_target_id"]
    assert (
        left_row["raw_fields"]["source_sha256"]
        != right_row["raw_fields"]["source_sha256"]
    )
    assert left_row["row_sha256"] != right_row["row_sha256"]

    rows = (
        RawTargetRow(
            "row:a",
            {"uniprot": "P00533", "organism": "9606", "name": "EGFR"},
            "protein",
        ),
        RawTargetRow(
            "row:b",
            {"uniprot": "P99999", "organism": "9606", "name": "Unrelated"},
            "protein",
        ),
    )

    def classifications(
        inputs: tuple[RawTargetRow, ...],
    ) -> dict[str, dict[str, object]]:
        batch = classify_batch(
            inputs,
            snapshot=_snapshot(),
            provenance=_provenance(),
            run_id=_PINNED["run_id"],
        )
        results = json.loads(render_batch(batch)["classification.json"])
        return {row["input_row_id"]: row for row in results}

    observed = classifications(rows)
    assert observed["row:a"]["match_status"] == "matched"
    assert observed["row:b"]["match_status"] == "not_found"
    assert observed == classifications(tuple(reversed(rows)))


def test_round_trip_unicode_null_vs_empty_and_string_family_ids() -> None:
    ref = _reference()
    batch = _batch(
        RawTargetRow(
            "row:ü",
            {
                "uniprot": "P00533",
                "organism": "9606",
                "name": 'EGFR "alpha"|β',
                "hgnc_name": "EGFR",
            },
            "protein",
        ),
        ref=ref,
    )
    rendered = render_batch(batch, output_version="3.3.0", extended_reference=ref)
    again = render_batch(batch, output_version="3.3.0", extended_reference=ref)
    assert rendered == again
    row = json.loads(rendered["classification.json"])[0]
    assert row["iuphar_family_id"] == "0320"
    assert isinstance(row["iuphar_family_id"], str)
    assert isinstance(row["iuphar_type_index"], str)
    assert row["accepted_annotation_ids"] == ["decision"]
    empty = _batch()
    empty_row = json.loads(
        render_batch(empty, output_version="3.3.0")["classification.json"]
    )[0]
    assert empty_row["iuphar_family_id"] is None
    assert empty_row["accepted_annotation_ids"] == []
