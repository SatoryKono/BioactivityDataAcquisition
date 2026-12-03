"""Тесты pipeline V33 для проверенных идентификаторов и классификации."""

import hashlib
from dataclasses import replace

import pytest
from iuphar_target_class import pipeline
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation, RawTargetRow, RunProvenance
from iuphar_target_class.reference_catalog import (
    IdentityEdge,
    Limits,
    Provenance,
    ReferenceCatalog,
    Scope,
)

pytestmark = pytest.mark.unit


def _provenance() -> RunProvenance:
    return RunProvenance(
        "fixture", "fixture-base", "fixture-rules", "fixture-schema", "t", "t"
    )


def _snapshot(*, complete=True, broken=False, type_to_subclass=None):
    catalog = (
        CatalogTarget("1", ("P12345",), "R1", "10", "Human", ("receptor",), ()),
        CatalogTarget("2", ("Q12345",), "E2", "20", "Human", ("enzyme",), ("shared",)),
        CatalogTarget("3", ("Q12345",), "E3", "30", "Human", ("other",), ("shared",)),
    )
    raw = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("family",),
        hashlib.sha256(raw.encode()).hexdigest(),
        "Human",
        raw,
    )
    return pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=complete,
        catalog=catalog,
        annotations={"1": annotation},
        family_nodes=(FamilyNode("family", ("missing",) if broken else (), "gpcr"),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
        type_to_subclass=type_to_subclass,
    )


def test_reviewed_stable_identifiers_index_only_exact_existing_target_scope():
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=False,
        catalog=(
            CatalogTarget("1", (), None, None, "9606", (), ()),
            CatalogTarget("1", (), None, None, "10090", (), ()),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    provenance = Provenance("fixture", "row", "hash", "reviewed")
    edges = (
        IdentityEdge(
            "1", Scope("ensembl", "gene_id", "9606", "target"), "human", provenance
        ),
        IdentityEdge(
            "1", Scope("entrez", "gene_id", "9606", "target"), "123", provenance
        ),
        IdentityEdge(
            "1", Scope("ensembl", "gene_id", None, "target"), "unscoped", provenance
        ),
        IdentityEdge(
            "1",
            Scope("ensembl", "gene_id", "9606", "target", "component"),
            "component",
            provenance,
        ),
        IdentityEdge(
            "1", Scope("ensembl", "gene_id", "9606", "protein"), "protein", provenance
        ),
        IdentityEdge(
            "missing",
            Scope("ensembl", "gene_id", "9606", "target"),
            "dangling",
            provenance,
        ),
    )
    reference = ReferenceCatalog(edges, (), (), (), (), (), Limits(100, 10))
    projected = snapshot.with_reviewed_stable_identifiers(reference)
    assert projected.reference_catalog is reference
    assert not projected.complete and len(projected.catalog) == len(snapshot.catalog)
    assert projected.catalog[0].ensembl_gene_ids == ("human",)
    assert projected.catalog[0].entrez_gene_ids == ("123",)
    assert not projected.catalog[1].ensembl_gene_ids
    assert projected.lookup[("ensembl_gene", "human")] == (0,)
    for value in ("unscoped", "component", "protein", "dangling"):
        assert ("ensembl_gene", value) not in projected.lookup
    assert not snapshot.catalog[0].ensembl_gene_ids
    assert ("ensembl_gene", "human") not in snapshot.lookup


def test_extended_policy_uses_only_exact_reviewed_class_identity():
    from iuphar_target_class.reference_annotations import ExactScopeReference
    from iuphar_target_class.reviewed_classes import ReviewedClass

    decision = ReviewedClass(
        "CHEMBL999", "9606", "P99999", "Enzyme.Isomerase", "manual_review", "fixture"
    )
    known_decision = replace(decision, primary_uniprot="P12345")
    catalog = ReferenceCatalog((), (), (), (), (), (), Limits(100, 10))
    snapshot = replace(
        _snapshot(),
        reference_catalog=catalog,
        reviewed_classes={item.key: item for item in (decision, known_decision)},
    )
    reference = ExactScopeReference(snapshot.snapshot_id, "fixture", catalog, ())
    rows = (
        RawTargetRow(
            "reviewed",
            {"target_chembl_id": "CHEMBL999", "organism": "9606", "uniprot": "P99999"},
            "protein",
        ),
        RawTargetRow(
            "wrong-accession",
            {"target_chembl_id": "CHEMBL999", "organism": "9606", "uniprot": "P88888"},
            "protein",
        ),
        RawTargetRow(
            "wrong-taxon",
            {"target_chembl_id": "CHEMBL999", "organism": "10090", "uniprot": "P99999"},
            "protein",
        ),
        RawTargetRow(
            "direct",
            {
                "target_chembl_id": "CHEMBL999",
                "target_id": "1",
                "organism": "Human",
                "uniprot": "P12345",
            },
            "protein",
        ),
        RawTargetRow(
            "conflicting-identities",
            {
                "target_chembl_id": "CHEMBL999",
                "target_id": "2",
                "organism": "Human",
                "uniprot": "P12345",
            },
            "protein",
        ),
    )
    result = pipeline.classify_batch(
        rows,
        snapshot=snapshot,
        provenance=replace(
            _provenance(),
            schema_version="3.3.0",
            matching_policy_version=EXTENDED_POLICY_VERSION,
        ),
        run_id="fixed",
        extended_reference=reference,
    )
    classified = {row.result.input_row_id: row.result for row in result.rows}
    assert classified["reviewed"].effective_class == "Enzyme.Isomerase"
    assert classified["wrong-accession"].effective_class is None
    assert classified["wrong-taxon"].effective_class is None
    assert classified["direct"].iuphar_class == "Receptor"
    assert classified["direct"].effective_class == "Receptor"
    assert classified["conflicting-identities"].match_status == "identity_conflict"
    assert classified["conflicting-identities"].effective_class != "Enzyme.Isomerase"
