"""Extended candidate channels remain separate and fail closed pending resolution."""

from dataclasses import replace

import pytest

from iuphar_target_class.matching import (
    Candidate,
    CatalogTarget,
    MatchQuery,
    collect_candidates,
    resolve_match,
)
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    LedgerEntry,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
    SearchResult,
)
from iuphar_target_class import pipeline
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.normalization import validate_input

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "absent"),
        ("", "absent"),
        ("1.2.3.4", "present"),
        ("3.1.26.n2", "present"),
    ],
)
def test_pipeline_ec_state_from_normalized_input(raw, expected):
    provenance = RunProvenance(
        "s", None, None, None, "retrieved", "started", EXTENDED_POLICY_VERSION
    )
    row = validate_input(
        RawTargetRow("row", {"ec": raw, "organism": "human"}, "protein"),
        provenance=provenance,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    assert pipeline._match_query(row, snapshot).ec_state == expected


@pytest.mark.parametrize(
    ("field", "method", "value"),
    [
        ("ensembl_gene_ids", "ensembl_gene", "ENSG1"),
        ("entrez_gene_ids", "entrez_gene", "123"),
        ("approved_hgnc_symbols", "hgnc_name", "GENE1"),
        ("gene_names", "gene_name", "gene one"),
    ],
)
def test_scoped_candidate_channels_fail_closed(field, method, value):
    target = CatalogTarget("1", (), None, None, "9606", (), ())
    query = MatchQuery(None, (), None, None, "9606", None, ())
    target = replace(target, **{field: (value,)})
    query = replace(query, **{field: (value,)})
    assert collect_candidates(query, (target,)) == (Candidate("1", method),)
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None
    assert collect_candidates(replace(query, organism=None), (target,)) == ()
    assert collect_candidates(replace(query, organism="10090"), (target,)) == ()


def test_namespaces_are_not_interchangeable():
    target = CatalogTarget(
        "1", (), None, None, "9606", (), (), entrez_gene_ids=("123",)
    )
    query = MatchQuery(
        None, (), None, None, "9606", None, (), ensembl_gene_ids=("123",)
    )
    assert collect_candidates(query, (target,)) == ()


def test_hgnc_symbol_requires_human_taxon():
    target = CatalogTarget(
        "1", (), None, None, "10090", (), (), approved_hgnc_symbols=("GENE1",)
    )
    query = MatchQuery(
        None, (), None, None, "10090", None, (), approved_hgnc_symbols=("GENE1",)
    )
    assert collect_candidates(query, (target,)) == ()


def test_extended_primary_uniprot_accessions_are_independent_channels():
    """Merging UniProt hits must not hide identity_conflict under extended policy."""
    catalog = (
        CatalogTarget("1", ("P11111",), None, None, "9606", (), ()),
        CatalogTarget("2", ("P22222",), None, None, "9606", (), ()),
    )
    query = MatchQuery(
        "1",
        ("P11111", "P22222"),
        None,
        None,
        "9606",
        None,
        (),
        extended_policy=True,
    )
    extended = resolve_match(query, catalog, snapshot_complete=True)
    legacy = resolve_match(
        replace(query, extended_policy=False), catalog, snapshot_complete=True
    )
    assert extended.match_status == legacy.match_status == "identity_conflict"
    assert extended.matched_target_id is None


def test_extended_gene_id_conflict_is_not_hidden_by_explicit_target():
    catalog = (
        CatalogTarget("1", (), None, "10", "9606", (), ()),
        CatalogTarget("2", (), None, "20", "9606", (), ()),
    )
    query = MatchQuery("1", (), None, "20", "9606", None, (), extended_policy=True)

    result = resolve_match(query, catalog, snapshot_complete=True)

    assert result.match_status == "identity_conflict"
    assert result.matched_target_id is None


def test_legacy_hgnc_names_fail_closed_even_with_explicit_target():
    target = CatalogTarget("1", (), None, None, "9606", (), ())
    query = MatchQuery("1", (), None, None, "9606", None, (), hgnc_names=("OTHER",))

    result = resolve_match(query, (target,), snapshot_complete=False)

    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_extended_conflicting_uniprot_is_not_hidden_by_species_filter():
    catalog = (
        CatalogTarget("1", ("P11111",), None, None, "9606", (), ()),
        CatalogTarget("2", ("P22222",), None, None, "10090", (), ()),
    )
    query = MatchQuery(
        "1", ("P22222",), None, None, "9606", None, (), extended_policy=True
    )

    assert (
        resolve_match(query, catalog, snapshot_complete=True).match_status
        == "identity_conflict"
    )
    assert (
        resolve_match(
            replace(query, uniprot_ids=("P11111",)), catalog, snapshot_complete=True
        ).match_status
        == "matched"
    )


def test_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy():
    """approved_hgnc_symbols must not bypass HGNC_NAME evidence checks."""
    target = CatalogTarget(
        "1", (), None, None, "9606", (), (), approved_hgnc_symbols=("GENE1",)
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
        approved_hgnc_symbols=("GENE1",),
    )
    result = resolve_match(query, (target,), snapshot_complete=False)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None
    via_hgnc_names = resolve_match(
        replace(query, approved_hgnc_symbols=(), hgnc_names=("GENE1",)),
        (replace(target, approved_hgnc_symbols=(), hgnc_names=("GENE1",)),),
        snapshot_complete=False,
    )
    assert via_hgnc_names.match_status == "source_unavailable"


def test_extended_hgnc_name_unify_approved_and_hgnc_name_fields():
    """Query hgnc_names must match catalog approved_hgnc_symbols (and reverse)."""
    p = Provenance("fixture", "row", "hash", "accepted")
    scope = Scope("hgnc", "name", "9606", "target")
    ref = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(LedgerEntry(scope, "GENE1", "1", "accepted", p, "admitted"),),
        coverage_complete=True,
        limits_fingerprint="test",
    )

    def with_ref(query: MatchQuery) -> MatchQuery:
        return replace(
            query,
            reference_results=(("hgnc_name", "GENE1", ref),),
        )

    # Query via hgnc_names, catalog only on approved_hgnc_symbols.
    target_approved = CatalogTarget(
        "1", (), None, None, "9606", (), (), approved_hgnc_symbols=("GENE1",)
    )
    query_names = with_ref(
        MatchQuery(
            None,
            (),
            None,
            None,
            "9606",
            None,
            (),
            extended_policy=True,
            hgnc_names=("GENE1",),
        )
    )
    assert collect_candidates(query_names, (target_approved,)) == (
        Candidate("1", "hgnc_name"),
    )
    matched = resolve_match(query_names, (target_approved,), snapshot_complete=True)
    assert matched.match_status == "matched"
    assert matched.matched_target_id == "1"

    # Reverse: query via approved_hgnc_symbols, catalog only on hgnc_names.
    target_names = CatalogTarget(
        "1", (), None, None, "9606", (), (), hgnc_names=("GENE1",)
    )
    query_approved = with_ref(
        MatchQuery(
            None,
            (),
            None,
            None,
            "9606",
            None,
            (),
            extended_policy=True,
            approved_hgnc_symbols=("GENE1",),
        )
    )
    assert collect_candidates(query_approved, (target_names,)) == (
        Candidate("1", "hgnc_name"),
    )
    reverse = resolve_match(query_approved, (target_names,), snapshot_complete=True)
    assert reverse.match_status == "matched"
    assert reverse.matched_target_id == "1"


