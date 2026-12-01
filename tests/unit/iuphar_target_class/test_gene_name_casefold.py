"""Gene-name reference lookups use the same normalization as input parsing."""

from dataclasses import replace

import pytest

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
    LedgerEntry,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("separator", [";", ",", "|"])
def test_mixed_case_gene_name_matches_original_case_catalog(separator: str) -> None:
    scope = Scope("gene", "gene_name", "9606", "target")
    p = Provenance("fixture", "row", "hash", "decision")
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "Tumor Protein P53", p),),
        (),
        (),
        (),
        (Coverage(scope, True, p),),
        (),
        Limits(10, 10),
    )
    target = CatalogTarget(
        "1", (), None, None, "9606", (), (), gene_names=("Tumor Protein P53",)
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    provenance = RunProvenance("fixture", "base", "rules", "schema", "t", "t")
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "x",
                    {
                        "gene_name": separator.join(["tUmOr PrOtEiN p53"] * 2),
                        "organism": "9606",
                    },
                    "protein",
                ),
            ),
            snapshot=replace(snapshot, reference_catalog=ref),
            provenance=replace(
                provenance, matching_policy_version=EXTENDED_POLICY_VERSION
            ),
            run_id="test",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_reference_casefold_includes_ledger_and_hgnc_name_keys() -> None:
    p = Provenance("fixture", "row", "hash", "decision")
    scope = Scope("gene", "gene_name", "9606", "target")
    hgnc = Scope("hgnc", "name", "9606", "target")
    ensembl = Scope("ensembl", "gene_id", "9606", "target")
    entry = LedgerEntry(scope, "GENE", "1", "unresolved", p, "review")
    ref = ReferenceCatalog(
        (
            IdentityEdge("1", scope, "Gene", p),
            IdentityEdge("2", hgnc, "C12orf57", p),
            IdentityEdge("3", ensembl, "ENSG00000141510", p),
        ),
        (),
        (),
        (),
        (Coverage(scope, True, p), Coverage(hgnc, True, p), Coverage(ensembl, True, p)),
        (entry,),
        Limits(10, 10),
    )
    assert ref.search(scope, "gene") == ref.search(scope, "gene", indexed=False)
    assert ref.search(scope, "gene").status == "unknown"
    assert ref.search(hgnc, "c12orf57").status == "matched"
    assert ref.search(hgnc, "c12orf57") == ref.search(hgnc, "C12ORF57", indexed=False)
    # Stable ID namespaces stay exact: lowercased Ensembl must not invent a hit.
    assert ref.search(ensembl, "ensg00000141510").status == "no_hit"


@pytest.mark.parametrize(
    ("channel", "field", "value"),
    [
        ("HGNC_NAME", "hgnc_name", "TP53"),
        ("ensembl_gene", "ensembl_gene_id", "ENSG00000141510"),
        ("entrez_gene", "entrez_gene_id", "7157"),
    ],
)
def test_incompatible_channel_cannot_be_restored_from_raw_field(
    channel: str, field: str, value: str
) -> None:
    projected = declared_channel_projection(
        channel=channel,
        raw_field_value=value,
        source_field=field,
        source_record="1",
        source_hash="a" * 64,
        taxon="10090",
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    provenance = RunProvenance(
        "fixture",
        "base",
        "rules",
        "schema",
        "t",
        "t",
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    row = classify_batch(
        (
            RawTargetRow(
                "x",
                {
                    "organism": "9606",
                    field: value,
                    "identity_channels": channels_to_json((projected,)),
                },
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=provenance,
        run_id="test",
    ).rows[0]
    assert any(
        d.code == "identity_channel_scope_mismatch" for d in row.validated.diagnostics
    )
    from iuphar_target_class.pipeline import _extended_query_fields

    assert _extended_query_fields(row.validated, True) == ((), (), (), ())
