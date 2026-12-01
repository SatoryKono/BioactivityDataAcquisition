"""Extended input parsing preserves row isolation and literal gene names."""

import json
from dataclasses import replace

import pytest

from iuphar_target_class.bioetl_input import KERNEL_EXTENDED_V1, project_target_fields
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.identity_channels import (
    channels_to_json,
    declared_channel_projection,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

pytestmark = pytest.mark.unit

PROVENANCE = RunProvenance(
    "fixture",
    "fixture",
    "fixture",
    "fixture",
    "t",
    "t",
    matching_policy_version=EXTENDED_POLICY_VERSION,
)


def _snapshot() -> IndexedSnapshot:
    scope = Scope("gene", "gene_name", "9606", "target")
    source = Provenance("fixture", "row", "hash", "accepted")
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha|beta",)),
    )
    reference = ReferenceCatalog(
        (IdentityEdge("1", scope, "alpha|beta", source),),
        (),
        (),
        (),
        (Coverage(scope, True, source),),
        (),
        Limits(10, 10),
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=True,
        catalog=catalog,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    return replace(snapshot, reference_catalog=reference)


@pytest.mark.parametrize("bad", ["{", "[{}]", '{"channel":"gene_name"}'])
def test_bad_channel_payload_is_isolated_from_other_rows(bad: str) -> None:
    batch = classify_batch(
        (
            RawTargetRow("bad", {"identity_channels": bad}, "protein"),
            RawTargetRow(
                "good", {"organism": "9606", "gene_name": "alpha&#124;beta"}, "protein"
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    )
    assert batch.rows[0].result.input_validation_status == "invalid_input"
    assert batch.rows[0].result.effective_class is None
    assert batch.rows[1].result.matched_target_id == "1"


def test_gene_name_html_pipe_remains_one_search_token() -> None:
    result = classify_batch(
        (
            RawTargetRow(
                "gene", {"organism": "9606", "gene_name": "alpha&#124;beta"}, "protein"
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert result.result.matched_target_id == "1"


def test_gene_name_backslash_escaped_pipe_matches_catalog() -> None:
    result = classify_batch(
        (
            RawTargetRow(
                "gene", {"organism": "9606", "gene_name": r"alpha\|beta"}, "protein"
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert result.result.matched_target_id == "1"
    assert result.validated.gene_names == ("alpha|beta",)
    assert result.validated.raw_fields["gene_name"] == r"alpha\|beta"


@pytest.mark.parametrize("marker", ["-", "NA", "null", "N/A", "#n/a"])
@pytest.mark.parametrize("with_channels", [False, True])
def test_missing_hgnc_name_does_not_block_direct_identity(
    marker: str, with_channels: bool
) -> None:
    fields = {"organism": "9606", "target_id": "1", "hgnc_name": marker}
    if with_channels:
        channel = declared_channel_projection(
            channel="HGNC_NAME",
            raw_field_value=marker,
            source_field="hgnc_name",
            source_record="1",
            source_hash="a" * 64,
            taxon="9606",
        )
        fields["identity_channels"] = channels_to_json((channel,))
    row = classify_batch(
        (RawTargetRow("row", fields, "protein"),),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert row.result.matched_target_id == "1"
    assert row.validated.approved_hgnc_symbols == ()


@pytest.mark.parametrize(
    ("field", "invalid"),
    [("ensembl_gene", "ENST00000000001"), ("entrez_gene", "HGNC:123")],
)
def test_invalid_extended_token_does_not_block_direct_identity(
    field: str, invalid: str
) -> None:
    row = classify_batch(
        (
            RawTargetRow(
                "row", {"organism": "9606", "target_id": "1", field: invalid}, "protein"
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert row.result.matched_target_id == "1"
    assert any(d.code == "invalid_identity_token" for d in row.validated.diagnostics)


@pytest.mark.parametrize("marker", ["-", "NA", "null", "N/A", "#n/a"])
@pytest.mark.parametrize("with_channels", [False, True])
def test_missing_gene_name_does_not_block_direct_identity(
    marker: str, with_channels: bool
) -> None:
    fields = {"organism": "9606", "target_id": "1", "gene_name": marker}
    if with_channels:
        channel = declared_channel_projection(
            channel="gene_name",
            raw_field_value=marker,
            source_field="gene_name",
            source_record="1",
            source_hash="a" * 64,
            taxon="9606",
        )
        fields["identity_channels"] = channels_to_json((channel,))
    row = classify_batch(
        (RawTargetRow("row", fields, "protein"),),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert row.result.matched_target_id == "1"
    assert row.validated.gene_names == ()


@pytest.mark.parametrize(
    "scope",
    [
        {"taxon": "10090"},
        {"entity_scope": "component"},
        {"component_scope": "component_only"},
    ],
)
def test_incompatible_channel_scope_cannot_identify_target(
    scope: dict[str, str],
) -> None:
    channel = declared_channel_projection(
        channel="gene_name",
        raw_field_value="alpha&#124;beta",
        source_field="gene_name",
        source_record="1",
        source_hash="a" * 64,
        taxon="9606",
    )
    channel = replace(channel, **scope)
    row = classify_batch(
        (
            RawTargetRow(
                "row",
                {"organism": "9606", "identity_channels": channels_to_json((channel,))},
                "protein",
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert row.result.matched_target_id is None
    assert row.validated.gene_names == ()
    assert any(
        d.code == "identity_channel_scope_mismatch" for d in row.validated.diagnostics
    )


def test_qualified_classifier_outputs_are_not_business_evidence() -> None:
    projected = project_target_fields(
        {
            "target_id": "CHEMBL1",
            "seed.iuphar_family_id": "1",
            "seed__iuphar_target_id": "2",
            "iuphar_class__seed": "Enzyme",
            "pref_name": "Independent name",
        },
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
    )
    business = json.loads(projected["source_business_data"])
    assert business == {"target_id": "CHEMBL1", "pref_name": "Independent name"}
    assert projected["target_id"] is None