@pytest.mark.parametrize("method", ["exact_name", "exact_synonym"])
def test_scoped_text_indexed_and_exhaustive(method):
    p = Provenance("fixture", "row", "hash", "admitted")
    scope = Scope(
        "text", "full_name" if method == "exact_name" else "synonym", "9606", "target"
    )
    target = CatalogTarget(
        "1",
        (),
        None,
        None,
        "9606",
        ("alpha",) if method == "exact_name" else (),
        ("alpha",) if method == "exact_synonym" else (),
        full_names=("alpha",) if method == "exact_name" else (),
    )
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "alpha", p),),
        (),
        (),
        (),
        (Coverage(scope, True, p),),
        (LedgerEntry(scope, "alpha", "1", "accepted", p, "admitted"),),
        Limits(10, 10),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "alpha" if method == "exact_name" else None,
        ("alpha",) if method == "exact_synonym" else (),
        ranked_text=True,
        extended_policy=True,
        ec_state="present" if method == "exact_name" else "absent",
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    indexed = resolve_match(
        query, pipeline._shortlist(query, snapshot), snapshot_complete=True
    )
    exhaustive = resolve_match(query, snapshot.catalog, snapshot_complete=True)
    assert indexed == exhaustive
    assert indexed.match_status == "matched"
    assert ref.search(scope, "alpha") == ref.search(scope, "alpha", indexed=False)


