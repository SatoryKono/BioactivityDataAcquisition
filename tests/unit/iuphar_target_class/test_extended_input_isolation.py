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
from iuphar_target_class.matching import (
    ENSEMBL_GENE,
    ENTREZ_GENE,
    GENE_NAME,
    CatalogTarget,
    MatchQuery,
    collect_candidates,
)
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


def test_extended_gene_candidates_are_emitted_once_per_method() -> None:
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            ensembl_gene_ids=("ENSG00000141510",),
            entrez_gene_ids=("7157",),
            gene_names=("tumor protein p53",),
        ),
    )
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        (),
        extended_policy=True,
        ensembl_gene_ids=("ENSG00000141510",),
        entrez_gene_ids=("7157",),
        gene_names=("tumor protein p53",),
    )
    methods = [
        item.match_method
        for item in collect_candidates(query, catalog)
        if item.target_id == "1"
        and item.match_method in {ENSEMBL_GENE, ENTREZ_GENE, GENE_NAME}
    ]
    assert methods == [ENSEMBL_GENE, ENTREZ_GENE, GENE_NAME]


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


@pytest.mark.parametrize("include_target_id", [False, True])
def test_required_channel_groups_disagree_without_affecting_next_row(
    include_target_id: bool,
) -> None:
    channel = declared_channel_projection(
        channel="gene_name",
        raw_field_value="alpha&#124;beta",
        source_field="gene_name",
        source_record="1",
        source_hash="hash",
        taxon="9606",
    )
    channels = (
        replace(channel, origin_group="first", multiplicity_role="required_group"),
        replace(
            channel,
            origin_group="second",
            multiplicity_role="required_group",
            values=("unmatched",),
            raw_tokens=("unmatched",),
        ),
    )
    fields = {"organism": "9606", "identity_channels": channels_to_json(channels)}
    if include_target_id:
        fields["target_id"] = "1"
    batch = classify_batch(
        (
            RawTargetRow("bad", fields, "protein"),
            RawTargetRow(
                "good", {"organism": "9606", "gene_name": "alpha&#124;beta"}, "protein"
            ),
        ),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    )
    assert batch.rows[0].result.input_validation_status == "valid"
    assert batch.rows[0].result.matched_target_id is None
    assert batch.rows[0].result.effective_class is None
    assert batch.rows[1].result.matched_target_id == "1"


def test_required_groups_intersect_and_deduplicate_origin() -> None:
    channel = declared_channel_projection(
        channel="gene_name",
        raw_field_value="alpha&#124;beta|missing",
        source_field="gene_name",
        source_record="1",
        source_hash="hash",
        taxon="9606",
    )
    channels = (
        replace(channel, origin_group="one", multiplicity_role="required_group"),
        replace(channel, origin_group="one", multiplicity_role="required_group"),
        replace(channel, origin_group="two", multiplicity_role="required_group"),
    )
    row = RawTargetRow(
        "row",
        {"organism": "9606", "identity_channels": channels_to_json(channels)},
        "protein",
    )
    result = classify_batch(
        (row,), snapshot=_snapshot(), provenance=PROVENANCE, run_id="fixture"
    ).rows[0]
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"


def test_required_group_preserves_independent_symbol_conflict() -> None:
    channel = replace(
        declared_channel_projection(
            channel="gene_name",
            raw_field_value="alpha&#124;beta",
            source_field="gene_name",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role="required_group",
    )
    snapshot = _snapshot()
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha|beta",)),
        CatalogTarget("2", (), "OTHER", None, "9606", (), ()),
    )
    snapshot = replace(
        IndexedSnapshot.build(
            snapshot_id="fixture",
            mapping_version="fixture",
            complete=True,
            catalog=catalog,
            annotations={},
            family_nodes=(),
            type_to_class={},
            family_to_class={},
        ),
        reference_catalog=snapshot.reference_catalog,
    )
    row = RawTargetRow(
        "row",
        {
            "organism": "9606",
            "target_id": "1",
            "gene_symbol": "OTHER",
            "identity_channels": channels_to_json((channel,)),
        },
        "protein",
    )
    result = (
        classify_batch(
            (row,), snapshot=snapshot, provenance=PROVENANCE, run_id="fixture"
        )
        .rows[0]
        .result
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


def test_required_group_keeps_symbol_conflict_without_other_anchors() -> None:
    ensembl = "ENSG00000141510"
    source = Provenance("provider", "record", "hash", "review")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    reference = ReferenceCatalog(
        (IdentityEdge("1", ensembl_scope, ensembl, source),),
        (),
        (),
        (),
        (Coverage(ensembl_scope, True, source),),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)),
        CatalogTarget("2", (), "OTHER", None, "9606", (), ()),
    )
    channel = replace(
        declared_channel_projection(
            channel="ensembl_gene",
            raw_field_value=ensembl,
            source_field="ensembl_gene",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role="required_group",
    )
    snapshot = replace(
        IndexedSnapshot.build(
            snapshot_id="fixture",
            mapping_version="fixture",
            complete=True,
            catalog=catalog,
            annotations={},
            family_nodes=(),
            type_to_class={},
            family_to_class={},
        ),
        reference_catalog=reference,
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "gene_symbol": "OTHER",
                        "identity_channels": channels_to_json((channel,)),
                    },
                    "protein",
                ),
            ),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


