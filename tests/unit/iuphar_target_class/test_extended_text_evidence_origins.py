"""Extended matching preserves value-level evidence origins and identity conflicts."""

from __future__ import annotations

from dataclasses import replace

import pytest

from iuphar_target_class.matching import resolve_match
from tests.unit.iuphar_target_class.test_extended_text_matching import (
    _query,
    _ref,
    _target,
)

pytestmark = pytest.mark.unit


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
