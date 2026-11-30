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

pytestmark = pytest.mark.unit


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