def test_disjoint_required_groups_are_identity_conflict_not_not_found() -> None:
    ensembl = "ENSG00000141510"
    entrez = "7157"
    source = Provenance("provider", "record", "hash", "review")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    entrez_scope = Scope("entrez", "gene_id", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", ensembl_scope, ensembl, source),
            IdentityEdge("2", entrez_scope, entrez, source),
        ),
        (),
        (),
        (),
        (Coverage(ensembl_scope, True, source), Coverage(entrez_scope, True, source)),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)),
        CatalogTarget("2", (), None, None, "9606", (), (), entrez_gene_ids=(entrez,)),
    )
    channels = (
        replace(
            declared_channel_projection(
                channel="ensembl_gene",
                raw_field_value=ensembl,
                source_field="ensembl_gene",
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group="ensembl",
            multiplicity_role="required_group",
        ),
        replace(
            declared_channel_projection(
                channel="entrez_gene",
                raw_field_value=entrez,
                source_field="entrez_gene",
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group="entrez",
            multiplicity_role="required_group",
        ),
    )
    snapshot = replace(
        IndexedSnapshot.build(
            snapshot_id="fixture",
            mapping_version="fixture",
            complete=True,
            catalog=catalog,
            annotations={},
            family_nodes=(),
            type_to_class={},
            family_to_class={},
        ),
        reference_catalog=reference,
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "ec": "1.1.1.1",
                        "identity_channels": channels_to_json(channels),
                    },
                    "protein",
                ),
            ),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "identity_conflict"
    assert result.matched_target_id is None
    assert result.effective_class is None
    assert result.decision_status == "requires_review"


def test_required_group_disambiguates_ambiguous_uniprot_anchor() -> None:
    ensembl = "ENSG00000141510"
    source = Provenance("provider", "record", "hash", "review")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    reference = ReferenceCatalog(
        (IdentityEdge("2", ensembl_scope, ensembl, source),),
        (),
        (),
        (),
        (Coverage(ensembl_scope, True, source),),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", ("P04637",), None, None, "9606", (), ()),
        CatalogTarget(
            "2",
            ("P04637",),
            None,
            None,
            "9606",
            (),
            (),
            ensembl_gene_ids=(ensembl,),
        ),
    )
    channel = replace(
        declared_channel_projection(
            channel="ensembl_gene",
            raw_field_value=ensembl,
            source_field="ensembl_gene",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role="required_group",
    )
    snapshot = replace(
        IndexedSnapshot.build(
            snapshot_id="fixture",
            mapping_version="fixture",
            complete=True,
            catalog=catalog,
            annotations={},
            family_nodes=(),
            type_to_class={},
            family_to_class={},
        ),
        reference_catalog=reference,
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "uniprot": "P04637",
                        "identity_channels": channels_to_json((channel,)),
                    },
                    "protein",
                ),
            ),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "2"


@pytest.mark.parametrize(
    "failure", ["blocked", "forged", "omitted", "mismatched_taxon"]
)
def test_required_group_never_uses_invalid_or_blocked_value(failure: str) -> None:
    channel = declared_channel_projection(
        channel="gene_name",
        raw_field_value="alpha&#124;beta",
        source_field="gene_name",
        source_record="1",
        source_hash="hash",
        taxon="9606",
    )
    changes = {
        "blocked": {"status": "blocked"},
        "forged": {"raw_tokens": ("different",)},
        "omitted": {"raw_tokens": ("alpha&#124;beta", "different")},
        "mismatched_taxon": {"taxon": "10090"},
    }
    channel = replace(channel, multiplicity_role="required_group", **changes[failure])
    row = RawTargetRow(
        "row",
        {
            "organism": "9606",
            "target_id": "1",
            "identity_channels": channels_to_json((channel,)),
        },
        "protein",
    )
    result = classify_batch(
        (row,), snapshot=_snapshot(), provenance=PROVENANCE, run_id="fixture"
    ).rows[0]
    assert result.result.match_status == "source_unavailable"
    assert result.result.matched_target_id is None


