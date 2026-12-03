"""EX-006 extended direct/text matching: R1–R3 without false uniqueness."""

from __future__ import annotations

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
from iuphar_target_class.identifier_roles import (
    EXTENDED_POLICY_VERSION,
    RANKED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.normalization import validate_input

pytestmark = pytest.mark.unit

P = Provenance("fixture", "row", "hash", "accepted")


def _target(
    target_id: str,
    *,
    species: str = "9606",
    uniprot_ids: tuple[str, ...] = (),
    gene_symbol: str | None = None,
    gene_id: str | None = None,
    names: tuple[str, ...] = (),
    synonyms: tuple[str, ...] = (),
    **fields: object,
) -> CatalogTarget:
    return CatalogTarget(
        target_id,
        uniprot_ids,
        gene_symbol,
        gene_id,
        species,
        names,
        synonyms,
        **fields,
    )


def _ref(
    method: str,
    value: str,
    *,
    candidates: tuple[str, ...] = (),
    status: str = "matched",
    ledger: tuple[LedgerEntry, ...] = (),
    coverage_complete: bool = True,
) -> tuple[str, str, SearchResult]:
    return (
        method,
        value,
        SearchResult(
            status=status,
            candidates=candidates,
            ledger=ledger,
            coverage_complete=coverage_complete,
            limits_fingerprint="test",
        ),
    )


def _query(**kwargs: object) -> MatchQuery:
    base = MatchQuery(
        None,
        (),
        None,
        None,
        "9606",
        None,
        (),
        extended_policy=True,
        ec_state="absent",
    )
    return replace(base, **kwargs)


# --- T01–T10: direct namespaces, intersections, species ----------------


@pytest.mark.parametrize(
    ("field", "method", "value"),
    [
        ("ensembl_gene_ids", "ensembl_gene", "ENSG1"),
        ("entrez_gene_ids", "entrez_gene", "123"),
        ("approved_hgnc_symbols", "hgnc_name", "GENE1"),
        ("gene_names", "gene_name", "gene one"),
    ],
)
def test_t01_scoped_candidate_channels_fail_closed_without_extended(
    field, method, value
):
    target = replace(_target("1"), **{field: (value,)})
    query = replace(_query(extended_policy=False), **{field: (value,)})
    assert collect_candidates(query, (target,)) == (Candidate("1", method),)
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None
    assert collect_candidates(replace(query, organism=None), (target,)) == ()
    assert collect_candidates(replace(query, organism="10090"), (target,)) == ()


def test_t02_namespaces_are_not_interchangeable():
    target = replace(_target("1"), entrez_gene_ids=("123",))
    query = _query(ensembl_gene_ids=("123",))
    assert collect_candidates(query, (target,)) == ()


def test_t03_hgnc_symbol_requires_human_taxon():
    target = replace(_target("1", species="10090"), approved_hgnc_symbols=("GENE1",))
    query = _query(organism="10090", approved_hgnc_symbols=("GENE1",))
    assert collect_candidates(query, (target,)) == ()


def test_t04_extended_primary_uniprot_accessions_are_independent_channels():
    catalog = (
        _target("1", uniprot_ids=("P11111",)),
        _target("2", uniprot_ids=("P22222",)),
    )
    query = _query(target_id="1", uniprot_ids=("P11111", "P22222"))
    extended = resolve_match(query, catalog, snapshot_complete=True)
    legacy = resolve_match(
        replace(query, extended_policy=False), catalog, snapshot_complete=True
    )
    assert extended.match_status == legacy.match_status == "identity_conflict"
    assert extended.matched_target_id is None


def test_t05_extended_gene_id_conflict_is_not_hidden_by_explicit_target():
    catalog = (
        _target("1", gene_id="10"),
        _target("2", gene_id="20"),
    )
    result = resolve_match(
        _query(target_id="1", gene_id="20"), catalog, snapshot_complete=True
    )
    assert result.match_status == "identity_conflict"
    assert result.matched_target_id is None


def test_t06_legacy_hgnc_names_fail_closed_even_with_explicit_target():
    result = resolve_match(
        replace(
            _query(extended_policy=False, target_id="1"),
            hgnc_names=("OTHER",),
        ),
        (_target("1"),),
        snapshot_complete=False,
    )
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_t07_extended_conflicting_uniprot_is_not_hidden_by_species_filter():
    catalog = (
        _target("1", uniprot_ids=("P11111",)),
        _target("2", species="10090", uniprot_ids=("P22222",)),
    )
    assert (
        resolve_match(
            _query(target_id="1", uniprot_ids=("P22222",)),
            catalog,
            snapshot_complete=True,
        ).match_status
        == "identity_conflict"
    )
    assert (
        resolve_match(
            _query(target_id="1", uniprot_ids=("P11111",)),
            catalog,
            snapshot_complete=True,
        ).match_status
        == "matched"
    )


def test_t08_approved_hgnc_symbols_require_scoped_evidence_under_extended_policy():
    target = replace(_target("1"), approved_hgnc_symbols=("GENE1",))
    query = _query(approved_hgnc_symbols=("GENE1",))
    result = resolve_match(query, (target,), snapshot_complete=False)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_t09_extended_hgnc_name_unify_approved_and_hgnc_name_fields():
    scope = Scope("hgnc", "name", "9606", "target")
    ref = SearchResult(
        status="matched",
        candidates=("1",),
        ledger=(LedgerEntry(scope, "GENE1", "1", "accepted", P, "admitted"),),
        coverage_complete=True,
        limits_fingerprint="test",
    )

    def with_ref(query: MatchQuery) -> MatchQuery:
        return replace(query, reference_results=(("hgnc_name", "GENE1", ref),))

    target_approved = replace(_target("1"), approved_hgnc_symbols=("GENE1",))
    query_names = with_ref(_query(hgnc_names=("GENE1",)))
    assert collect_candidates(query_names, (target_approved,)) == (
        Candidate("1", "hgnc_name"),
    )
    matched = resolve_match(query_names, (target_approved,), snapshot_complete=True)
    assert matched.match_status == "matched"
    assert matched.matched_target_id == "1"

    target_names = replace(_target("1"), hgnc_names=("GENE1",))
    query_approved = with_ref(_query(approved_hgnc_symbols=("GENE1",)))
    reverse = resolve_match(query_approved, (target_names,), snapshot_complete=True)
    assert reverse.match_status == "matched"
    assert reverse.matched_target_id == "1"


def test_t10_stable_intersection_and_permutation_are_deterministic():
    catalog = (
        replace(_target("a"), ensembl_gene_ids=("e",)),
        replace(_target("b"), ensembl_gene_ids=("e",), entrez_gene_ids=("n",)),
        replace(_target("c"), entrez_gene_ids=("n",)),
    )
    query = _query(
        ensembl_gene_ids=("e",),
        entrez_gene_ids=("n",),
        reference_results=(
            _ref("ensembl_gene", "e", candidates=("a", "b")),
            _ref("entrez_gene", "n", candidates=("b", "c")),
        ),
    )
    forward = resolve_match(query, catalog, snapshot_complete=False)
    reverse = resolve_match(query, tuple(reversed(catalog)), snapshot_complete=False)
    assert forward == reverse
    assert forward.match_status == "matched"
    assert forward.matched_target_id == "b"


# --- T11–T16: namespace / version / isoform / multiplicity / scope ------


def test_t11_ensembl_token_in_entrez_channel_does_not_match_as_entrez():
    """Matcher keeps entrez and ensembl namespaces disjoint (EX-004 T11 at resolve)."""
    catalog = (
        replace(_target("entrez-hit"), entrez_gene_ids=("309262",)),
        replace(_target("ensembl-hit"), ensembl_gene_ids=("ENSRNOG00000057814",)),
    )
    result = resolve_match(
        _query(
            entrez_gene_ids=("309262",),
            reference_results=(
                _ref("entrez_gene", "309262", candidates=("entrez-hit",)),
                # Malformed Ensembl token must not be treated as Entrez evidence.
                _ref(
                    "entrez_gene",
                    "ENSRNOG00000057814",
                    candidates=(),
                    status="no_hit",
                ),
            ),
        ),
        catalog,
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "entrez-hit"
    assert result.matched_target_id != "ensembl-hit"


def test_t12_ensembl_version_is_stripped_before_match_key():
    """Versioned Ensembl is matched on the canonical gene id, not the version suffix."""
    from iuphar_target_class.identifier_normalization import parse_ensembl_gene

    parsed = parse_ensembl_gene("ENSG00000000001.4")
    assert parsed.value == "ENSG00000000001"
    assert parsed.version == "4"
    target = replace(_target("1"), ensembl_gene_ids=(parsed.value,))
    result = resolve_match(
        _query(
            ensembl_gene_ids=(parsed.value,),
            reference_results=(_ref("ensembl_gene", parsed.value, candidates=("1",)),),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    # Raw versioned token is not an alternate catalog key.
    raw_miss = resolve_match(
        _query(
            ensembl_gene_ids=("ENSG00000000001.4",),
            reference_results=(
                _ref(
                    "ensembl_gene",
                    "ENSG00000000001.4",
                    candidates=(),
                    status="no_hit",
                ),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert raw_miss.match_status == "not_found"
    assert raw_miss.matched_target_id is None


def test_t13_uniprot_isoform_does_not_silently_equal_base_accession():
    """Isoform accession stays distinct from the base UniProt primary channel."""
    from iuphar_target_class.identifier_normalization import parse_uniprot_isoform

    isoform = parse_uniprot_isoform("P12345-2")
    assert isoform.value == "P12345"
    assert isoform.isoform_suffix == "-2"
    base = _target("base", uniprot_ids=("P12345",))
    isoform_row = _target("iso", uniprot_ids=("P12345-2",))
    # Exact primary-channel match: isoform query hits only the isoform row.
    hit = resolve_match(
        _query(uniprot_ids=("P12345-2",)),
        (base, isoform_row),
        snapshot_complete=True,
    )
    assert hit.match_status == "matched"
    assert hit.matched_target_id == "iso"
    # Base accession does not pull the isoform row through silent suffix strip.
    base_hit = resolve_match(
        _query(uniprot_ids=("P12345",)),
        (base, isoform_row),
        snapshot_complete=True,
    )
    assert base_hit.match_status == "matched"
    assert base_hit.matched_target_id == "base"


def test_t14_alias_multiplicity_within_one_target_is_or():
    """Multiple aliases of one target are OR alternatives, not AND requirements."""
    target = replace(
        _target("1"),
        ensembl_gene_ids=("ENSG00000000001", "ENSG00000000002"),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("ENSG00000000002",),
            reference_results=(
                _ref("ensembl_gene", "ENSG00000000002", candidates=("1",)),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_t15_independent_required_channels_remain_and():
    """Distinct stable namespaces stay AND: disagreeing targets are identity_conflict."""
    catalog = (
        replace(_target("a"), ensembl_gene_ids=("ENSG00000000001",)),
        replace(_target("b"), entrez_gene_ids=("123",)),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("ENSG00000000001",),
            entrez_gene_ids=("123",),
            reference_results=(
                _ref("ensembl_gene", "ENSG00000000001", candidates=("a",)),
                _ref("entrez_gene", "123", candidates=("b",)),
            ),
            evidence_origins=(
                ("ensembl_gene", "ENSG00000000001", "src-ensembl"),
                ("entrez_gene", "123", "src-entrez"),
            ),
        ),
        catalog,
        snapshot_complete=True,
    )
    assert result.match_status == "identity_conflict"
    assert result.matched_target_id is None


def test_t16_component_scope_does_not_promote_complex_identity():
    """Component-scoped Ensembl hit stays on the component, never the complex row."""
    complex_row = _target("complex", names=("receptor complex",), uniprot_ids=())
    component = replace(
        _target("comp"),
        ensembl_gene_ids=("ENSG00000000001",),
        uniprot_ids=("P99999",),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("ENSG00000000001",),
            reference_results=(
                _ref("ensembl_gene", "ENSG00000000001", candidates=("comp",)),
            ),
        ),
        (complex_row, component),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "comp"
    assert result.matched_target_id != "complex"


# --- T17–T20: alternatives vs components / complex ---------------------


def test_t17_alternative_accessions_of_one_target_are_or():
    target = _target("1", uniprot_ids=("P11111", "P22222"))
    query = _query(uniprot_ids=("P11111", "P22222"))
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_t18_component_ids_do_not_identify_the_complex():
    complex_row = _target("complex", names=("receptor complex",))
    component = replace(_target("comp"), ensembl_gene_ids=("ENSG1",))
    query = _query(
        ensembl_gene_ids=("ENSG1",),
        reference_results=(_ref("ensembl_gene", "ENSG1", candidates=("comp",)),),
    )
    result = resolve_match(query, (complex_row, component), snapshot_complete=True)
    assert result.matched_target_id == "comp"
    assert result.matched_target_id != "complex"


def test_t19_disjoint_stable_sets_are_identity_conflict():
    catalog = (
        replace(_target("1"), ensembl_gene_ids=("e1",)),
        replace(_target("2"), entrez_gene_ids=("n2",)),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            entrez_gene_ids=("n2",),
            reference_results=(
                _ref("ensembl_gene", "e1", candidates=("1",)),
                _ref("entrez_gene", "n2", candidates=("2",)),
            ),
        ),
        catalog,
        snapshot_complete=True,
    )
    assert result.match_status == "identity_conflict"
    assert result.matched_target_id is None


def test_t20_empty_index_hit_is_not_identity_conflict():
    target = replace(_target("1"), ensembl_gene_ids=("e1",))
    result = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            entrez_gene_ids=("missing",),
            reference_results=(
                _ref("ensembl_gene", "e1", candidates=("1",)),
                _ref("entrez_gene", "missing", candidates=(), status="no_hit"),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


# --- T21–T26 / T80: gene-only, synonym-only, EC gate --------------------


def test_t21_gene_only_matches_without_second_identifier():
    target = replace(_target("1"), gene_names=("tumor protein p53",))
    query = _query(
        gene_names=("tumor protein p53",),
        reference_results=(_ref("gene_name", "tumor protein p53", candidates=("1",)),),
    )
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert result.match_method == ("gene_name",)


def test_t22_valid_ec_does_not_block_gene_only():
    target = replace(_target("1"), gene_names=("kinase",))
    query = _query(
        gene_names=("kinase",),
        use_synonyms=False,  # valid EC present in pipeline → synonyms off
        reference_results=(_ref("gene_name", "kinase", candidates=("1",)),),
    )
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_t23_synonym_only_accepted_when_ec_absent_and_no_other_option():
    target = _target("1", synonyms=("alias-x",))
    query = _query(synonyms=("alias-x",), use_synonyms=True)
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "exact_synonym" in result.match_method
    assert not any(item.code == "text_only" for item in result.diagnostics)
    incomplete = resolve_match(query, (target,), snapshot_complete=False)
    assert incomplete.match_status == "source_unavailable"
    assert incomplete.matched_target_id is None


def test_t24_synonym_blocked_when_use_synonyms_false_valid_ec():
    target = _target("1", synonyms=("alias-x",))
    query = _query(synonyms=("alias-x",), use_synonyms=False)
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "not_found"
    assert result.matched_target_id is None
    assert collect_candidates(query, (target,)) == ()


def test_t25_exact_name_alone_is_admissible_text_match():
    target = _target(
        "1", names=("full receptor name",), full_names=("full receptor name",)
    )
    query = _query(name="full receptor name", ranked_text=True)
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    incomplete = resolve_match(query, (target,), snapshot_complete=False)
    assert incomplete.match_status == "source_unavailable"
    assert incomplete.matched_target_id is None


def test_t26_unavailable_ec_is_not_absent_for_synonym_gate():
    # Pipeline maps unavailable → use_synonyms=False via synonym_allowed_for_ec_state.
    target = _target("1", synonyms=("alias-x",))
    blocked = resolve_match(
        _query(synonyms=("alias-x",), use_synonyms=False),
        (target,),
        snapshot_complete=True,
    )
    allowed = resolve_match(
        _query(synonyms=("alias-x",), use_synonyms=True),
        (target,),
        snapshot_complete=True,
    )
    assert blocked.match_status == "not_found"
    assert allowed.match_status == "matched"


def test_t80_gene_only_does_not_require_second_id_or_manual_review_flag():
    target = replace(_target("1"), gene_names=("unique gene",))
    result = resolve_match(
        _query(
            gene_names=("unique gene",),
            reference_results=(_ref("gene_name", "unique gene", candidates=("1",)),),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert not any("requires_review" in item.code for item in result.diagnostics)


# --- T27–T33: origin, text conflict, exclusion, circular family --------


def test_t27_same_origin_hgnc_name_and_gene_name_are_one_evidence_unit():
    target = replace(
        _target("1"),
        approved_hgnc_symbols=("GENE1",),
        gene_names=("gene one",),
    )
    query = _query(
        approved_hgnc_symbols=("GENE1",),
        gene_names=("gene one",),
        evidence_origins=(
            ("hgnc_name", "GENE1", "src-a"),
            ("gene_name", "gene one", "src-a"),
        ),
        reference_results=(
            _ref("hgnc_name", "GENE1", candidates=("1",)),
            _ref("gene_name", "gene one", candidates=("1",)),
        ),
    )
    result = resolve_match(query, (target,), snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_t28_independent_text_conflict_is_not_hidden_by_channel_order():
    catalog = (
        replace(_target("1"), approved_hgnc_symbols=("AAA",), gene_names=("name-a",)),
        replace(_target("2"), approved_hgnc_symbols=("BBB",), gene_names=("name-b",)),
    )
    # Independent origins disagree on a singleton: channel order must not pick AAA.
    query = _query(
        approved_hgnc_symbols=("AAA",),
        gene_names=("name-b",),
        evidence_origins=(
            ("hgnc_name", "AAA", "o1"),
            ("gene_name", "name-b", "o2"),
        ),
        reference_results=(
            _ref("hgnc_name", "AAA", candidates=("1",)),
            _ref("gene_name", "name-b", candidates=("2",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}
    assert any(item.code == "text_conflict" for item in result.diagnostics)
    # AND narrowing remains valid when one independent channel is multi-hit.
    narrowed = resolve_match(
        _query(
            approved_hgnc_symbols=("AAA",),
            gene_names=("shared",),
            evidence_origins=(
                ("hgnc_name", "AAA", "o1"),
                ("gene_name", "shared", "o2"),
            ),
            reference_results=(
                _ref("hgnc_name", "AAA", candidates=("1",)),
                _ref("gene_name", "shared", candidates=("1", "2")),
            ),
        ),
        (
            replace(
                _target("1"), approved_hgnc_symbols=("AAA",), gene_names=("shared",)
            ),
            replace(_target("2"), gene_names=("shared",)),
        ),
        snapshot_complete=True,
    )
    assert narrowed.match_status == "matched"
    assert narrowed.matched_target_id == "1"


def test_t29_strong_set_is_not_replaced_by_foreign_text_candidate():
    catalog = (
        _target("1", uniprot_ids=("P11111",), gene_symbol="SYM1"),
        replace(_target("2"), gene_names=("foreign",)),
    )
    query = _query(
        uniprot_ids=("P11111",),
        gene_names=("foreign",),
        reference_results=(_ref("gene_name", "foreign", candidates=("2",)),),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert any(item.code == "text_conflict" for item in result.diagnostics)


def test_t30_unresolved_exclusion_blocks_unique_match():
    target = replace(_target("1"), ensembl_gene_ids=("e1",))
    ledger = (
        LedgerEntry(
            Scope("ensembl", "gene_id", "9606", "target"),
            "e1",
            "2",
            "unresolved",
            P,
            "pending",
        ),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            reference_results=(
                _ref(
                    "ensembl_gene",
                    "e1",
                    candidates=("1",),
                    ledger=ledger,
                ),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_t31_rejected_with_proof_alternative_does_not_block():
    target = replace(_target("1"), ensembl_gene_ids=("e1",))
    ledger = (
        LedgerEntry(
            Scope("ensembl", "gene_id", "9606", "target"),
            "e1",
            "2",
            "rejected_with_proof",
            P,
            "incompatible",
        ),
    )
    result = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            reference_results=(
                _ref(
                    "ensembl_gene",
                    "e1",
                    candidates=("1",),
                    ledger=ledger,
                ),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


def test_t32_text_narrows_strong_multi_set_without_first_hit():
    catalog = (
        _target("1", uniprot_ids=("Pshared",), names=("alpha",), full_names=("alpha",)),
        _target("2", uniprot_ids=("Pshared",), names=("beta",), full_names=("beta",)),
    )
    query = _query(uniprot_ids=("Pshared",), name="beta", ranked_text=True)
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "2"
    assert result == resolve_match(
        query, tuple(reversed(catalog)), snapshot_complete=True
    )


def test_t33_circular_family_assertion_is_not_identity_evidence():
    # Matcher has no family channel: family-only stubs cannot invent a match.
    family_only = _target("1", names=(), synonyms=())
    query = _query(name=None, synonyms=())
    result = resolve_match(query, (family_only,), snapshot_complete=True)
    assert result.match_status == "not_found"
    assert result.matched_target_id is None


def test_t34_duplicate_same_origin_value_is_one_evidence_unit():
    """T34: repeating the same origin+value does not invent a second confirmation."""
    target = replace(_target("1"), ensembl_gene_ids=("ENSG00000000001",))
    result = resolve_match(
        _query(
            ensembl_gene_ids=("ENSG00000000001", "ENSG00000000001"),
            evidence_origins=(
                ("ensembl_gene", "ENSG00000000001", "src-a"),
                ("ensembl_gene", "ENSG00000000001", "src-a"),
            ),
            reference_results=(
                _ref("ensembl_gene", "ENSG00000000001", candidates=("1",)),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert result.match_method.count("ensembl_gene") == 1


def test_t35_escaped_delimiter_does_not_split_into_false_ids():
    """T35: escaped pipe stays one token; matching uses the decoded single value."""
    from iuphar_target_class.identifier_normalization import (
        decode_token_escapes,
        split_tokens,
    )

    tokens = split_tokens(r"gene\|alias")
    assert tokens == (r"gene\|alias",)
    decoded = decode_token_escapes(tokens[0])
    assert decoded == "gene|alias"
    target = replace(_target("1"), gene_names=(decoded,))
    result = resolve_match(
        _query(
            gene_names=(decoded,),
            evidence_origins=(("gene_name", decoded, "src-a"),),
            reference_results=(_ref("gene_name", decoded, candidates=("1",)),),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    # Unescaped pipe would invent two tokens — must not match the single catalog name.
    forged = resolve_match(
        _query(
            gene_names=("gene", "alias"),
            reference_results=(
                _ref("gene_name", "gene", candidates=(), status="no_hit"),
                _ref("gene_name", "alias", candidates=(), status="no_hit"),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert forged.match_status == "not_found"
    assert forged.matched_target_id is None


# --- T52 / T61 / T74–T75: CALM, coverage, symbol conflict --------------


def test_t52_calm_symbols_are_not_accepted_when_ledger_blocks():
    target = replace(_target("2351"), approved_hgnc_symbols=("CALM1",))
    ledger = (
        LedgerEntry(
            Scope("hgnc", "name", "9606", "target"),
            "CALM1",
            "2351",
            "unresolved",
            P,
            "CALM symbol conflicts with CTSL gene_name; independent review required",
        ),
    )
    result = resolve_match(
        _query(
            approved_hgnc_symbols=("CALM1",),
            reference_results=(
                _ref(
                    "hgnc_name",
                    "CALM1",
                    candidates=("2351",),
                    ledger=ledger,
                    coverage_complete=True,
                ),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_t61_incomplete_coverage_is_source_unavailable_not_not_found():
    target = replace(_target("1"), gene_names=("partial",))
    result = resolve_match(
        _query(
            gene_names=("partial",),
            reference_results=(
                _ref(
                    "gene_name",
                    "partial",
                    candidates=("1",),
                    coverage_complete=False,
                ),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_t74_strong_match_keeps_identity_with_symbol_conflict():
    catalog = (
        _target("1", uniprot_ids=("P11111",), gene_symbol="KEEP"),
        replace(_target("2"), approved_hgnc_symbols=("OTHER",)),
    )
    query = _query(
        uniprot_ids=("P11111",),
        approved_hgnc_symbols=("OTHER",),
        reference_results=(_ref("hgnc_name", "OTHER", candidates=("2",)),),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert any(item.code == "symbol_conflict" for item in result.diagnostics)


def test_t75_rejected_and_unresolved_alternatives_are_distinguished():
    target = replace(_target("1"), ensembl_gene_ids=("e1",))
    rejected = LedgerEntry(
        Scope("ensembl", "gene_id", "9606", "target"),
        "e1",
        "2",
        "rejected_with_proof",
        P,
        "proof",
    )
    unresolved = replace(rejected, decision="unresolved", reason="pending")
    ok = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            reference_results=(
                _ref("ensembl_gene", "e1", candidates=("1",), ledger=(rejected,)),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    blocked = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            reference_results=(
                _ref("ensembl_gene", "e1", candidates=("1",), ledger=(unresolved,)),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert ok.matched_target_id == "1"
    assert blocked.match_status == "source_unavailable"


def test_resource_limit_does_not_truncate_to_matched():
    target = replace(_target("1"), ensembl_gene_ids=("e1",))
    result = resolve_match(
        _query(
            ensembl_gene_ids=("e1",),
            reference_results=(
                _ref("ensembl_gene", "e1", candidates=("1",), status="resource_limit"),
            ),
        ),
        (target,),
        snapshot_complete=True,
    )
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_incomplete_snapshot_without_hits_is_source_unavailable():
    result = resolve_match(_query(), (_target("1"),), snapshot_complete=False)
    assert result.match_status == "source_unavailable"


def test_complete_snapshot_without_hits_is_not_found():
    result = resolve_match(_query(), (_target("1"),), snapshot_complete=True)
    assert result.match_status == "not_found"


def test_r3_uncorroborated_synonym_does_not_narrow_other_text_options():
    catalog = (
        _target("1", names=("shared",), synonyms=("alias-2",), full_names=("shared",)),
        _target("2", names=("shared",), synonyms=("alias-2",), full_names=("shared",)),
    )
    query = _query(
        name="shared", synonyms=("alias-2",), use_synonyms=True, ranked_text=True
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_same_origin_alternatives_do_not_fake_symbol_conflict():
    catalog = (
        replace(_target("1"), approved_hgnc_symbols=("KEEP",), gene_names=("keep",)),
        replace(_target("2"), approved_hgnc_symbols=("OTHER",)),
    )
    query = _query(
        approved_hgnc_symbols=("OTHER",),
        gene_names=("keep",),
        name="keep-name",
        ranked_text=True,
        evidence_origins=(
            ("hgnc_name", "OTHER", "src"),
            ("gene_name", "keep", "src"),
        ),
        reference_results=(
            _ref("hgnc_name", "OTHER", candidates=("2",)),
            _ref("gene_name", "keep", candidates=("1",)),
        ),
    )
    # Catalog target 1 also exposes the exact name used below.
    catalog = (
        replace(
            _target("1"),
            approved_hgnc_symbols=("KEEP",),
            gene_names=("keep",),
            names=("keep-name",),
            full_names=("keep-name",),
        ),
        replace(_target("2"), approved_hgnc_symbols=("OTHER",)),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert not any(item.code == "symbol_conflict" for item in result.diagnostics)


def test_outside_pool_text_keeps_strong_multi_set_ambiguous():
    catalog = (
        _target("1", uniprot_ids=("Pshared",), names=("alpha",), full_names=("alpha",)),
        _target("2", uniprot_ids=("Pshared",), names=("beta",), full_names=("beta",)),
        replace(_target("3"), gene_names=("outside",)),
    )
    query = _query(
        uniprot_ids=("Pshared",),
        name="alpha",
        gene_names=("outside",),
        ranked_text=True,
        reference_results=(_ref("gene_name", "outside", candidates=("3",)),),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) >= {"1", "2", "3"}
    assert any(item.code == "text_conflict" for item in result.diagnostics)


def test_per_value_origins_keep_independent_gene_name_constraints():
    """Codex P2: do not collapse multiple gene_name values onto one origin."""
    catalog = (
        replace(
            _target("1"),
            approved_hgnc_symbols=("KEEP",),
            gene_names=("alpha",),
            names=("solo",),
            full_names=("solo",),
        ),
        replace(
            _target("2"),
            approved_hgnc_symbols=("H",),
            gene_names=("beta",),
        ),
    )
    query = _query(
        approved_hgnc_symbols=("H",),
        gene_names=("alpha", "beta"),
        name="solo",
        ranked_text=True,
        evidence_origins=(
            ("gene_name", "alpha", "a"),
            ("gene_name", "beta", "b"),
            ("hgnc_name", "H", "a"),
        ),
        reference_results=(
            _ref("gene_name", "alpha", candidates=("1",)),
            _ref("gene_name", "beta", candidates=("2",)),
            _ref("hgnc_name", "H", candidates=("2",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_same_origin_text_does_not_narrow_strong_multi_set():
    """Codex P2: same-origin gene_name must not AND-narrow a strong multi-set."""
    catalog = (
        replace(_target("1"), ensembl_gene_ids=("ENSG1",), gene_names=("alpha",)),
        replace(_target("2"), ensembl_gene_ids=("ENSG1",), gene_names=("other",)),
    )
    query = _query(
        ensembl_gene_ids=("ENSG1",),
        gene_names=("alpha",),
        evidence_origins=(
            ("ensembl_gene", "ENSG1", "src"),
            ("gene_name", "alpha", "src"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG1", candidates=("1", "2")),
            _ref("gene_name", "alpha", candidates=("1",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_independent_origin_text_may_narrow_strong_multi_set():
    catalog = (
        replace(_target("1"), ensembl_gene_ids=("ENSG1",), gene_names=("alpha",)),
        replace(_target("2"), ensembl_gene_ids=("ENSG1",), gene_names=("other",)),
    )
    query = _query(
        ensembl_gene_ids=("ENSG1",),
        gene_names=("alpha",),
        evidence_origins=(
            ("ensembl_gene", "ENSG1", "strong"),
            ("gene_name", "alpha", "text"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG1", candidates=("1", "2")),
            _ref("gene_name", "alpha", candidates=("1",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"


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


def test_escaped_gene_name_origin_matches_decoded_query_value():
    """Codex P2: gene_name escapes must not drop same-origin evidence."""
    catalog = (
        replace(_target("1"), entrez_gene_ids=("123",), gene_names=("alpha|beta",)),
        replace(_target("2"), entrez_gene_ids=("123",)),
    )
    query = _query(
        entrez_gene_ids=("123",),
        gene_names=("alpha|beta",),
        evidence_origins=(
            ("entrez_gene", "123", "src"),
            ("gene_name", r"alpha\|beta", "src"),
        ),
        reference_results=(
            _ref("entrez_gene", "123", candidates=("1", "2")),
            _ref("gene_name", "alpha|beta", candidates=("1",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_raw_entrez_token_origin_matches_normalized_query_value():
    """Codex P2: GeneID: prefix must not drop same-origin strong evidence."""
    catalog = (
        replace(_target("1"), entrez_gene_ids=("123",), gene_names=("alpha",)),
        replace(_target("2"), entrez_gene_ids=("123",), gene_names=("other",)),
    )
    query = _query(
        entrez_gene_ids=("123",),
        gene_names=("alpha",),
        evidence_origins=(
            ("entrez_gene", "GeneID:123", "src"),
            ("gene_name", "alpha", "src"),
        ),
        reference_results=(
            _ref("entrez_gene", "123", candidates=("1", "2")),
            _ref("gene_name", "alpha", candidates=("1",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_same_origin_strong_channels_are_or_not_and():
    """Codex P2: ensembl+entrez same origin must OR before uniqueness."""
    catalog = (
        replace(
            _target("1"), ensembl_gene_ids=("ENSG00000000001",), entrez_gene_ids=("1",)
        ),
        replace(
            _target("2"), ensembl_gene_ids=("ENSG00000000001",), entrez_gene_ids=("2",)
        ),
    )
    query = _query(
        ensembl_gene_ids=("ENSG00000000001",),
        entrez_gene_ids=("2",),
        evidence_origins=(
            ("ensembl_gene", "ENSG00000000001", "src"),
            ("entrez_gene", "2", "src"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG00000000001", candidates=("1", "2")),
            _ref("entrez_gene", "2", candidates=("2",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_independent_strong_channels_still_and():
    catalog = (
        replace(
            _target("1"), ensembl_gene_ids=("ENSG00000000001",), entrez_gene_ids=("1",)
        ),
        replace(
            _target("2"), ensembl_gene_ids=("ENSG00000000001",), entrez_gene_ids=("2",)
        ),
    )
    query = _query(
        ensembl_gene_ids=("ENSG00000000001",),
        entrez_gene_ids=("2",),
        evidence_origins=(
            ("ensembl_gene", "ENSG00000000001", "a"),
            ("entrez_gene", "2", "b"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG00000000001", candidates=("1", "2")),
            _ref("entrez_gene", "2", candidates=("2",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "2"


def test_scoped_text_limit_blocks_strong_multi_set_narrowing():
    """Codex P2: resource_limit text must not narrow a strong multi-set."""
    catalog = (
        replace(
            _target("1"), ensembl_gene_ids=("ENSG00000000001",), full_names=("alpha",)
        ),
        replace(
            _target("2"), ensembl_gene_ids=("ENSG00000000001",), full_names=("beta",)
        ),
    )
    query = _query(
        ensembl_gene_ids=("ENSG00000000001",),
        name="alpha",
        ranked_text=True,
        reference_results=(
            _ref("ensembl_gene", "ENSG00000000001", candidates=("1", "2")),
            _ref(
                "exact_name",
                "alpha",
                candidates=("1",),
                status="resource_limit",
                coverage_complete=False,
            ),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    assert result.matched_target_id is None


def test_unknown_ec_keeps_name_as_synonym_source_unavailable():
    """Codex P2: name-as-synonym cannot be ruled out when EC is unknown."""
    catalog = (_target("1", synonyms=("alias",)),)
    query = _query(
        name="alias",
        synonyms=(),
        ranked_text=True,
        ec_state="unknown",
        reference_results=(_ref("exact_name", "alias", status="no_hit"),),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "source_unavailable"
    matched = resolve_match(
        replace(
            query,
            ec_state="absent",
            reference_results=(
                _ref("exact_name", "alias", status="no_hit"),
                _ref("exact_synonym", "alias", candidates=("1",)),
            ),
        ),
        catalog,
        snapshot_complete=True,
    )
    assert matched.match_status == "matched"
    assert matched.matched_target_id == "1"


def test_repeated_value_keeps_all_independent_origins():
    """Codex P2: same gene_name in origins a and b must not drop b."""
    catalog = (
        replace(_target("1"), gene_names=("alpha",)),
        replace(
            _target("2"),
            approved_hgnc_symbols=("H",),
            full_names=("shared",),
        ),
    )
    query = _query(
        gene_names=("alpha",),
        approved_hgnc_symbols=("H",),
        name="shared",
        ranked_text=True,
        evidence_origins=(
            ("gene_name", "alpha", "a"),
            ("gene_name", "alpha", "b"),
            ("hgnc_name", "H", "a"),
        ),
        reference_results=(
            _ref("gene_name", "alpha", candidates=("1",)),
            _ref("hgnc_name", "H", candidates=("2",)),
            _ref("exact_name", "shared", candidates=("2",)),
            _ref("exact_synonym", "shared", status="no_hit"),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_same_origin_strong_and_text_is_not_symbol_conflict():
    """Codex P2: HGNC_NAME disagreeing with same-origin ensembl is not independent."""
    catalog = (
        replace(_target("1"), ensembl_gene_ids=("ENSG00000000001",)),
        replace(_target("2"), approved_hgnc_symbols=("OTHER",)),
    )
    query = _query(
        ensembl_gene_ids=("ENSG00000000001",),
        approved_hgnc_symbols=("OTHER",),
        evidence_origins=(
            ("ensembl_gene", "ENSG00000000001", "src"),
            ("hgnc_name", "OTHER", "src"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG00000000001", candidates=("1",)),
            _ref("hgnc_name", "OTHER", candidates=("2",)),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert not any(item.code == "symbol_conflict" for item in result.diagnostics)


def test_species_identity_conflict_preserves_uniprot_method():
    """Codex P2: identity_conflict must keep uniprot_xref in match_method."""
    catalog = (
        _target("1", uniprot_ids=("P11111",)),
        _target("2", species="10090", uniprot_ids=("P22222",)),
    )
    result = resolve_match(
        _query(target_id="1", uniprot_ids=("P22222",)),
        catalog,
        snapshot_complete=True,
    )
    assert result.match_status == "identity_conflict"
    assert set(result.candidate_target_ids) == {"1", "2"}
    assert "explicit_target_id" in result.match_method
    assert "uniprot_xref" in result.match_method


def test_multi_uniprot_keeps_value_level_origins_for_text_exclusion():
    """Codex P2: multi UniProt must not collapse origins to the method name."""
    catalog = (
        _target("1", uniprot_ids=("P11111", "P22222"), gene_names=("alpha",)),
        _target("2", uniprot_ids=("P11111", "P22222")),
    )
    query = _query(
        uniprot_ids=("P11111", "P22222"),
        gene_names=("alpha",),
        evidence_origins=(
            ("uniprot_xref", "P11111", "src"),
            ("uniprot_xref", "P22222", "src"),
            ("gene_name", "alpha", "src"),
        ),
        reference_results=(_ref("gene_name", "alpha", candidates=("1",)),),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_uniprot_no_hit_accession_does_not_exclude_independent_text():
    """Codex P2: absent UniProt accession must not donate its origin to exclusion."""
    catalog = (
        replace(_target("1", uniprot_ids=("P11111",)), full_names=("alpha",)),
        _target("2", uniprot_ids=("P11111",), gene_names=("beta",)),
    )
    query = _query(
        uniprot_ids=("P11111", "P22222"),
        gene_names=("beta",),
        name="alpha",
        ranked_text=True,
        evidence_origins=(
            ("uniprot_xref", "P11111", "a"),
            ("uniprot_xref", "P22222", "b"),
            ("gene_name", "beta", "b"),
        ),
        reference_results=(
            _ref("gene_name", "beta", candidates=("2",)),
            _ref("exact_name", "alpha", candidates=("1",)),
            _ref("exact_synonym", "alpha", status="no_hit"),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_synonym_value_level_origins_preserve_independent_groups():
    """Codex P2: scoped exact_synonym hits must keep per-value origins."""
    catalog = (
        replace(
            _target("1"),
            gene_symbol="SYM",
            synonyms=("alpha",),
            full_names=("shared",),
        ),
        replace(
            _target("2"),
            gene_symbol="SYM",
            synonyms=("alpha", "beta"),
        ),
    )
    query = _query(
        gene_symbol="SYM",
        synonyms=("alpha", "beta"),
        name="shared",
        ranked_text=True,
        ec_state="absent",
        evidence_origins=(
            ("exact_synonym", "alpha", "a"),
            ("exact_synonym", "beta", "b"),
        ),
        reference_results=(
            _ref("exact_synonym", "alpha", candidates=("1", "2")),
            _ref("exact_synonym", "beta", candidates=("2",)),
            _ref("exact_synonym", "shared", status="no_hit"),
            _ref("exact_name", "shared", candidates=("1",)),
            _ref("gene_symbol", "SYM", candidates=("1", "2")),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def test_strong_no_hit_origin_does_not_exclude_independent_text():
    """Codex P2: no_hit ensembl value must not mark its origin as strong evidence."""
    catalog = (
        replace(
            _target("1"),
            ensembl_gene_ids=("ENSG00000000001",),
            full_names=("alpha",),
        ),
        replace(
            _target("2"),
            ensembl_gene_ids=("ENSG00000000001",),
            gene_names=("beta",),
        ),
    )
    query = _query(
        ensembl_gene_ids=("ENSG00000000001", "ENSG00000000002"),
        gene_names=("beta",),
        name="alpha",
        ranked_text=True,
        evidence_origins=(
            ("ensembl_gene", "ENSG00000000001", "a"),
            ("ensembl_gene", "ENSG00000000002", "b"),
            ("gene_name", "beta", "b"),
        ),
        reference_results=(
            _ref("ensembl_gene", "ENSG00000000001", candidates=("1", "2")),
            _ref("ensembl_gene", "ENSG00000000002", status="no_hit"),
            _ref("gene_name", "beta", candidates=("2",)),
            _ref("exact_name", "alpha", candidates=("1",)),
            _ref("exact_synonym", "alpha", status="no_hit"),
        ),
    )
    result = resolve_match(query, catalog, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert set(result.candidate_target_ids) == {"1", "2"}


def _text_snapshot(
    targets: tuple[CatalogTarget, ...], *, complete: bool
) -> pipeline.IndexedSnapshot:
    scopes = {
        field: Scope("text", field, "9606", "target")
        for field in ("full_name", "synonym")
    }
    edges = tuple(
        IdentityEdge(target.target_id, scopes[field], value, P)
        for target in targets
        if target.species == "9606"
        for field, values in (
            ("full_name", target.full_names or ()),
            ("synonym", target.synonyms),
        )
        for value in values
    )
    reference = ReferenceCatalog(
        edges,
        (),
        (),
        (),
        tuple(Coverage(scope, complete, P) for scope in scopes.values()),
        (),
        Limits(100, 100),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="text-fixture",
        mapping_version="fixture",
        complete=complete,
        catalog=targets,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    return replace(snapshot, reference_catalog=reference)


def _classify_text(snapshot, field, value, policy=EXTENDED_POLICY_VERSION):
    provenance = RunProvenance(
        snapshot.snapshot_id, None, None, None, "retrieved", "started", policy
    )
    row = RawTargetRow("row", {field: value, "organism": "9606"}, "protein")
    return pipeline.classify_batch(
        (row,), snapshot=snapshot, provenance=provenance, run_id="ex007"
    ).rows[0]


@pytest.mark.parametrize(
    ("field", "stored", "query", "method", "scope_field"),
    [
        (
            "name",
            "epidermal growth factor receptor",
            "Epidermal Growth Factor Receptor",
            "exact_name",
            "full_name",
        ),
        (
            "name",
            "Alpha &amp; Beta",
            "  ＡＬＰＨＡ   & BETA  ",
            "exact_name",
            "full_name",
        ),
        ("synonyms", "her1", "HER1", "exact_synonym", "synonym"),
        ("synonyms", "HER1", "her1", "exact_synonym", "synonym"),
    ],
)
@pytest.mark.parametrize("complete", [True, False])
def test_ex007_public_text_candidates_case_and_index_parity(
    field, stored, query, method, scope_field, complete, monkeypatch
):
    target = _target(
        "1797",
        names=(stored,) if field == "name" else (),
        full_names=(stored,) if field == "name" else (),
        synonyms=(stored,) if field == "synonyms" else (),
    )
    snapshot = _text_snapshot((target,), complete=complete)
    reference = snapshot.reference_catalog
    scope = Scope("text", scope_field, "9606", "target")
    indexed = reference.search(scope, query)
    assert indexed == reference.search(scope, query, indexed=False)
    assert indexed.candidates == ("1797",)
    assert indexed.status == ("matched" if complete else "unknown")

    result = _classify_text(snapshot, field, query)
    assert [(hit.target_id, hit.match_method) for hit in result.candidates] == [
        ("1797", method)
    ]
    assert result.result.candidate_target_ids == ("1797",)
    assert result.result.match_status == (
        "matched" if complete else "source_unavailable"
    )
    assert result.result.matched_target_id == ("1797" if complete else None)
    evidence = [
        item for item in result.evidence.records if item.evidence_type == "match"
    ]
    assert [(item.source_id, item.content) for item in evidence] == [("1797", method)]
    assert {item.evidence_id for item in evidence} == set(
        result.result.match_evidence_ids
    )
    if not complete:
        assert result.annotation is None
        assert result.result.iuphar_class is None
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
        assert _classify_text(snapshot, field, query) == result


@pytest.mark.parametrize("field", ["name", "synonyms"])
def test_ex007_public_case_collision_stays_ambiguous(field, monkeypatch):
    targets = tuple(
        _target(
            target_id,
            names=(value,) if field == "name" else (),
            full_names=(value,) if field == "name" else (),
            synonyms=(value,) if field == "synonyms" else (),
        )
        for target_id, value in (("1", "Shared Alias"), ("2", "shared alias"))
    )
    snapshot = _text_snapshot(targets, complete=True)
    result = _classify_text(snapshot, field, "SHARED ALIAS")
    assert result.result.match_status == "ambiguous"
    assert result.result.matched_target_id is None
    assert result.result.candidate_target_ids == ("1", "2")
    assert {hit.target_id for hit in result.candidates} == {"1", "2"}
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
        assert _classify_text(snapshot, field, "SHARED ALIAS") == result
    reversed_snapshot = _text_snapshot(tuple(reversed(targets)), complete=True)
    assert _classify_text(reversed_snapshot, field, "SHARED ALIAS") == result


@pytest.mark.parametrize("field", ["name", "synonyms"])
@pytest.mark.parametrize("policy", [None, RANKED_CLASS_POLICY_VERSION])
def test_ex007_public_legacy_text_is_still_case_sensitive(field, policy):
    target = _target(
        "1",
        names=("HER1",) if field == "name" else (),
        full_names=("HER1",) if field == "name" else (),
        synonyms=("HER1",) if field == "synonyms" else (),
    )
    snapshot = _text_snapshot((target,), complete=True)
    same_case = _classify_text(snapshot, field, "HER1", policy=policy)
    other_case = _classify_text(snapshot, field, "her1", policy=policy)
    ranked_name = policy == RANKED_CLASS_POLICY_VERSION and field == "name"
    assert same_case.result.match_status == ("matched" if ranked_name else "ambiguous")
    assert same_case.result.matched_target_id == ("1" if ranked_name else None)
    assert same_case.result.candidate_target_ids == ("1",)
    assert other_case.result.match_status == "not_found"
    assert other_case.result.candidate_target_ids == ()
    assert other_case.candidates == ()


@pytest.mark.parametrize("field", ["name", "synonyms"])
@pytest.mark.parametrize(
    ("ec", "expected_status", "expected_candidates"),
    [
        (None, "matched", ("1",)),
        ("1.2.3.4", None, ()),
        ("unavailable", "source_unavailable", ()),
    ],
)
def test_ex007_synonym_fallback_keeps_ec_gate(
    field, ec, expected_status, expected_candidates, monkeypatch
):
    snapshot = _text_snapshot((_target("1", synonyms=("her1",)),), complete=True)
    row = RawTargetRow("row", {field: "HER1", "ec": ec, "organism": "9606"}, "protein")
    provenance = RunProvenance(
        snapshot.snapshot_id,
        None,
        None,
        None,
        "retrieved",
        "started",
        EXTENDED_POLICY_VERSION,
    )

    def classify():
        return pipeline.classify_batch(
            (row,), snapshot=snapshot, provenance=provenance, run_id="ex007"
        ).rows[0]

    result = classify()
    if ec == "1.2.3.4":
        expected_status = "not_found" if field == "name" else "source_unavailable"
    assert result.result.match_status == expected_status
    assert result.result.candidate_target_ids == expected_candidates
    assert result.result.matched_target_id == ("1" if ec is None else None)
    assert {(hit.target_id, hit.match_method) for hit in result.candidates} == (
        {("1", "exact_synonym")} if ec is None else set()
    )
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
        assert classify() == result


@pytest.mark.parametrize("field", ["name", "synonyms"])
def test_ex007_normalized_text_can_use_catalog_names_as_synonyms(field, monkeypatch):
    target = _target("1", names=("HER1",), full_names=())
    snapshot = _text_snapshot((target,), complete=True)
    scope = Scope("text", "synonym", "9606", "target")
    reference = replace(
        snapshot.reference_catalog,
        identity_edges=(IdentityEdge("1", scope, "HER1", P),),
    )
    snapshot = replace(snapshot, reference_catalog=reference)
    result = _classify_text(snapshot, field, "her1")
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"
    assert [(hit.target_id, hit.match_method) for hit in result.candidates] == [
        ("1", "exact_synonym")
    ]
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
        assert _classify_text(snapshot, field, "her1") == result


def test_ex007_text_normalization_preserves_species_and_punctuation():
    targets = (
        _target("1", synonyms=("HER+1",)),
        _target("2", species="10090", synonyms=("HER-1",)),
    )
    snapshot = _text_snapshot(targets, complete=True)
    wrong_species = _classify_text(snapshot, "synonyms", "her-1")
    assert wrong_species.result.match_status == "not_found"
    assert wrong_species.result.candidate_target_ids == ()
    assert wrong_species.candidates == ()
    matching_sign = _classify_text(snapshot, "synonyms", "her+1")
    assert matching_sign.result.matched_target_id == "1"


def test_ex007_public_normalized_name_narrows_strong_candidates(monkeypatch):
    targets = tuple(
        _target(
            target_id,
            uniprot_ids=("P11111",),
            names=(name,),
            full_names=(name,),
        )
        for target_id, name in (("1", "alpha"), ("2", "beta"))
    )
    snapshot = _text_snapshot(targets, complete=True)
    row = RawTargetRow(
        "row", {"name": "ALPHA", "uniprot": "P11111", "organism": "9606"}, "protein"
    )
    provenance = RunProvenance(
        snapshot.snapshot_id,
        None,
        None,
        None,
        "retrieved",
        "started",
        EXTENDED_POLICY_VERSION,
    )

    def classify():
        return pipeline.classify_batch(
            (row,), snapshot=snapshot, provenance=provenance, run_id="ex007"
        ).rows[0]

    result = classify()
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"
    assert result.result.candidate_target_ids == ("1", "2")
    assert {(hit.target_id, hit.match_method) for hit in result.candidates} == {
        ("1", "uniprot_xref"),
        ("1", "exact_name"),
        ("2", "uniprot_xref"),
    }
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
        assert classify() == result


def test_ex007_same_origin_text_case_does_not_narrow_strong_ambiguity():
    targets = (
        _target("1", uniprot_ids=("P11111",), full_names=("alpha",)),
        _target("2", uniprot_ids=("P11111",), full_names=("beta",)),
    )
    query = _query(
        uniprot_ids=("P11111",),
        name="ALPHA",
        ranked_text=True,
        evidence_origins=(
            ("uniprot_xref", "P11111", "src"),
            ("exact_name", "alpha", "src"),
        ),
        reference_results=(
            _ref("exact_name", "ALPHA", candidates=("1",)),
            _ref("exact_synonym", "ALPHA", status="no_hit"),
        ),
    )
    result = resolve_match(query, targets, snapshot_complete=True)
    assert result.match_status == "ambiguous"
    assert result.matched_target_id is None
    assert result.candidate_target_ids == ("1", "2")


@pytest.mark.parametrize("field", ["full_name", "synonym"])
def test_ex007_reference_normalization_preserves_ledger_and_scope(field):
    scope = Scope("text", field, "9606", "target")
    reference = ReferenceCatalog(
        (IdentityEdge("1", scope, "Ａlpha &amp; Beta", P),),
        (),
        (),
        (),
        (Coverage(scope, True, P),),
        (LedgerEntry(scope, "ALPHA & BETA", "2", "unresolved", P, "review"),),
        Limits(10, 10),
    )
    result = reference.search(scope, "alpha & beta")
    assert result == reference.search(scope, "alpha & beta", indexed=False)
    assert result.status == "ambiguous"
    assert result.candidates == ("1", "2")
    assert result.ledger[0].decision == "unresolved"
    for other in (
        replace(scope, taxon="10090"),
        replace(scope, entity="complex"),
        replace(scope, component="component-1"),
    ):
        assert reference.search(other, "ALPHA & BETA").candidates == ()
    limited = replace(reference, limits=Limits(1, 1))
    assert limited.search(scope, "alpha & beta").status == "resource_limit"
    assert limited.search(scope, "alpha & beta") == limited.search(
        scope, "alpha & beta", indexed=False
    )
