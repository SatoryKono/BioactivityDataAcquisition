"""Extended facts merge without changing the legacy anchor projection."""

from __future__ import annotations

import pytest

from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    LedgerEntry,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    Scope,
    TypeAssertion,
)
from iuphar_target_class.reviewed_catalog import merge_reviewed_catalog

pytestmark = pytest.mark.unit


def reference(*, edges=(), memberships=(), types=(), coverage=(), ledger=()):
    return ReferenceCatalog(
        edges, memberships, (), types, coverage, ledger, Limits(20, 20)
    )


def test_extended_merge_preserves_conflicts_provenance_and_annotation_only_stub():
    p = Provenance("official", "row1", "hash1", "decision1")
    q = Provenance("reviewed", "row2", "hash2", "decision2")
    scopes = tuple(
        Scope(namespace, field, None, "target")
        for namespace, field in (
            ("ensembl", "ensembl_gene_id"),
            ("entrez", "entrez_gene_id"),
            ("text", "synonym"),
        )
    )
    edges = tuple(
        IdentityEdge("2362", s, v, q)
        for s, v in zip(scopes, ("ENSG1", "12", "alias"), strict=True)
    )
    conflict = IdentityEdge("other", scopes[2], "alias", p)
    ledger = LedgerEntry(scopes[2], "alias", "third", "unresolved", q, "pending")
    membership = Membership("2362", "0853", None, "target", None, q)
    assertion = TypeAssertion("2362", "type", None, None, "target", None, q)
    official_ref = reference(
        edges=(conflict,), coverage=(Coverage(scopes[2], True, p),)
    )
    reviewed_ref = reference(
        edges=edges, memberships=(membership,), types=(assertion,), ledger=(ledger,)
    )
    target = CatalogTarget("2362", (), None, None, None, (), ())
    annotation = ProviderAnnotation("2362", None, (), "hash", None, "payload")
    reviewed_annotation = ProviderAnnotation(
        "2362", "enzyme", ("0853",), "reviewed-hash", None, "reviewed-payload"
    )

    result = merge_reviewed_catalog(
        (target,),
        {("2362", ""): annotation},
        (target,),
        {("2362", ""): reviewed_annotation},
        official_reference_catalog=official_ref,
        reference_catalog=reviewed_ref,
    )

    assert result.catalog == (target,)
    assert result.annotations == {("2362", ""): annotation}
    assert result.reviewed_annotations == ((("2362", ""), reviewed_annotation),)
    merged = result.reference_catalog
    assert merged is not None
    assert set(merged.identity_edges) == {*edges, conflict}
    assert merged.memberships == (membership,)
    assert merged.type_assertions == (assertion,)
    assert merged.search(scopes[2], "alias").candidates == ("2362", "other", "third")
    assert merged.search(scopes[2], "alias").status == "ambiguous"
    assert merged.search(scopes[0], "ENSG1", stable_id=True).status == "matched"
    assert merged.search(scopes[1], "12", stable_id=True).status == "matched"
    assert reviewed_ref.memberships == (membership,)


def test_legacy_anchorless_record_still_rejected():
    target = CatalogTarget("2362", (), None, None, None, (), ())
    with pytest.raises(ValueError, match="no exact identity anchor"):
        merge_reviewed_catalog((), {}, (target,), {})


def test_extended_reference_keeps_reviewed_legacy_anchor_projection():
    target = CatalogTarget("2362", ("P00734",), None, None, "human", (), ())
    annotation = ProviderAnnotation("2362", None, (), "hash", "human", "payload")
    result = merge_reviewed_catalog(
        (),
        {},
        (target,),
        {("2362", "human"): annotation},
        reference_catalog=reference(),
    )
    assert result.catalog[0].uniprot_ids == ("P00734",)
    assert result.anchor_refs[("2362", "human", "uniprot_xref", "P00734")] == "payload"
