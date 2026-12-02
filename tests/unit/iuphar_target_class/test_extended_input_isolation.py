"""Extended input parsing preserves row isolation and literal gene names."""

import json
from dataclasses import replace

import pytest

from iuphar_target_class.bioetl_input import KERNEL_EXTENDED_V1, project_target_fields
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.identity_channels import (
    ChannelName,
    IdentityChannel,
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


_PROVIDER = Provenance("provider", "record", "hash", "review")


def _scope(namespace: str, field: str) -> Scope:
    return Scope(namespace, field, "9606", "target")


def _reference(
    edges: tuple[tuple[str, Scope, str], ...],
    *,
    complete: bool = True,
    source: Provenance = _PROVIDER,
) -> ReferenceCatalog:
    return ReferenceCatalog(
        tuple(
            IdentityEdge(target, scope, value, source) for target, scope, value in edges
        ),
        (),
        (),
        (),
        tuple(Coverage(scope, complete, source) for _, scope, _ in edges),
        (),
        Limits(10, 10),
    )


def _snapshot_for(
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


def _required_channel(
    channel: ChannelName,
    value: str,
    *,
    origin_group: str | None = None,
) -> IdentityChannel:
    projected = declared_channel_projection(
        channel=channel,
        raw_field_value=value,
        source_field=channel,
        source_record="1",
        source_hash="hash",
        taxon="9606",
    )
    if origin_group is None:
        return replace(projected, multiplicity_role="required_group")
    return replace(
        projected, multiplicity_role="required_group", origin_group=origin_group
    )


def _row(fields: dict[str, object], snapshot: IndexedSnapshot):
    return classify_batch(
        (RawTargetRow("row", fields, "protein"),),
        snapshot=snapshot,
        provenance=PROVENANCE,
        run_id="fixture",
    ).rows[0]


def _classify(fields: dict[str, object], snapshot: IndexedSnapshot):
    return _row(fields, snapshot).result


def _extended_query(**kwargs: object) -> MatchQuery:
    """Build an extended MatchQuery with the common empty scalar prefix."""
    return MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        (),
        extended_policy=True,
        **kwargs,
    )


def _snapshot() -> IndexedSnapshot:
    scope = _scope("gene", "gene_name")
    source = Provenance("fixture", "row", "hash", "accepted")
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha|beta",)),
    )
    return _snapshot_for(
        catalog,
        _reference((("1", scope, "alpha|beta"),), source=source),
    )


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
    query = _extended_query(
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


def test_required_group_text_disagrees_with_independent_name() -> None:
    """A gene_name required group must not ignore contradictory exact-name evidence."""
    from iuphar_target_class.matching import resolve_match
    from iuphar_target_class.reference_catalog import SearchResult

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
            full_names=("alpha protein",),
        ),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("other",),
            full_names=("beta",),
        ),
    )
    gene_hit = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    name_hit = SearchResult(
        status="matched",
        candidates=("2",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    query = replace(
        _extended_query(
            gene_names=("alpha",),
            identity_channels=(_required_channel("gene_name", "alpha"),),
            reference_results=(
                ("gene_name", "alpha", gene_hit),
                ("exact_name", "beta", name_hit),
            ),
            use_synonyms=False,
            ec_state="absent",
        ),
        name="beta",
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}
    assert any(item.code == "ambiguous_match" for item in result.diagnostics)


def test_required_hgnc_aliases_are_not_independent_text_disagreement() -> None:
    """OR aliases inside a required HGNC_NAME group must not become independent text."""
    from iuphar_target_class.matching import resolve_match

    ensembl = "ENSG00000141510"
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
            approved_hgnc_symbols=("AAA",),
            hgnc_names=("AAA",),
        ),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            (),
            (),
            approved_hgnc_symbols=("BBB",),
            hgnc_names=("BBB",),
        ),
    )
    ensembl_scope = _scope("ensembl", "gene_id")
    hgnc_scope = Scope("hgnc", "name", "9606", "target")
    reference = _reference(
        (
            ("1", ensembl_scope, ensembl),
            ("1", hgnc_scope, "AAA"),
            ("2", hgnc_scope, "BBB"),
        )
    )
    query = _extended_query(
        ensembl_gene_ids=(ensembl,),
        approved_hgnc_symbols=("AAA", "BBB"),
        hgnc_names=("AAA", "BBB"),
        identity_channels=(
            _required_channel("ensembl_gene", ensembl, origin_group="ids"),
            _required_channel("HGNC_NAME", "AAA|BBB", origin_group="names"),
        ),
        reference_results=(
            (
                "ensembl_gene",
                ensembl,
                reference.search(ensembl_scope, ensembl, stable_id=True),
            ),
            ("hgnc_name", "AAA", reference.search(hgnc_scope, "AAA")),
            ("hgnc_name", "BBB", reference.search(hgnc_scope, "BBB")),
        ),
    )
    # Sanity: HGNC candidates alone span both targets before group intersection.
    assert set(reference.search(hgnc_scope, "AAA").candidates) == {"1"}
    assert set(reference.search(hgnc_scope, "BBB").candidates) == {"2"}
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_required_group_requires_complete_independent_text_search() -> None:
    """Unknown independent name search must not confirm a text required-group match."""
    from iuphar_target_class.matching import resolve_match
    from iuphar_target_class.reference_catalog import SearchResult

    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha",)),
    )
    gene_hit = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    name_unknown = SearchResult(
        status="unknown",
        candidates=(),
        ledger=(),
        coverage_complete=False,
        limits_fingerprint="test",
    )
    query = replace(
        _extended_query(
            gene_names=("alpha",),
            identity_channels=(_required_channel("gene_name", "alpha"),),
            reference_results=(
                ("gene_name", "alpha", gene_hit),
                ("exact_name", "missing", name_unknown),
            ),
            use_synonyms=False,
            ec_state="absent",
        ),
        name="missing",
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_alternative_ensembl_disambiguates_required_gene_name_group() -> None:
    """Independent alternative Ensembl must constrain an ambiguous required group."""
    from iuphar_target_class.matching import resolve_match
    from iuphar_target_class.reference_catalog import SearchResult

    ensembl = "ENSG00000141510"
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha",)),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            (),
            (),
            gene_names=("beta",),
            ensembl_gene_ids=(ensembl,),
        ),
    )
    gene_alpha = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    gene_beta = SearchResult(
        status="matched",
        candidates=("2",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    ensembl_hit = SearchResult(
        status="matched",
        candidates=("2",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    gene_channel = _required_channel("gene_name", "alpha|beta", origin_group="names")
    ensembl_channel = replace(
        declared_channel_projection(
            channel="ensembl_gene",
            raw_field_value=ensembl,
            source_field="ensembl_gene",
            source_record="1",
            source_hash="hash",
            taxon="9606",
        ),
        multiplicity_role="alternative",
        origin_group="ensembl",
    )
    query = _extended_query(
        gene_names=("alpha", "beta"),
        ensembl_gene_ids=(ensembl,),
        identity_channels=(gene_channel, ensembl_channel),
        reference_results=(
            ("gene_name", "alpha", gene_alpha),
            ("gene_name", "beta", gene_beta),
            ("ensembl_gene", ensembl, ensembl_hit),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "2"


def test_strong_required_group_ignores_incomplete_independent_text() -> None:
    """Strong required Ensembl + target_id must not wait on incomplete name search."""
    from iuphar_target_class.matching import resolve_match
    from iuphar_target_class.reference_catalog import SearchResult

    ensembl = "ENSG00000141510"
    catalog = (
        CatalogTarget(
            "1", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)
        ),
    )
    ensembl_hit = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(),
        coverage_complete=True,
        limits_fingerprint="test",
    )
    name_unknown = SearchResult(
        status="unknown",
        candidates=(),
        ledger=(),
        coverage_complete=False,
        limits_fingerprint="test",
    )
    query = replace(
        _extended_query(
            ensembl_gene_ids=(ensembl,),
            identity_channels=(_required_channel("ensembl_gene", ensembl),),
            reference_results=(
                ("ensembl_gene", ensembl, ensembl_hit),
                ("exact_name", "missing", name_unknown),
            ),
            use_synonyms=False,
            ec_state="absent",
        ),
        target_id="1",
        name="missing",
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_required_group_preserves_independent_symbol_conflict() -> None:
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("alpha|beta",)),
        CatalogTarget("2", (), "OTHER", None, "9606", (), ()),
    )
    snapshot = _snapshot_for(catalog, _snapshot().reference_catalog)
    result = _classify(
        {
            "organism": "9606",
            "target_id": "1",
            "gene_symbol": "OTHER",
            "identity_channels": channels_to_json(
                (_required_channel("gene_name", "alpha&#124;beta"),)
            ),
        },
        snapshot,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


def test_required_group_keeps_symbol_conflict_without_other_anchors() -> None:
    ensembl = "ENSG00000141510"
    scope = _scope("ensembl", "gene_id")
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)),
        CatalogTarget("2", (), "OTHER", None, "9606", (), ()),
    )
    result = _classify(
        {
            "organism": "9606",
            "gene_symbol": "OTHER",
            "identity_channels": channels_to_json(
                (_required_channel("ensembl_gene", ensembl),)
            ),
        },
        _snapshot_for(catalog, _reference((("1", scope, ensembl),))),
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "symbol_conflict" in result.conflict_codes
    assert result.decision_status == "requires_review"


@pytest.mark.parametrize(
    ("entrez_target", "expected"),
    [
        ("2", "identity_conflict"),
        ("1", "not_found"),
    ],
)
def test_required_group_conflict_requires_disjoint_nonempty_hits(
    entrez_target: str, expected: str
) -> None:
    """Empty required-group hits are not conflicts; only disagreeing nonempty sets are."""
    ensembl = "ENSG00000141510"
    entrez = "7157"
    missing = "999999"
    ensembl_scope = _scope("ensembl", "gene_id")
    entrez_scope = _scope("entrez", "gene_id")
    gene_scope = _scope("gene", "gene_name")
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
            entrez_gene_ids=("7157",) if entrez_target == "1" else (),
            gene_names=("alpha",),
        ),
        CatalogTarget(
            "2",
            (),
            None,
            None,
            "9606",
            (),
            (),
            entrez_gene_ids=(entrez,) if entrez_target == "2" else (),
        ),
    )
    edges = (
        ("1", ensembl_scope, ensembl),
        (entrez_target, entrez_scope, entrez),
        ("1", gene_scope, "alpha"),
    )
    result = _classify(
        {
            "organism": "9606",
            "ec": "1.1.1.1",
            "identity_channels": channels_to_json(
                (
                    _required_channel("ensembl_gene", ensembl, origin_group="ensembl"),
                    _required_channel("entrez_gene", entrez, origin_group="entrez"),
                    _required_channel("gene_name", missing, origin_group="empty"),
                )
            ),
        },
        _snapshot_for(catalog, _reference(edges)),
    )
    assert result.match_status == expected
    assert result.matched_target_id is None
    if expected == "identity_conflict":
        assert result.decision_status == "requires_review"
        assert result.effective_class is None


