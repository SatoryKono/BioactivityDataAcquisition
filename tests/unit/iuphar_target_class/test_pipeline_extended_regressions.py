"""Pipeline regression tests for extended matching and reference projection."""

from dataclasses import replace

import pytest
from iuphar_target_class import pipeline
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    ExactScopeReference,
    FamilyDefinition,
)
from iuphar_target_class.reference_catalog import (
    Coverage,
    IdentityEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    Scope,
)
from iuphar_target_class.reviewed_classes import ReviewedClass

pytestmark = pytest.mark.unit


def _provenance() -> RunProvenance:
    return RunProvenance(
        "fixture", "fixture-base", "fixture-rules", "fixture-schema", "t", "t"
    )


def test_extended_policy_uses_only_exact_reviewed_class_identity():
    """The advertised reviewed-class capability must execute under V33."""
    decision = ReviewedClass(
        "CHEMBL1", "9606", "P12345", "Receptor", "manual_review", "synthetic-only"
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(CatalogTarget("1", ("P12345",), None, None, "9606", (), ()),),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reviewed_classes={decision.key: decision})
    provenance = replace(
        _provenance(),
        schema_version="3.3.0",
        matching_policy_version=EXTENDED_POLICY_VERSION,
    )
    reference = ExactScopeReference(
        "fixture",
        "synthetic",
        ReferenceCatalog((), (), (), (), (), (), Limits(100, 10)),
        (),
    )

    def classify(taxon, *, chembl_id="CHEMBL1", accession="P12345"):
        return (
            pipeline.classify_batch(
                (
                    RawTargetRow(
                        "row",
                        {
                            "target_chembl_id": chembl_id,
                            "uniprot": accession,
                            "organism": taxon,
                        },
                        "protein",
                    ),
                ),
                snapshot=snapshot,
                provenance=provenance,
                run_id="fixed",
                extended_reference=reference,
            )
            .rows[0]
            .result
        )

    accepted = classify("9606")
    assert accepted.effective_class == "Receptor"
    assert accepted.effective_source == "local_rule"
    assert classify("10090").effective_class is None
    assert classify("9606", chembl_id="CHEMBL2").effective_class is None
    assert classify("9606", accession="Q12345").effective_class is None


def test_reference_projection_requires_covered_ambiguous_candidates():
    p = Provenance("fixture", "row", "hash", "decision")
    scope = Scope("ensembl", "gene_id", "9606", "target")
    targets = tuple(
        CatalogTarget(i, (), None, None, "9606", (), (), ensembl_gene_ids=("id",))
        for i in ("1", "2")
    )
    catalog = ReferenceCatalog(
        tuple(IdentityEdge(i, scope, "id", p) for i in ("1", "2")),
        tuple(Membership(i, "f", "9606", "target", None, p) for i in ("1", "2")),
        (),
        (),
        (Coverage(scope, True, p),),
        (),
        Limits(100, 10),
    )
    reference = AcceptedReference("v1", catalog, (FamilyDefinition("f", "family", p),))
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=False,
        catalog=targets,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(
        snapshot, reference_catalog=catalog, accepted_reference=reference
    )
    row = RawTargetRow("x", {"ensembl_gene_id": "id", "organism": "9606"}, "protein")
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)

    def classify(snap):
        return pipeline.classify_batch(
            (row,), snapshot=snap, provenance=provenance, run_id="test"
        ).rows[0]

    covered = classify(snapshot)
    assert covered.result.match_status == "ambiguous"
    assert covered.result.matched_target_id is None
    assert covered.reference_projection.iuphar_family_id == "f"
    assert covered.annotation is None
    uncovered = replace(catalog, coverage=())
    incomplete = classify(replace(snapshot, reference_catalog=uncovered))
    assert incomplete.result.match_status == "ambiguous"
    assert incomplete.reference_projection.iuphar_family_id is None


@pytest.mark.parametrize(
    ("raw_ec", "expected"),
    [
        (None, "matched"),
        ("", "matched"),
        ("N/A", "matched"),
        ("invalid", "matched"),
        ("unavailable", "source_unavailable"),
        ("3.1.26.n2", "source_unavailable"),
    ],
)
def test_extended_ec_availability_distinguishes_invalid_from_absent(raw_ec, expected):
    p = Provenance("fixture", "row", "hash", "decision")
    scope = Scope("text", "synonym", "9606", "target")
    reference = ReferenceCatalog(
        (IdentityEdge("1", scope, "alias", p),),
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
        complete=False,
        catalog=(CatalogTarget("1", (), None, None, "9606", (), ("alias",)),),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=reference)
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)
    result = (
        pipeline.classify_batch(
            (
                RawTargetRow(
                    "x",
                    {"ec": raw_ec, "synonyms": "alias", "organism": "9606"},
                    "protein",
                ),
            ),
            snapshot=snapshot,
            provenance=provenance,
            run_id="test",
        )
        .rows[0]
        .result
    )
    assert result.match_status == expected
