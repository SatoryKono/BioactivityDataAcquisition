"""EX-004 executed acceptance for source-bound identity channels (T01–T80)."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

from bioetl.application.pipelines.chembl.target_helpers import (
    SynonymHelper,
    XrefHelper,
)
from bioetl.domain.behavior._dq_rule_evaluators_vocab import (
    TARGET_XREF_SOURCE_DB_VALUES,
)
from bioetl.infrastructure.adapters.iuphar.canonical_target_rows import (
    render_canonical_target_rows,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import (
    ARROW_SOURCE_FORMAT,
    KERNEL_EXTENDED_V1,
    KERNEL_V1,
    NORMALIZED_TARGET_SCHEMA,
    CohortExportRequest,
    columns_for_input_contract,
)
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.csv_io import read_csv_records
from iuphar_target_class.identifier_normalization import (
    normalize_text,
    parse_ensembl_gene,
    parse_uniprot_isoform,
    split_tokens,
)
from iuphar_target_class.identity_channels import (
    CHEMBL_SILVER_CHANNEL_BINDINGS,
    channels_from_json,
    channels_to_json,
    classify_ec_input_state,
    declared_channel_projection,
    parse_channel_tokens,
    synonym_allowed_for_ec_state,
)
from iuphar_target_class.models import GlueFixture, RawTargetRow, RunProvenance
from iuphar_target_class.normalization import (
    isolated_invalid_result,
    validate_input,
)
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_bytes

pytestmark = pytest.mark.unit

PROVENANCE = RunProvenance(
    snapshot_id="snapshot-ex004",
    normalization_version=None,
    rules_version="plan-v1-r8",
    schema_version="plan-v1-r8",
    retrieved_at="2026-12-01T00:00:00Z",
    run_started_at="2026-12-01T00:00:01Z",
)


def _chembl_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "target_id": "CHEMBL240",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "pref_name": "Receptor",
        "organism": "Homo sapiens",
        "component_accessions": "P12345",
        "target_xref_uniprot_ids": "P12345",
        "target_xref_hgnc_ids": "123",
        "target_gene_synonyms": "ALIAS1",
        "target_ec_numbers": "1.1.1.1",
        "target_components": "[]",
        "cross_references": "[]",
    }
    row.update(overrides)
    return row


def test_t01_t03_typed_channels_are_reachable_and_chembl_gaps_are_explicit() -> None:
    projected = project_target_fields(
        _chembl_row(),
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="a" * 64,
    )
    channels = {
        item.channel: item
        for item in channels_from_json(projected["identity_channels"])
    }
    for name, (status, reason) in CHEMBL_SILVER_CHANNEL_BINDINGS.items():
        assert channels[name].status == status
        assert channels[name].reason == reason
        assert channels[name].values == ()
        assert projected[channels[name].origin_group] is None
    # Typed offline entry remains reachable without inventing ChEMBL bindings.
    offline = project_target_fields(
        {
            **_chembl_row(),
            "ensembl_gene": "ENSG00000000001.1",
            "entrez_gene": "309262",
            "hgnc_name": "TP53",
            "gene_name": "tumor protein p53",
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="2",
        source_hash="b" * 64,
    )
    offline_channels = channels_from_json(offline["identity_channels"])
    assert {item.channel: item.status for item in offline_channels} == {
        "HGNC_NAME": "present",
        "ensembl_gene": "present",
        "entrez_gene": "present",
        "gene_name": "present",
    }
    assert offline["ensembl_gene"] == "ENSG00000000001"
    assert offline["entrez_gene"] == "309262"
    assert offline["hgnc_name"] == "TP53"


@pytest.mark.parametrize(
    ("field", "channel", "value"),
    [
        ("ensembl_gene_id", "ensembl_gene", "ENSG00000141510"),
        ("entrez_gene_id", "entrez_gene", "7157"),
    ],
)
def test_declared_legacy_identity_preserves_source_provenance(
    field: str, channel: str, value: str
) -> None:
    projected = project_target_fields(
        _chembl_row(**{field: value}),
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="17",
        source_hash="a" * 64,
    )
    selected = next(
        item
        for item in channels_from_json(projected["identity_channels"])
        if item.channel == channel
    )
    assert selected.status == "present"
    assert selected.values == (value,)
    assert selected.source_field == field
    assert selected.source_record == "17"
    assert selected.source_hash == "a" * 64


def test_conflicting_declared_identity_aliases_fail_closed() -> None:
    with pytest.raises(ValueError, match="conflicting declared source fields"):
        project_target_fields(
            _chembl_row(
                ensembl_gene="ENSG00000141510", ensembl_gene_id="ENSG00000146648"
            ),
            "9606",
            input_contract_version=KERNEL_EXTENDED_V1,
        )


def test_t09_t20_hgnc_taxon_isolation_and_component_scope() -> None:
    projected = project_target_fields(
        {
            **_chembl_row(taxonomy_id=10116, organism="Rattus norvegicus"),
            "hgnc_name": "TP53",
            "ensembl_gene": "ENSRNOG00000057814.3",
        },
        "10116",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="c" * 64,
    )
    channels = {
        item.channel: item
        for item in channels_from_json(projected["identity_channels"])
    }
    assert channels["HGNC_NAME"].values == ()
    assert any(
        "hgnc_name_requires_human_taxon" in item
        for item in channels["HGNC_NAME"].diagnostics
    )
    ensembl = parse_ensembl_gene("ENSRNOG00000057814.3")
    assert ensembl.value == "ENSRNOG00000057814"
    assert ensembl.version == "3"
    assert channels["ensembl_gene"].component_scope == "single_protein"
    complex_like = project_target_fields(
        {
            **_chembl_row(target_type="PROTEIN COMPLEX"),
            "ensembl_gene": "ENSG00000000001",
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="3",
        source_hash="d" * 64,
    )
    complex_channels = channels_from_json(complex_like["identity_channels"])
    assert complex_channels[0].component_scope == "component_only"


def test_t11_mixed_namespace_in_entrez_is_diagnosed_without_cross_index() -> None:
    parsed = parse_channel_tokens("entrez_gene", "309262|ENSRNOG00000057814")
    assert [(item.raw_token, item.value) for item in parsed] == [
        ("309262", "309262"),
        ("ENSRNOG00000057814", None),
    ]
    validated = validate_input(
        RawTargetRow(
            "row-1",
            {
                "target_id": "1",
                "entrez_gene": "309262|ENSRNOG00000057814",
                "organism": "9606",
            },
            "protein",
        ),
        provenance=PROVENANCE,
    )
    assert validated.entrez_gene_ids == ("309262",)
    assert any(
        "invalid_entrez_gene:ENSRNOG00000057814" in item.message
        for item in validated.diagnostics
    )
    assert validated.raw_fields["entrez_gene"] == "309262|ENSRNOG00000057814"


def test_multiple_channels_in_one_namespace_keep_all_distinct_values() -> None:
    channels = tuple(
        declared_channel_projection(
            channel="entrez_gene",
            raw_field_value=value,
            source_field="gene_id",
            source_record=record,
            source_hash="a" * 64,
            taxon="9606",
        )
        for value, record in (("123", "one"), ("456", "two"), ("123", "three"))
    )
    validated = validate_input(
        RawTargetRow(
            "row-1",
            {"organism": "9606", "identity_channels": channels_to_json(channels)},
            "protein",
        ),
        provenance=PROVENANCE,
    )
    assert validated.entrez_gene_ids == ("123", "456")
    assert tuple(item.source_record for item in validated.scoped_identifiers) == (
        "one",
        "two",
        "three",
    )


@pytest.mark.parametrize(
    ("direct", "channel_value", "valid"),
    [
        ("ENSG00000141510", None, False),
        ("ENSG00000141510", "ENSG00000146648", False),
        ("ENSG00000141510|ENSG00000146648", "ENSG00000141510", False),
        ("ENSG00000141510|bad", "ENSG00000141510", False),
        ("ENSG00000141510.2", "ENSG00000141510", True),
    ],
)
def test_direct_ensembl_must_be_represented_in_channels(
    direct: str, channel_value: str | None, valid: bool
) -> None:
    channels = (
        ()
        if channel_value is None
        else (
            declared_channel_projection(
                channel="ensembl_gene",
                raw_field_value=channel_value,
                source_field="ensembl_gene",
                source_record="1",
                source_hash="a" * 64,
                taxon="9606",
            ),
        )
    )
    validated = validate_input(
        RawTargetRow(
            "row-1",
            {
                "organism": "9606",
                "ensembl_gene": direct,
                "identity_channels": channels_to_json(channels),
            },
            "protein",
        ),
        provenance=PROVENANCE,
    )
    if valid:
        assert validated.input_validation_status == "valid"
        assert validated.ensembl_gene_ids == ("ENSG00000141510",)
    else:
        assert validated.input_validation_status == "invalid_input"
        assert (
            "ensembl_gene is inconsistent with identity_channels"
            in validated.input_errors
        )


@pytest.mark.parametrize(
    ("field", "channel", "direct", "channel_value", "valid"),
    [
        ("entrez_gene", "entrez_gene", "GeneID: 7157", "7157", True),
        ("entrez_gene", "entrez_gene", "7157|bad", "7157", False),
        ("entrez_gene", "entrez_gene", "7157|123", "7157", False),
        ("hgnc_name", "HGNC_NAME", "tp53", "TP53", True),
        ("hgnc_name", "HGNC_NAME", "TP53|BRCA1", "TP53", False),
        ("hgnc_name", "HGNC_NAME", "TP53|N/A", "TP53", True),
        ("gene_name", "gene_name", "Tumor  Protein", "tumor protein", True),
        ("gene_name", "gene_name", r"alpha\|beta", r"alpha\|beta", True),
        ("gene_name", "gene_name", "alpha|beta", "alpha", False),
        ("gene_name", "gene_name", "alpha|N/A", "alpha", True),
    ],
)
def test_extended_direct_values_must_be_represented(
    field: str, channel: str, direct: str, channel_value: str, valid: bool
) -> None:
    projected = declared_channel_projection(
        channel=channel,
        raw_field_value=channel_value,
        source_field=field,
        source_record="1",
        source_hash="a" * 64,
        taxon="9606",
    )
    validated = validate_input(
        RawTargetRow(
            "row-1",
            {
                field: direct,
                "organism": "9606",
                "identity_channels": channels_to_json((projected,)),
            },
            "protein",
        ),
        provenance=PROVENANCE,
    )
    assert validated.input_validation_status == ("valid" if valid else "invalid_input")
    if not valid:
        assert (
            f"{field} is inconsistent with identity_channels" in validated.input_errors
        )
        assert validated.normalized_fields == {}


@pytest.mark.parametrize(
    "field,value",
    [("entrez_gene", "7157"), ("hgnc_name", "TP53"), ("gene_name", "alpha")],
)
def test_extended_direct_values_reject_missing_channels(field: str, value: str) -> None:
    validated = validate_input(
        RawTargetRow("row-1", {field: value, "identity_channels": "[]"}, "protein"),
        provenance=PROVENANCE,
    )
    assert validated.input_validation_status == "invalid_input"
    assert f"{field} is inconsistent with identity_channels" in validated.input_errors


def test_projected_gene_name_with_encoded_delimiter_and_conflict() -> None:
    projected = project_target_fields(
        _chembl_row(gene_name="alpha&#124;beta|gamma"),
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="a" * 64,
    )
    channel = next(
        item
        for item in channels_from_json(projected["identity_channels"])
        if item.channel == "gene_name"
    )
    assert channel.values == ("alpha|beta", "gamma")
    assert projected["gene_name"] == "alpha|beta|gamma"
    valid = validate_input(
        RawTargetRow("row-1", dict(projected), "protein"), provenance=PROVENANCE
    )
    assert valid.input_validation_status == "valid"
    assert valid.gene_names == ("alpha|beta", "gamma")

    projected["gene_name"] = "alpha|beta|gamma|other"
    invalid = validate_input(
        RawTargetRow("row-2", dict(projected), "protein"), provenance=PROVENANCE
    )
    assert invalid.input_validation_status == "invalid_input"
    assert "gene_name is inconsistent with identity_channels" in invalid.input_errors


def test_t27_t34_t35_origin_multiplicity_idempotence_and_escaped_delimiters() -> None:
    projected = project_target_fields(
        {
            **_chembl_row(),
            "ensembl_gene": "ENSG00000000001|ENSG00000000001",
            "entrez_gene": r"123\|456",
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="e" * 64,
    )
    channels = {
        item.channel: item
        for item in channels_from_json(projected["identity_channels"])
    }
    assert channels["ensembl_gene"].values == ("ENSG00000000001",)
    assert channels["ensembl_gene"].origin_group == "ensembl_gene"
    assert channels["entrez_gene"].origin_group == "entrez_gene"
    assert channels["ensembl_gene"].multiplicity_role == "alternative"
    assert len(split_tokens(r"123\|456")) == 1
    assert normalize_text(normalize_text("A &amp;amp; B")) == normalize_text(
        "A &amp;amp; B"
    )
    validated = validate_input(
        RawTargetRow(
            "row-1",
            dict(projected),
            "protein",
        ),
        provenance=PROVENANCE,
    )
    again = validate_input(
        RawTargetRow("row-1", dict(validated.raw_fields), "protein"),
        provenance=PROVENANCE,
    )
    assert again.row_sha256 == validated.row_sha256
    assert again.ensembl_gene_ids == validated.ensembl_gene_ids


def test_t64_t66_legacy_bytes_stable_and_extended_parity_rejects_classifier_anchors() -> (
    None
):
    business = _chembl_row(
        ensembl_gene="ENSG00000141510.1",
        entrez_gene="7157",
        hgnc_name="TP53",
        gene_name="tumor protein p53",
    )
    legacy = project_target_fields(business, "9606")
    legacy_again = project_target_fields(business, "9606")
    assert legacy == legacy_again
    assert "identity_channels" not in legacy
    request = CohortExportRequest(
        source_path=Path("synthetic.arrow"),
        source_sha256="a" * 64,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="synthetic",
        environment="test",
        input_contract_version=KERNEL_V1,
    )
    v1_bytes, _, _ = render_canonical_target_rows([business], request=request)
    v1_again, _, _ = render_canonical_target_rows([business], request=request)
    assert v1_bytes == v1_again
    assert columns_for_input_contract(KERNEL_V1) == tuple(
        columns_for_input_contract(KERNEL_V1)
    )
    extended_request = CohortExportRequest(
        source_path=Path("synthetic.arrow"),
        source_sha256="a" * 64,
        source_format=ARROW_SOURCE_FORMAT,
        source_schema_version=NORMALIZED_TARGET_SCHEMA,
        approval_reference="synthetic",
        environment="test",
        input_contract_version=KERNEL_EXTENDED_V1,
    )
    table = pa.Table.from_pylist([business])
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    arrow_rows = table.to_pylist()
    csv_like = [
        {
            key: "" if value is None else str(value)
            for key, value in arrow_rows[0].items()
        }
    ]
    # Runtime/Arrow path and reconstructed mapping share extended columns.
    extended_arrow, _, _ = render_canonical_target_rows(
        arrow_rows, request=extended_request
    )
    extended_csv, _, _ = render_canonical_target_rows(
        csv_like, request=extended_request
    )
    assert extended_arrow == extended_csv
    _, canonical_rows = read_csv_records(extended_arrow)
    runtime_fields = project_target_fields(
        business,
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="a" * 64,
    )
    for field in (
        "ensembl_gene",
        "entrez_gene",
        "hgnc_name",
        "gene_name",
        "identity_channels",
    ):
        assert canonical_rows[0][field] == (runtime_fields.get(field) or "")
    poisoned = {
        **business,
        "iuphar_family_id": "99",
        "iuphar_family_name": "OldFamily",
        "predicted_l1": "Enzyme",
        "effective_class": "Enzyme",
    }
    with pytest.raises(ValueError, match="classification outputs"):
        render_canonical_target_rows([poisoned], request=extended_request)
    # Past family scalar is not an independent family assertion.
    stripped = project_target_fields(
        poisoned,
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="f" * 64,
    )
    assert "independent_family_assertion" not in stripped
    assert "iuphar_family_id" not in stripped
    asserted = project_target_fields(
        {**business, "independent_family_assertion": "Family-A"},
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="1",
        source_hash="f" * 64,
    )
    assert asserted["independent_family_assertion"] == "Family-A"
    assert "iuphar_family_id" not in asserted


def test_t73_t80_ec_states_and_gene_name_without_second_id() -> None:
    assert classify_ec_input_state(None) == "absent"
    assert classify_ec_input_state("N/A") == "absent"
    assert classify_ec_input_state("unavailable") == "unavailable"
    assert classify_ec_input_state("1.1.1.1") == "present"
    assert synonym_allowed_for_ec_state(
        "absent", has_valid_ec=False, ranked_or_extended=True
    )
    assert not synonym_allowed_for_ec_state(
        "unavailable", has_valid_ec=False, ranked_or_extended=True
    )
    assert synonym_allowed_for_ec_state(
        "present", has_valid_ec=False, ranked_or_extended=True
    )
    assert not synonym_allowed_for_ec_state(
        "present", has_valid_ec=True, ranked_or_extended=True
    )
    invalid_present = validate_input(
        RawTargetRow("row-1", {"ec": "not-an-ec", "organism": "9606"}, "protein"),
        provenance=PROVENANCE,
    )
    assert invalid_present.ec_input_state == "present"
    assert invalid_present.ec_numbers and not invalid_present.ec_numbers[0].valid
    unavailable = validate_input(
        RawTargetRow("row-2", {"ec": "unavailable", "organism": "9606"}, "protein"),
        provenance=PROVENANCE,
    )
    assert unavailable.ec_input_state == "unavailable"
    assert unavailable.ec_numbers == ()
    gene_only = validate_input(
        RawTargetRow(
            "row-3",
            {"gene_name": "tumor protein p53", "organism": "9606", "ec": None},
            "protein",
        ),
        provenance=PROVENANCE,
    )
    assert gene_only.gene_names == ("tumor protein p53",)
    assert gene_only.ec_input_state == "absent"
    assert gene_only.uniprot_accessions == ()
    assert gene_only.target_id is None


@pytest.mark.parametrize("bound", [True, False])
@pytest.mark.parametrize("marker", ["unavailable", "#unavailable"])
def test_unassigned_ec_reconciliation_preserves_unavailable_marker(
    bound: bool, marker: str
) -> None:
    """Unselected unavailable sources must not become absent for the synonym gate."""
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "component_accessions": "P12345",
        "target_ec_numbers": marker,
        "target_catalytic_axis_version": "1.0.0",
        "target_protein_synonyms": "alias-x",
        "target_ec_sources_v1": {
            "chembl": {"raw": marker, "bound": bound},
            "uniprot": {"raw": None, "bound": False},
        },
    }
    projected = project_target_fields(
        business,
        "9606",
        source_record="1",
        source_hash="f" * 64,
    )
    assert projected["ec"] == ("unavailable" if bound else marker)
    validated = validate_input(
        RawTargetRow(
            "row-unavailable",
            {"ec": projected["ec"], "organism": "9606"},
            "protein",
        ),
        provenance=PROVENANCE,
    )
    assert validated.ec_input_state == "unavailable"
    assert not synonym_allowed_for_ec_state(
        validated.ec_input_state, has_valid_ec=False, ranked_or_extended=True
    )


@pytest.mark.parametrize("raw_ec", ["2.3.1.199", "invalid"])
def test_unbound_raw_ec_is_not_restored_after_reconciliation(raw_ec: str) -> None:
    business = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "component_accessions": "P12345",
        "target_ec_numbers": raw_ec,
        "target_ec_sources_v1": {"chembl": {"raw": raw_ec, "bound": False}},
    }
    projected = project_target_fields(business, "9606")
    assert projected["ec"] is None


def test_invalid_input_does_not_compute_derived_annotation() -> None:
    row = RawTargetRow("bad/id", {"target_id": "1"}, "protein")
    validated = validate_input(row, provenance=PROVENANCE)
    assert validated.input_validation_status == "invalid_input"
    assert validated.normalized_fields == {}
    assert validated.ensembl_gene_ids == ()
    result = isolated_invalid_result(validated)
    assert result.match_status is None
    assert result.iuphar_class is None
    assert result.effective_class is None


def test_f033_xrefhelper_has_no_ensembl_or_entrez_binding() -> None:
    assert "ENSEMBL" not in XrefHelper._XREF_SOURCE_TO_PROJECTION
    assert "ENTREZ" not in XrefHelper._XREF_SOURCE_TO_PROJECTION
    assert "Ensembl" not in TARGET_XREF_SOURCE_DB_VALUES
    assert "Entrez" not in TARGET_XREF_SOURCE_DB_VALUES
    assert "ENTREZ" not in {
        XrefHelper.normalize_xref_source(name) for name in ("Ensembl", "EntrezGene")
    } | set(XrefHelper._XREF_SOURCE_TO_PROJECTION)
    projection = XrefHelper.project_component_xrefs(
        [
            {"xref_src_db": "Ensembl", "xref_id": "ENSG1"},
            {"xref_src_db": "Entrez Gene", "xref_id": "1"},
            {"xref_src_db": "HGNC", "xref_id": "123"},
            {"xref_src_db": "HGNC", "xref_id": "12|34"},
        ]
    )
    assert all("ENSG" not in value for value in projection.values())
    assert projection["target_xref_hgnc_ids"] == r"123|12\|34"
    assert split_tokens(projection["target_xref_hgnc_ids"]) == ("123", r"12\|34")
    synonyms = SynonymHelper.project_component_synonyms(
        [
            {
                "target_component_synonyms": [
                    {"syn_type": "GENE_SYMBOL", "component_synonym": "alpha|beta"},
                    {"syn_type": "GENE_SYMBOL", "component_synonym": "gamma"},
                ]
            }
        ]
    )
    assert synonyms["target_gene_synonyms"] == r"alpha\|beta|gamma"
    assert split_tokens(synonyms["target_gene_synonyms"]) == (r"alpha\|beta", "gamma")


def test_t09_t20_ensembl_version_and_isoform_suffix_are_retained() -> None:
    ensembl = parse_ensembl_gene("ENSG00000141510.16")
    assert ensembl.valid
    assert ensembl.value == "ENSG00000141510"
    assert ensembl.version == "16"
    assert ensembl.raw_token == "ENSG00000141510.16"
    isoform = parse_uniprot_isoform("P04637-2")
    assert isoform.valid
    assert isoform.value == "P04637"
    assert isoform.isoform_suffix == "-2"
    assert isoform.raw_token == "P04637-2"


def test_provenance_fields_cover_source_taxon_scope_origin_and_multiplicity() -> None:
    projected = project_target_fields(
        {**_chembl_row(), "ensembl_gene": "ENSG00000000001"},
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
        source_record="7",
        source_hash="ab" * 32,
    )
    channel = next(
        item
        for item in channels_from_json(projected["identity_channels"])
        if item.channel == "ensembl_gene"
    )
    assert channel.source_field == "ensembl_gene"
    assert channel.source_record == "7"
    assert channel.source_hash == "ab" * 32
    assert channel.taxon == "9606"
    assert channel.entity_scope == "target"
    assert channel.component_scope == "single_protein"
    assert channel.origin_group == "ensembl_gene"
    assert channel.multiplicity_role == "alternative"
    validated = validate_input(
        RawTargetRow("row-1", dict(projected), "protein"), provenance=PROVENANCE
    )
    assert validated.scoped_identifiers
    scoped = validated.scoped_identifiers[0]
    assert scoped.source_field == "ensembl_gene"
    assert scoped.source_record == "7"
    assert scoped.source_hash == "ab" * 32


def test_glue_fixture_on_channel_keeps_raw_and_rejects() -> None:
    row = RawTargetRow(
        "row-1",
        {"ensembl_gene": "ENSG00000000001ENSG00000000002", "organism": "9606"},
        "protein",
    )
    validated = validate_input(
        row,
        provenance=PROVENANCE,
        glue_fixtures=(
            GlueFixture(
                "ensembl_gene",
                "ENSG00000000001ENSG00000000002",
                ("concatenated identifiers",),
            ),
        ),
    )
    assert validated.input_validation_status == "invalid_input"
    assert validated.raw_fields["ensembl_gene"] == "ENSG00000000001ENSG00000000002"


def test_extended_row_hash_uses_raw_fields_bytes() -> None:
    fields = {
        "ensembl_gene": "ENSG00000000001",
        "organism": "9606",
        "identity_channels": project_target_fields(
            {**_chembl_row(), "ensembl_gene": "ENSG00000000001"},
            "9606",
            input_contract_version=KERNEL_EXTENDED_V1,
            source_record="1",
            source_hash="cd" * 32,
        )["identity_channels"],
    }
    validated = validate_input(
        RawTargetRow("row-1", fields, "protein"), provenance=PROVENANCE
    )
    assert validated.row_sha256 == sha256_bytes(canonical_json_bytes(fields))
