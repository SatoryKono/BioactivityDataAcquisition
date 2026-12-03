"""Extended input parsing preserves row isolation and literal gene names."""

import hashlib
import json
from dataclasses import replace

import pytest

from iuphar_target_class.bioetl_input import KERNEL_EXTENDED_V1, project_target_fields
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.identity_channels import (
    channels_to_json,
    declared_channel_projection,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation, RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, RowResult, classify_batch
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


def _reference_snapshot(
    catalog: tuple[CatalogTarget, ...], reference: ReferenceCatalog
) -> IndexedSnapshot:
    return replace(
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


@pytest.mark.parametrize("include_anchor", [False, True])
def test_required_group_preserves_independent_symbol_conflict(
    include_anchor: bool,
) -> None:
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
    fields = {
        "organism": "9606",
        "gene_symbol": "OTHER",
        "identity_channels": channels_to_json((channel,)),
    }
    if include_anchor:
        fields["target_id"] = "1"
    row = RawTargetRow(
        "row",
        fields,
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


@pytest.mark.parametrize(
    ("anchor", "complete", "expected"),
    [
        ("P12345", True, "matched"),
        (None, True, "ambiguous"),
        ("P12345", False, "source_unavailable"),
        ("Q99999", True, "source_unavailable"),
    ],
)
def test_required_gene_with_independent_hgnc_and_primary_anchor(
    anchor: str | None, complete: bool, expected: str
) -> None:
    source = Provenance("fixture", "row", "hash", "accepted")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    hgnc_scope = Scope("hgnc", "name", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("2", hgnc_scope, "OTHER", source),
        ),
        (),
        (),
        (),
        (Coverage(gene_scope, True, source), Coverage(hgnc_scope, complete, source)),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1", ("P12345",), None, None, "9606", (), (), gene_names=("alpha",)
        ),
        CatalogTarget("2", (), None, None, "9606", (), (), hgnc_names=("OTHER",)),
    )
    snapshot = _reference_snapshot(catalog, reference)
    channels = tuple(
        replace(
            declared_channel_projection(
                channel=channel,
                raw_field_value=value,
                source_field=channel,
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group=channel,
            multiplicity_role=role,
        )
        for channel, value, role in (
            ("gene_name", "alpha", "required_group"),
            ("HGNC_NAME", "OTHER", "alternative"),
        )
    )
    fields = {"organism": "9606", "identity_channels": channels_to_json(channels)}
    if anchor:
        fields["uniprot"] = anchor
    result = (
        classify_batch(
            (RawTargetRow("row", fields, "protein"),),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == expected
    assert result.matched_target_id == ("1" if expected == "matched" else None)
    if expected == "matched":
        assert "symbol_conflict" in result.conflict_codes
        assert result.decision_status == "requires_review"


@pytest.mark.parametrize(
    ("groups", "anchor", "expected", "target"),
    [
        (("a", "b"), None, "identity_conflict", None),
        (("a|b", "b"), None, "matched", "2"),
        (("a",), "P12345", "matched", "1"),
        (("c",), "P12345", "identity_conflict", None),
        (("a|b",), "P12345", "ambiguous", None),
        (("missing",), "P12345", "not_found", None),
        (("a", "b"), "Q99999", "source_unavailable", None),
    ],
)
def test_required_groups_and_ambiguous_anchors(
    groups: tuple[str, ...], anchor: str | None, expected: str, target: str | None
) -> None:
    scope = Scope("gene", "gene_name", "9606", "target")
    source = Provenance("fixture", "row", "hash", "accepted")
    reference = ReferenceCatalog(
        tuple(
            IdentityEdge(str(i), scope, value, source)
            for i, value in enumerate(("a", "b", "c"), 1)
        ),
        (),
        (),
        (),
        (Coverage(scope, True, source),),
        (),
        Limits(10, 10),
    )
    catalog = tuple(
        CatalogTarget(
            str(i),
            ("P12345",) if i < 3 else (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=(value,),
        )
        for i, value in enumerate(("a", "b", "c"), 1)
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
    channels = tuple(
        replace(
            declared_channel_projection(
                channel="gene_name",
                raw_field_value=value,
                source_field="gene_name",
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group=str(i),
            multiplicity_role="required_group",
        )
        for i, value in enumerate(groups)
    )
    fields = {"organism": "9606", "identity_channels": channels_to_json(channels)}
    if anchor:
        fields["uniprot"] = anchor
    result = (
        classify_batch(
            (RawTargetRow("row", fields, "protein"),),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == expected
    assert result.matched_target_id == target


def test_ambiguous_uniprot_does_not_hide_independent_name_conflict() -> None:
    source = Provenance("fixture", "row", "hash", "accepted")
    gene = Scope("gene", "gene_name", "9606", "target")
    name = Scope("text", "full_name", "9606", "target")
    synonym = Scope("text", "synonym", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene, "alpha", source),
            IdentityEdge("2", name, "beta", source),
        ),
        (),
        (),
        (),
        tuple(Coverage(scope, True, source) for scope in (gene, name, synonym)),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1", ("P12345",), None, None, "9606", (), (), gene_names=("alpha",)
        ),
        CatalogTarget(
            "2", ("P12345",), None, None, "9606", (), (), full_names=("beta",)
        ),
    )
    channel = replace(
        declared_channel_projection(
            channel="gene_name",
            raw_field_value="alpha",
            source_field="gene_name",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        origin_group="gene",
        multiplicity_role="required_group",
    )
    row = RawTargetRow(
        "row",
        {
            "organism": "9606",
            "uniprot": "P12345",
            "name": "beta",
            "identity_channels": channels_to_json((channel,)),
        },
        "protein",
    )
    result = (
        classify_batch(
            (row,),
            snapshot=_reference_snapshot(catalog, reference),
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None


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


@pytest.mark.parametrize(
    ("entrez_target", "complete", "expected", "target"),
    [
        ("2", True, "matched", "2"),
        ("3", True, "ambiguous", None),
        (None, True, "ambiguous", None),
        ("2", False, "source_unavailable", None),
    ],
)
def test_required_group_is_refined_by_independent_alternative(
    entrez_target: str | None, complete: bool, expected: str, target: str | None
) -> None:
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    entrez_scope = Scope("entrez", "gene_id", "9606", "target")
    source = Provenance("fixture", "row", "hash", "accepted")
    edges = [IdentityEdge(i, gene_scope, "shared", source) for i in ("1", "2")]
    if entrez_target:
        edges.append(IdentityEdge(entrez_target, entrez_scope, "123", source))
    reference = ReferenceCatalog(
        tuple(edges),
        (),
        (),
        (),
        (Coverage(gene_scope, complete, source), Coverage(entrez_scope, True, source)),
        (),
        Limits(10, 10),
    )
    catalog = tuple(
        CatalogTarget(
            i,
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("shared",) if i in ("1", "2") else (),
            entrez_gene_ids=("123",) if i == entrez_target else (),
        )
        for i in ("1", "2", "3")
    )
    snapshot = _reference_snapshot(catalog, reference)
    channels = tuple(
        replace(
            declared_channel_projection(
                channel=channel,
                raw_field_value=value,
                source_field=channel,
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group=channel,
            multiplicity_role=role,
        )
        for channel, value, role in (
            ("gene_name", "shared", "required_group"),
            ("entrez_gene", "123", "alternative"),
        )
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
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
    assert result.match_status == expected
    assert result.matched_target_id == target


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


@pytest.mark.parametrize(
    ("channel", "value", "namespace", "field", "catalog_field"),
    [
        pytest.param(
            "ensembl_gene",
            "ENSG00000141510",
            "ensembl",
            "gene_id",
            "ensembl_gene_ids",
            id="ensembl",
        ),
        pytest.param(
            "entrez_gene", "7157", "entrez", "gene_id", "entrez_gene_ids", id="entrez"
        ),
        pytest.param(
            "HGNC_NAME", "TP53", "hgnc", "name", "approved_hgnc_symbols", id="hgnc"
        ),
        pytest.param(
            "gene_name",
            "tumor protein p53",
            "gene",
            "gene_name",
            "gene_names",
            id="gene",
        ),
    ],
)
def test_component_scoped_channel_does_not_identify_complex(
    channel: str, value: str, namespace: str, field: str, catalog_field: str
) -> None:
    """An overlapping reference hit does not promote a component to its complex."""
    scope = Scope(namespace, field, "9606", "target")
    source = Provenance("fixture", "row", "hash", "accepted")
    reference = ReferenceCatalog(
        (IdentityEdge("complex", scope, value, source),),
        (),
        (),
        (),
        (Coverage(scope, True, source),),
        (),
        Limits(10, 10),
    )
    catalog = (
        replace(
            CatalogTarget("complex", (), None, None, "9606", (), ()),
            **{catalog_field: (value,)},
        ),
    )
    snapshot = replace(
        _reference_snapshot(catalog, reference), complex_ids=frozenset({"complex"})
    )

    def classify(target_type: str, target_kind: str) -> RowResult:
        fields = project_target_fields(
            {"target_id": "CHEMBL1", "target_type": target_type, channel: value},
            "9606",
            input_contract_version=KERNEL_EXTENDED_V1,
            source_record="1",
            source_hash="a" * 64,
        )
        return classify_batch(
            (RawTargetRow("row", fields, target_kind),),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        ).rows[0]

    single = classify("SINGLE PROTEIN", "protein")
    assert single.result.match_status == "matched"
    assert single.result.matched_target_id == "complex"

    complex_row = classify("PROTEIN COMPLEX", "complex")
    assert complex_row.result.input_validation_status == "valid"
    assert complex_row.result.match_status != "matched"
    assert complex_row.result.matched_target_id is None
    assert any(
        d.code == "identity_channel_scope_mismatch"
        for d in complex_row.validated.diagnostics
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


@pytest.mark.parametrize("kind", ["name", "synonym", "hgnc"])
@pytest.mark.parametrize("complete", [True, False])
def test_required_group_independent_evidence(kind: str, complete: bool) -> None:
    from iuphar_target_class import pipeline
    from iuphar_target_class.matching import MatchQuery, resolve_match

    source = Provenance("fixture", "row", "hash", "accepted")
    stable = kind == "hgnc"
    base_scope = (
        Scope("ensembl", "gene_id", "9606", "target")
        if stable
        else Scope("gene", "gene_name", "9606", "target")
    )
    other_scope = (
        Scope("hgnc", "name", "9606", "target")
        if stable
        else Scope(
            "text", "full_name" if kind == "name" else "synonym", "9606", "target"
        )
    )
    base_value = "ENSG00000141510" if stable else "alpha"
    other_value = "OTHER" if stable else "other"
    channel_name = "ensembl_gene" if stable else "gene_name"
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            ensembl_gene_ids=(base_value,) if stable else (),
            gene_names=() if stable else (base_value,),
        ),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            ("other",) if kind == "name" else (),
            ("other",) if kind == "synonym" else (),
            full_names=("other",) if kind == "name" else (),
            hgnc_names=(other_value,) if stable else (),
        ),
    )
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", base_scope, base_value, source),
            IdentityEdge("2", other_scope, other_value, source),
        ),
        (),
        (),
        (),
        (Coverage(base_scope, True, source), Coverage(other_scope, complete, source)),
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
    snapshot = replace(snapshot, reference_catalog=reference)
    channels = [
        replace(
            declared_channel_projection(
                channel=channel_name,
                raw_field_value=base_value,
                source_field=channel_name,
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            multiplicity_role="required_group",
            origin_group="base",
        )
    ]
    if stable:
        channels.append(
            replace(
                declared_channel_projection(
                    channel="HGNC_NAME",
                    raw_field_value=other_value,
                    source_field="hgnc_name",
                    source_record="1",
                    source_hash="hash",
                    taxon="9606",
                ),
                origin_group="other",
            )
        )
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "other" if kind == "name" else None,
        ("other",) if kind == "synonym" else (),
        extended_policy=True,
        ec_state="absent" if kind == "synonym" else "present",
        ensembl_gene_ids=(base_value,) if stable else (),
        gene_names=() if stable else (base_value,),
        hgnc_names=(other_value,) if stable else (),
        identity_channels=tuple(channels),
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    if not complete:
        assert result.match_status == "source_unavailable"
        assert result.matched_target_id is None
    elif stable:
        assert result.match_status == "matched"
        assert result.matched_target_id == "1"
        assert any(d.code == "symbol_conflict" for d in result.diagnostics)
        row = (
            classify_batch(
                (
                    RawTargetRow(
                        "row",
                        {
                            "organism": "9606",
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
        assert row.match_status == "matched"
        assert "symbol_conflict" in row.conflict_codes
        assert row.decision_status == "requires_review"
    elif kind == "synonym":
        # R3: uncorroborated synonym cannot overturn the required gene_name match.
        assert result.match_status == "matched"
        assert result.matched_target_id == "1"
        assert any(d.code == "text_conflict" for d in result.diagnostics)
    else:
        assert result.match_status == "ambiguous"
        assert result.matched_target_id is None


@pytest.mark.parametrize(
    ("required", "alternatives", "ambiguous_required", "conflict"),
    [
        ("ensembl_gene", ("gene_name",), False, "text_conflict"),
        ("gene_name", ("ensembl_gene", "HGNC_NAME"), False, "symbol_conflict"),
        ("HGNC_NAME", ("HGNC_NAME",), False, "symbol_conflict"),
        ("gene_name", ("ensembl_gene", "HGNC_NAME"), True, "symbol_conflict"),
        ("gene_name", ("HGNC_NAME",), True, "ambiguous_match"),
    ],
)
def test_confirmed_stable_groups_keep_conflicting_text_as_diagnostics(
    required: str,
    alternatives: tuple[str, ...],
    ambiguous_required: bool,
    conflict: str,
) -> None:
    source = Provenance("fixture", "row", "hash", "accepted")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    hgnc_scope = Scope("hgnc", "name", "9606", "target")
    name_scope = Scope("text", "full_name", "9606", "target")
    synonym_scope = Scope("text", "synonym", "9606", "target")
    ensembl = "ENSG00000141510"
    second_gene = "alpha" if ambiguous_required else "beta"
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("1", ensembl_scope, ensembl, source),
            IdentityEdge("1", hgnc_scope, "ALPHA", source),
            IdentityEdge("2", gene_scope, second_gene, source),
            IdentityEdge("2", hgnc_scope, "OTHER", source),
            IdentityEdge("2", name_scope, "beta", source),
        ),
        (),
        (),
        (),
        tuple(
            Coverage(scope, True, source)
            for scope in (
                gene_scope,
                ensembl_scope,
                hgnc_scope,
                name_scope,
                synonym_scope,
            )
        ),
        (),
        Limits(10, 10),
    )
    raw_annotation = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("family",),
        hashlib.sha256(raw_annotation.encode()).hexdigest(),
        "9606",
        raw_annotation,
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
                gene_names=("alpha",),
                ensembl_gene_ids=(ensembl,),
                hgnc_names=("ALPHA",),
            ),
            CatalogTarget(
                "2",
                (),
                None,
                None,
                "9606",
                (),
                (),
                gene_names=(second_gene,),
                hgnc_names=("OTHER",),
                full_names=("beta",),
            ),
        ),
        annotations={"1": annotation},
        family_nodes=(FamilyNode("family", (), "gpcr"),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=reference)
    values = {
        "ensembl_gene": ensembl,
        "gene_name": "alpha" if required == "gene_name" else "beta",
        "HGNC_NAME": "ALPHA" if conflict == "ambiguous_match" else "OTHER",
    }
    channels = tuple(
        replace(
            declared_channel_projection(
                channel=channel,
                raw_field_value=(
                    "ALPHA"
                    if role == "required_group" and channel == "HGNC_NAME"
                    else values[channel]
                ),
                source_field=channel,
                source_record="1",
                source_hash="hash",
                taxon="9606",
            ),
            origin_group=f"{role}:{channel}",
            multiplicity_role=role,
        )
        for channel, role in (
            (required, "required_group"),
            *((item, "alternative") for item in alternatives),
        )
    )
    fields = {"organism": "9606", "identity_channels": channels_to_json(channels)}
    if required == "HGNC_NAME":
        fields["uniprot"] = "P12345"
    if conflict == "ambiguous_match":
        fields["name"] = "beta"
    result = (
        classify_batch(
            (RawTargetRow("row", fields, "protein"),),
            snapshot=snapshot,
            provenance=PROVENANCE,
            run_id="fixture",
        )
        .rows[0]
        .result
    )
    if conflict == "ambiguous_match":
        assert result.match_status == "ambiguous"
        assert result.matched_target_id is None
    else:
        assert result.match_status == "matched"
        assert result.matched_target_id == "1"
    assert any(item.code == conflict for item in result.diagnostics)
    if conflict in {"symbol_conflict", "text_conflict"}:
        assert conflict in result.conflict_codes
        assert result.effective_class == "Receptor"
        assert result.decision_status == "requires_review"


def _annotated_snapshot(
    catalog: tuple[CatalogTarget, ...],
    reference: ReferenceCatalog,
    *,
    target_id: str = "1",
) -> IndexedSnapshot:
    raw_annotation = f'{{"id":"{target_id}","type":"gpcr"}}'
    annotation = ProviderAnnotation(
        target_id,
        "gpcr",
        ("family",),
        hashlib.sha256(raw_annotation.encode()).hexdigest(),
        "9606",
        raw_annotation,
    )
    return replace(
        IndexedSnapshot.build(
            snapshot_id="fixture",
            mapping_version="fixture",
            complete=True,
            catalog=catalog,
            annotations={target_id: annotation},
            family_nodes=(FamilyNode("family", (), "gpcr"),),
            type_to_class={"gpcr": "Receptor"},
            family_to_class={},
        ),
        reference_catalog=reference,
    )


def _channel(
    name: str,
    value: str,
    *,
    role: str,
    origin: str,
) -> object:
    return replace(
        declared_channel_projection(
            channel=name,
            raw_field_value=value,
            source_field=name,
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role=role,
        origin_group=origin,
    )


def test_stable_ensembl_keeps_match_when_alternative_gene_name_conflicts() -> None:
    """Codex 4767858056: alternative gene_name must not overturn stable ensembl."""
    source = Provenance("fixture", "row", "hash", "accepted")
    ensembl = "ENSG00000141510"
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", ensembl_scope, ensembl, source),
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("2", gene_scope, "beta", source),
        ),
        (),
        (),
        (),
        tuple(Coverage(scope, True, source) for scope in (ensembl_scope, gene_scope)),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            ensembl_gene_ids=(ensembl,),
            gene_names=("alpha",),
        ),
        CatalogTarget("2", (), None, None, "9606", (), (), gene_names=("beta",)),
    )
    snapshot = _annotated_snapshot(catalog, reference)
    channels = (
        _channel("ensembl_gene", ensembl, role="required_group", origin="ensembl"),
        _channel("gene_name", "beta", role="alternative", origin="gene"),
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "text_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


def test_joint_stable_alternatives_pin_target_before_symbol_conflict() -> None:
    """Codex 4768396089 / 4767858066: joint Ensembl∩Entrez is stable."""
    source = Provenance("fixture", "row", "hash", "accepted")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    entrez_scope = Scope("entrez", "gene_id", "9606", "target")
    hgnc_scope = Scope("hgnc", "name", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("2", gene_scope, "alpha", source),
            IdentityEdge("3", gene_scope, "alpha", source),
            IdentityEdge("1", ensembl_scope, "ENSG00000000001", source),
            IdentityEdge("2", ensembl_scope, "ENSG00000000001", source),
            IdentityEdge("1", entrez_scope, "11", source),
            IdentityEdge("3", entrez_scope, "11", source),
            IdentityEdge("2", hgnc_scope, "OTHER", source),
        ),
        (),
        (),
        (),
        tuple(
            Coverage(scope, True, source)
            for scope in (gene_scope, ensembl_scope, entrez_scope, hgnc_scope)
        ),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("alpha",),
            ensembl_gene_ids=("ENSG00000000001",),
            entrez_gene_ids=("11",),
        ),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("alpha",),
            ensembl_gene_ids=("ENSG00000000001",),
            hgnc_names=("OTHER",),
        ),
        CatalogTarget(
            "3",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("alpha",),
            entrez_gene_ids=("11",),
        ),
    )
    snapshot = _annotated_snapshot(catalog, reference)
    channels = (
        _channel("gene_name", "alpha", role="required_group", origin="gene"),
        _channel(
            "ensembl_gene", "ENSG00000000001", role="alternative", origin="ensembl"
        ),
        _channel("entrez_gene", "11", role="alternative", origin="entrez"),
        _channel("HGNC_NAME", "OTHER", role="alternative", origin="hgnc"),
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


def test_independent_name_conflict_kept_when_stable_ensembl_matches() -> None:
    """Codex 4769595389: independent name stays as text_conflict under stable match."""
    source = Provenance("fixture", "row", "hash", "accepted")
    ensembl = "ENSG00000141510"
    ensembl_scope = Scope("ensembl", "gene_id", "9606", "target")
    name_scope = Scope("text", "full_name", "9606", "target")
    synonym_scope = Scope("text", "synonym", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", ensembl_scope, ensembl, source),
            IdentityEdge("2", name_scope, "other", source),
        ),
        (),
        (),
        (),
        tuple(
            Coverage(scope, True, source)
            for scope in (ensembl_scope, name_scope, synonym_scope)
        ),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)),
        CatalogTarget(
            "2", (), None, None, "9606", ("other",), (), full_names=("other",)
        ),
    )
    snapshot = _annotated_snapshot(catalog, reference)
    channels = (
        _channel("ensembl_gene", ensembl, role="required_group", origin="ensembl"),
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "name": "other",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "text_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"
    assert result.effective_class == "Receptor"


def test_independent_name_refines_ambiguous_required_gene_name() -> None:
    """Codex 4769595403: compatible independent name may disambiguate required group."""
    source = Provenance("fixture", "row", "hash", "accepted")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    name_scope = Scope("text", "full_name", "9606", "target")
    synonym_scope = Scope("text", "synonym", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("2", gene_scope, "alpha", source),
            IdentityEdge("1", name_scope, "only-one", source),
        ),
        (),
        (),
        (),
        tuple(
            Coverage(scope, True, source)
            for scope in (gene_scope, name_scope, synonym_scope)
        ),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("alpha",),
            full_names=("only-one",),
        ),
        CatalogTarget("2", (), None, None, "9606", (), (), gene_names=("alpha",)),
    )
    snapshot = _annotated_snapshot(catalog, reference)
    channels = (_channel("gene_name", "alpha", role="required_group", origin="gene"),)
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "name": "only-one",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_uncorroborated_synonym_does_not_overturn_required_gene_name() -> None:
    """Codex 4772101097: R3 blocks uncorroborated synonym from overturning match."""
    source = Provenance("fixture", "row", "hash", "accepted")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    synonym_scope = Scope("text", "synonym", "9606", "target")
    name_scope = Scope("text", "full_name", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", gene_scope, "alpha", source),
            IdentityEdge("2", synonym_scope, "beta", source),
        ),
        (),
        (),
        (),
        tuple(
            Coverage(scope, True, source)
            for scope in (gene_scope, synonym_scope, name_scope)
        ),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha",)),
        CatalogTarget("2", (), None, None, "9606", (), ("beta",)),
    )
    snapshot = _reference_snapshot(catalog, reference)
    channels = (_channel("gene_name", "alpha", role="required_group", origin="gene"),)
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "synonyms": "beta",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_required_hgnc_keeps_match_with_conflicting_alternative_hgnc_origin() -> None:
    """Codex 4768083057: per-origin HGNC conflict stays matched with symbol_conflict."""
    source = Provenance("fixture", "row", "hash", "accepted")
    hgnc_scope = Scope("hgnc", "name", "9606", "target")
    reference = ReferenceCatalog(
        (
            IdentityEdge("1", hgnc_scope, "ALPHA", source),
            IdentityEdge("2", hgnc_scope, "BETA", source),
        ),
        (),
        (),
        (),
        (Coverage(hgnc_scope, True, source),),
        (),
        Limits(10, 10),
    )
    catalog = (
        CatalogTarget(
            "1", ("P12345",), None, None, "9606", (), (), hgnc_names=("ALPHA",)
        ),
        CatalogTarget("2", (), None, None, "9606", (), (), hgnc_names=("BETA",)),
    )
    snapshot = _annotated_snapshot(catalog, reference)
    channels = (
        _channel("HGNC_NAME", "ALPHA", role="required_group", origin="required"),
        _channel("HGNC_NAME", "BETA", role="alternative", origin="other"),
    )
    result = (
        classify_batch(
            (
                RawTargetRow(
                    "row",
                    {
                        "organism": "9606",
                        "uniprot": "P12345",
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
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"