@pytest.mark.parametrize("state", ["present", "unknown"])
def test_synonym_gate_fails_closed(state):
    target = CatalogTarget("1", (), None, None, "9606", (), ("alpha",))
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        ("alpha",),
        ranked_text=True,
        extended_policy=True,
        ec_state=state,
    )
    assert (
        resolve_match(query, (target,), snapshot_complete=True).match_status
        == "source_unavailable"
    )


def test_unscoped_synonym_coverage_is_not_species_coverage():
    p = Provenance("fixture", "row", "hash", "admitted")
    scope = Scope("text", "synonym", None, "target")
    target = CatalogTarget("1", (), None, None, "9606", (), ("alpha",))
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "alpha", p),),
        (),
        (),
        (),
        (Coverage(scope, True, p),),
        (),
        Limits(10, 10),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        ("alpha",),
        ranked_text=True,
        extended_policy=True,
        ec_state="absent",
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    assert (
        resolve_match(
            query, pipeline._shortlist(query, snapshot), snapshot_complete=True
        ).match_status
        == "source_unavailable"
    )


def test_covered_full_name_no_hit_is_not_global_source_absence():
    p = Provenance("fixture", "row", "hash", "admitted")
    scope = Scope("text", "full_name", "9606", "target")
    reference = ReferenceCatalog(
        (), (), (), (), (Coverage(scope, True, p),), (), Limits(10, 10)
    )
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "missing",
        (),
        ranked_text=True,
        extended_policy=True,
        ec_state="present",
        reference_results=(
            ("exact_name", "missing", reference.search(scope, "missing")),
        ),
    )
    assert resolve_match(query, (), snapshot_complete=False).match_status == "not_found"
    unknown = replace(query, ec_state="unknown")
    assert (
        resolve_match(unknown, (), snapshot_complete=False).match_status
        == "source_unavailable"
    )


@pytest.mark.parametrize(
    ("decision", "complete", "limits", "expected"),
    [
        ("rejected_with_proof", True, Limits(10, 10), "matched"),
        ("unresolved", True, Limits(10, 10), "source_unavailable"),
        ("rejected_with_proof", False, Limits(10, 10), "source_unavailable"),
        ("rejected_with_proof", True, Limits(1, 1), "source_unavailable"),
    ],
)
def test_full_name_exclusion_coverage_and_limits(decision, complete, limits, expected):
    p = Provenance("fixture", "row", "hash", "admitted")
    scope = Scope("text", "full_name", "9606", "target")
    target = CatalogTarget(
        "1", (), None, None, "9606", ("alpha",), (), full_names=("alpha",)
    )
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "alpha", p),),
        (),
        (),
        (),
        (Coverage(scope, complete, p),),
        (LedgerEntry(scope, "alpha", "2", decision, p, "fixture decision"),),
        limits,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "alpha",
        (),
        ranked_text=True,
        extended_policy=True,
        ec_state="present",
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    assert resolve_match(
        query, pipeline._shortlist(query, snapshot), snapshot_complete=True
    ) == resolve_match(query, snapshot.catalog, snapshot_complete=True)
    assert (
        resolve_match(query, snapshot.catalog, snapshot_complete=True).match_status
        == expected
    )


def test_independent_full_name_and_gene_name_conflict():
    p = Provenance("fixture", "row", "hash", "admitted")
    name_scope = Scope("text", "full_name", "9606", "target")
    gene_scope = Scope("gene", "gene_name", "9606", "target")
    targets = (
        CatalogTarget(
            "1", (), None, None, "9606", ("alpha",), (), full_names=("alpha",)
        ),
        CatalogTarget("2", (), None, None, "9606", (), (), gene_names=("beta",)),
    )
    ref = ReferenceCatalog(
        (
            IdentityEdge("1", name_scope, "alpha", p),
            IdentityEdge("2", gene_scope, "beta", p),
        ),
        (),
        (),
        (),
        (Coverage(name_scope, True, p), Coverage(gene_scope, True, p)),
        (),
        Limits(10, 10),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=targets,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    query = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        "alpha",
        (),
        ranked_text=True,
        extended_policy=True,
        ec_state="present",
        gene_names=("beta",),
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    indexed = resolve_match(
        query, pipeline._shortlist(query, snapshot), snapshot_complete=True
    )
    assert indexed == resolve_match(query, targets, snapshot_complete=True)
    assert indexed.match_status == "ambiguous"