def test_required_group_disambiguates_ambiguous_uniprot_anchor() -> None:
    ensembl = "ENSG00000141510"
    scope = _scope("ensembl", "gene_id")
    catalog = (
        CatalogTarget("1", ("P04637",), None, None, "9606", (), ()),
        CatalogTarget(
            "2", ("P04637",), None, None, "9606", (), (), ensembl_gene_ids=(ensembl,)
        ),
    )
    result = _classify(
        {
            "organism": "9606",
            "uniprot": "P04637",
            "identity_channels": channels_to_json(
                (_required_channel("ensembl_gene", ensembl),)
            ),
        },
        _snapshot_for(catalog, _reference((("2", scope, ensembl),))),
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
    from iuphar_target_class.matching import resolve_match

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
    query = _extended_query(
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
    fields: dict[str, object] = {
        "organism": "9606",
        "identity_channels": channels_to_json(channels),
    }
    if anchor:
        fields["target_id"] = anchor
    row = _row(fields, replace(snapshot, reference_catalog=reference))
    if not complete:
        assert row.result.match_status == "source_unavailable"
    elif anchor:
        assert row.result.match_status == "identity_conflict"
    else:
        assert row.result.match_status == "matched"
        assert row.result.matched_target_id == "2"


@pytest.mark.parametrize(
    ("raw", "expected", "keep_raw"),
    [
        ("alpha&#124;beta", "alpha|beta", False),
        (r"alpha\|beta", "alpha|beta", True),
    ],
)
def test_gene_name_escaped_pipe_matches_catalog(
    raw: str, expected: str, keep_raw: bool
) -> None:
    row = _row({"organism": "9606", "gene_name": raw}, _snapshot())
    assert row.result.matched_target_id == "1"
    assert row.validated.gene_names == (expected,)
    if keep_raw:
        assert row.validated.raw_fields["gene_name"] == raw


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
    assert _classify(fields, _snapshot()).matched_target_id == "1"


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
@pytest.mark.parametrize(
    ("field", "channel_name", "empty_attr"),
    [
        ("hgnc_name", "HGNC_NAME", "approved_hgnc_symbols"),
        ("gene_name", "gene_name", "gene_names"),
    ],
)
def test_missing_identity_field_does_not_block_direct_identity(
    marker: str,
    with_channels: bool,
    field: str,
    channel_name: ChannelName,
    empty_attr: str,
) -> None:
    fields: dict[str, object] = {"organism": "9606", "target_id": "1", field: marker}
    if with_channels:
        channel = declared_channel_projection(
            channel=channel_name,
            raw_field_value=marker,
            source_field=field,
            source_record="1",
            source_hash="a" * 64,
            taxon="9606",
        )
        fields["identity_channels"] = channels_to_json((channel,))
    row = _row(fields, _snapshot())
    assert row.result.matched_target_id == "1"
    assert getattr(row.validated, empty_attr) == ()


@pytest.mark.parametrize(
    ("field", "invalid"),
    [("ensembl_gene", "ENST00000000001"), ("entrez_gene", "HGNC:123")],
)
def test_invalid_extended_token_does_not_block_direct_identity(
    field: str, invalid: str
) -> None:
    row = _row({"organism": "9606", "target_id": "1", field: invalid}, _snapshot())
    assert row.result.matched_target_id == "1"
    assert any(d.code == "invalid_identity_token" for d in row.validated.diagnostics)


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
    channel = replace(
        declared_channel_projection(
            channel="gene_name",
            raw_field_value="alpha&#124;beta",
            source_field="gene_name",
            source_record="1",
            source_hash="a" * 64,
            taxon="9606",
        ),
        **scope,
    )
    row = _row(
        {"organism": "9606", "identity_channels": channels_to_json((channel,))},
        _snapshot(),
    )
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