def test_unattributed_direct_ensembl_cannot_be_ignored() -> None:
    from iuphar_target_class.matching import MatchQuery, resolve_match

    source = Provenance("provider", "record", "hash", "review")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    ensembl = "ENSG00000141510"
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "a", source),
            IdentityEdge("2", ensembl_scope, ensembl, source),
        ),
        (),
        (),
        (),
        (Coverage(gene_scope, True, source), Coverage(ensembl_scope, True, source)),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("a",)),
        CatalogTarget("2", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)),
    )
    channel = replace(
        declared_channel_projection(
            channel="gene_name",
            raw_field_value="a",
            source_field="gene_name",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role="required_group",
    )
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        (),
        extended_policy=True,
        gene_names=("a",),
        ensembl_gene_ids=(ensembl,),
        identity_channels=(channel,),
        reference_results=(
            ("gene_name", "a", reference.search(gene_scope, "a")),
            (
                "ensembl_gene",
                ensembl,
                reference.search(ensembl_scope, ensembl, stable_id=True),
            ),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


@pytest.mark.parametrize("anchor", [None, "1"])
@pytest.mark.parametrize("complete", [True, False])
def test_required_origins_intersect_reference_sets(
    anchor: str | None, complete: bool
) -> None:
    scope = Scope("gene", "gene_name", "9606", "target")
    provenance = Provenance("provider", "record", "hash", "reviewed")
    reference = ReferenceCatalog(
        tuple(
            IdentityEdge(target, scope, value, provenance)
            for target, value in (("1", "a"), ("2", "b"), ("2", "c"), ("3", "d"))
        ),
        (),
        (),
        (),
        (Coverage(scope, complete, provenance),),
        (),
        Limits(10, 10),
    )
    catalog = tuple(
        CatalogTarget(target, (), None, None, "9606", (), (), gene_names=names)
        for target, names in (("1", ("a",)), ("2", ("b", "c")), ("3", ("d",)))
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
    channels = tuple(
        replace(
            declared_channel_projection(
                channel="gene_name",
                raw_field_value=values,
                source_field="gene_name",
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group=origin,
            multiplicity_role="required_group",
        )
        for origin, values in (("first", "a|b"), ("second", "c|d"))
    )
    fields = {"organism": "9606", "identity_channels": channels_to_json(channels)}
    if anchor:
        fields["target_id"] = anchor
    row = classify_batch(
        (RawTargetRow("row", fields, "protein"),),
        snapshot=replace(snapshot, reference_catalog=reference),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    if not complete:
        assert row.result.match_status == "source_unavailable"
    elif anchor:
        assert row.result.match_status == "identity_conflict"
    else:
        assert row.result.match_status == "matched"
        assert row.result.matched_target_id == "2"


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


@pytest.mark.parametrize(
    "value",
    [r"alpha\|beta", [r"alpha\|beta"], (r"alpha\|beta",), json.dumps([r"alpha\|beta"])],
)
def test_projected_gene_name_keeps_escaped_separator(value: object) -> None:
    fields = project_target_fields(
        {"gene_name": value}, "9606", input_contract_version=KERNEL_EXTENDED_V1
    )
    channels = json.loads(fields["identity_channels"])
    channel = next(item for item in channels if item["channel"] == "gene_name")
    assert channel["source_field"] == "gene_name"
    assert channel["raw_tokens"] == [r"alpha\|beta"]
    assert channel["values"] == ["alpha|beta"]
    row = classify_batch(
        (RawTargetRow("row", fields, "protein"),),
        snapshot=_snapshot(),
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]
    assert row.result.matched_target_id == "1"


def test_projected_aliases_preserve_source_and_reject_conflicts() -> None:
    fields = project_target_fields(
        {"ensembl_gene_id": ["ENSG00000000001", "ENSG00000000002"]},
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
    )
    channel = next(
        item
        for item in json.loads(fields["identity_channels"])
        if item["channel"] == "ensembl_gene"
    )
    assert channel["source_field"] == "ensembl_gene_id"
    assert channel["values"] == ["ENSG00000000001", "ENSG00000000002"]
    with pytest.raises(ValueError, match="conflicting declared source fields"):
        project_target_fields(
            {"ensembl_gene": ["ENSG00000000001"], "ensembl_gene_id": "ENSG00000000002"},
            "9606",
            input_contract_version=KERNEL_EXTENDED_V1,
        )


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
