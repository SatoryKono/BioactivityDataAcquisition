"""Owning TC-10 tests for indexed orchestration and separate child tables."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from iuphar_target_class import pipeline
from iuphar_target_class.evidence import ContractDefect
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.identifier_roles import (
    EXTENDED_POLICY_VERSION,
    REVIEWED_CLASS_POLICY_VERSION,
)
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import (
    Diagnostic,
    ProviderAnnotation,
    RawTargetRow,
    RunProvenance,
)
from iuphar_target_class.pipeline_acceptance import (
    SourceImport,
    VolumePlan,
    load_admitted_cohort,
    run_admitted_volume,
)
from iuphar_target_class.comparison import (
    M_PARITY_REPORT_FILENAME,
    PROOF_VERIFICATION_ARTIFACTS,
    ParityPublication,
    seal_difference_bases,
)
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
)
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
from iuphar_target_class.pipeline_io import (
    parity_rows_from_batch,
    publish_batch,
    read_legacy_batch,
    read_chembl_target_csv_v1,
    render_batch,
    run_csv_pipeline,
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


def _run(*rows, snapshot=None):
    return pipeline.classify_batch(
        rows,
        snapshot=snapshot or _snapshot(),
        provenance=_provenance(),
        run_id="fixed",
    )


def test_reference_shortlist_matches_exhaustive_scoped_search():
    p = Provenance("fixture", "row", "hash", "accepted")
    scopes = (
        Scope("hgnc", "name", "9606", "target"),
        Scope("ensembl", "gene_id", "9606", "target"),
        Scope("entrez", "gene_id", "9606", "target"),
        Scope("gene", "gene_name", "9606", "target"),
        Scope("gene", "synonym", "9606", "target"),
        Scope("gene", "gene_name", "10090", "target"),
        Scope("gene", "gene_name", "9606", "target", "component-1"),
    )
    edges = tuple(
        IdentityEdge(str(i), scope, "shared", p) for i, scope in enumerate(scopes)
    )
    ledger = (
        LedgerEntry(scopes[0], "shared", "extra", "unresolved", p, "pending"),
        LedgerEntry(scopes[1], "shared", "rejected", "rejected_with_proof", p, "proof"),
    )
    catalog = ReferenceCatalog(
        edges,
        (),
        (),
        (),
        tuple(Coverage(s, True, p) for s in scopes),
        ledger,
        Limits(100, 10),
    )
    snapshot = replace(_snapshot(complete=False), reference_catalog=catalog)
    assert not snapshot.complete
    for scope in (*scopes, Scope("other", "gene_name", "9606", "target")):
        for value in ("shared", "missing"):
            for stable_id in (False, True):
                assert snapshot.reference_shortlist(
                    scope, value, stable_id=stable_id
                ) == (catalog.search(scope, value, stable_id=stable_id, indexed=False))
    assert snapshot.reference_shortlist(scopes[0], "shared").status == "ambiguous"
    assert snapshot.reference_shortlist(scopes[1], "shared").candidates == ("1",)
    assert snapshot.reference_shortlist(scopes[-1], "shared").candidates == ("6",)
    assert snapshot.reference_shortlist(scopes[2], "missing").status == "no_hit"
    assert _snapshot().reference_shortlist(scopes[0], "shared") is None
    reordered = ReferenceCatalog(
        tuple(reversed(edges)),
        (),
        (),
        (),
        tuple(reversed(catalog.coverage)),
        tuple(reversed(ledger)),
        Limits(100, 10),
    )
    assert replace(snapshot, reference_catalog=reordered).reference_shortlist(
        scopes[0], "shared"
    ) == snapshot.reference_shortlist(scopes[0], "shared")


def test_snapshot_build_accepts_reference_catalog_without_changing_completeness():
    ref = ReferenceCatalog((), (), (), (), (), (), Limits(100, 10))
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=False,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    assert snapshot.reference_catalog is ref and not snapshot.complete
    assert (
        snapshot.reference_shortlist(Scope("gene", "name", None, "target"), "x").status
        == "unknown"
    )


def test_reference_shortlist_keeps_incomplete_and_resource_limit_states():
    p = Provenance("fixture", "row", "hash", "accepted")
    scope = Scope("ensembl", "gene_id", "9606", "target")
    edge = IdentityEdge("one", scope, "id", p)
    incomplete = ReferenceCatalog((edge,), (), (), (), (), (), Limits(100, 10))
    snapshot = replace(_snapshot(), reference_catalog=incomplete)
    assert snapshot.reference_shortlist(scope, "id").status == "unknown"
    assert snapshot.reference_shortlist(scope, "id", stable_id=True).status == "matched"
    assert snapshot.reference_shortlist(scope, "missing").status == "unknown"
    limited = ReferenceCatalog(
        (edge, IdentityEdge("two", scope, "id", p)), (), (), (), (), (), Limits(100, 1)
    )
    snapshot = replace(snapshot, reference_catalog=limited)
    result = snapshot.reference_shortlist(scope, "id", stable_id=True)
    assert result == limited.search(scope, "id", stable_id=True, indexed=False)
    assert result.status == "resource_limit" and result.candidates == ("one", "two")


@pytest.mark.parametrize(
    ("field", "attribute", "scope", "method"),
    (
        (
            "ensembl_gene_id",
            "ensembl_gene_ids",
            Scope("ensembl", "gene_id", "9606", "target"),
            "ensembl_gene",
        ),
        (
            "entrez_gene_id",
            "entrez_gene_ids",
            Scope("entrez", "gene_id", "9606", "target"),
            "entrez_gene",
        ),
        (
            "hgnc_name",
            "hgnc_names",
            Scope("hgnc", "name", "9606", "target"),
            "hgnc_name",
        ),
        (
            "gene_name",
            "gene_names",
            Scope("gene", "gene_name", "9606", "target"),
            "gene_name",
        ),
    ),
)
def test_extended_indexed_channels_match_exhaustive(field, attribute, scope, method):
    from iuphar_target_class.matching import (
        MatchQuery,
        collect_candidates,
        resolve_match,
    )

    p = Provenance("fixture", "row", "hash", "decision")
    target = replace(
        CatalogTarget("1", (), None, None, "9606", (), ()), **{attribute: ("shared",)}
    )
    other = replace(
        CatalogTarget("2", (), None, None, "10090", (), ()), **{attribute: ("shared",)}
    )
    ref = ReferenceCatalog(
        (IdentityEdge("1", scope, "shared", p),),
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
        catalog=(target, other),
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
        (),
        extended_policy=True,
        **{attribute: ("shared",)},
    )
    query = replace(
        query, reference_results=pipeline._extended_reference_results(query, snapshot)
    )
    subset = pipeline._shortlist(query, snapshot)
    assert collect_candidates(query, subset) == collect_candidates(
        query, snapshot.catalog
    )
    assert resolve_match(query, subset, snapshot_complete=True) == resolve_match(
        query, snapshot.catalog, snapshot_complete=True
    )
    result = pipeline.classify_batch(
        (RawTargetRow("x", {field: "shared", "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=replace(
            _provenance(), matching_policy_version=EXTENDED_POLICY_VERSION
        ),
        run_id="test",
    ).rows[0]
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"
    assert method in result.match_methods
    legacy = pipeline.classify_batch(
        (RawTargetRow("x", {field: "shared", "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=_provenance(),
        run_id="test",
    ).rows[0]
    assert legacy.result.match_status != "matched"


@pytest.mark.parametrize(
    ("field", "attribute", "value", "method"),
    (
        ("ensembl_gene", "ensembl_gene_ids", "ENSG00000000001", "ensembl_gene"),
        ("entrez_gene", "entrez_gene_ids", "1234", "entrez_gene"),
        ("hgnc_name", "approved_hgnc_symbols", "GENE1", "hgnc_name"),
        ("gene_name", "gene_names", "gene one", "gene_name"),
    ),
)
def test_legacy_unsupported_channels_preserve_candidate_evidence(
    field, attribute, value, method
):
    target = replace(
        CatalogTarget("1", (), None, None, "9606", (), ()), **{attribute: (value,)}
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
    row = pipeline.classify_batch(
        (RawTargetRow("x", {field: value, "organism": "9606"}, "protein"),),
        snapshot=snapshot,
        provenance=_provenance(),
        run_id="test",
    ).rows[0]

    assert row.result.match_status == "source_unavailable"
    assert row.result.matched_target_id is None
    assert row.result.candidate_target_ids == ("1",)
    assert method in row.match_methods


def test_extended_conflict_scope_and_exclusion_fail_closed():
    p = Provenance("fixture", "row", "hash", "decision")
    ensembl = Scope("ensembl", "gene_id", "9606", "target")
    entrez = Scope("entrez", "gene_id", "9606", "target")
    catalog = (
        CatalogTarget("1", (), None, None, "9606", (), (), ensembl_gene_ids=("id",)),
        CatalogTarget("2", (), None, None, "9606", (), (), entrez_gene_ids=("id",)),
    )
    edges = (IdentityEdge("1", ensembl, "id", p), IdentityEdge("2", entrez, "id", p))
    ref = ReferenceCatalog(edges, (), (), (), (), (), Limits(10, 10))
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=catalog,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(snapshot, reference_catalog=ref)
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)

    def run(fields, snap=snapshot):
        return (
            pipeline.classify_batch(
                (RawTargetRow("x", fields, "protein"),),
                snapshot=snap,
                provenance=provenance,
                run_id="test",
            )
            .rows[0]
            .result
        )

    assert (
        run(
            {"ensembl_gene_id": "id", "entrez_gene_id": "id", "organism": "9606"}
        ).match_status
        == "identity_conflict"
    )
    assert run({"ensembl_gene_id": "id"}).match_status == "insufficient_input"
    assert (
        run({"ensembl_gene_id": "id", "organism": "10090"}).match_status
        == "source_unavailable"
    )
    unresolved = LedgerEntry(ensembl, "id", "2", "unresolved", p, "pending")
    blocked = replace(snapshot, reference_catalog=replace(ref, ledger=(unresolved,)))
    assert (
        run({"ensembl_gene_id": "id", "organism": "9606"}, blocked).match_status
        == "source_unavailable"
    )
    rejected = replace(unresolved, decision="rejected_with_proof", reason="proof")
    admitted = replace(snapshot, reference_catalog=replace(ref, ledger=(rejected,)))
    assert (
        run({"ensembl_gene_id": "id", "organism": "9606"}, admitted).matched_target_id
        == "1"
    )
    assert (
        run(
            {"ensembl_gene_id": "id", "organism": "9606"},
            replace(snapshot, reference_catalog=None),
        ).match_status
        == "source_unavailable"
    )
    too_many = replace(
        ref,
        identity_edges=(*edges, IdentityEdge("3", ensembl, "id", p)),
        limits=Limits(1, 1),
    )
    assert (
        run(
            {"ensembl_gene_id": "id", "organism": "9606"},
            replace(snapshot, reference_catalog=too_many),
        ).match_status
        == "source_unavailable"
    )


def test_extended_incomplete_text_and_namespace_collision_do_not_match():
    p = Provenance("fixture", "row", "hash", "decision")
    gene = Scope("gene", "gene_name", "9606", "target")
    target = CatalogTarget("1", (), None, None, "9606", (), (), gene_names=("same",))
    ref = ReferenceCatalog(
        (IdentityEdge("1", gene, "same", p),), (), (), (), (), (), Limits(10, 10)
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
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)
    for fields in (
        {"gene_name": "same", "organism": "9606"},
        {"ensembl_gene_id": "same", "organism": "9606"},
    ):
        result = (
            pipeline.classify_batch(
                (RawTargetRow("x", fields, "protein"),),
                snapshot=snapshot,
                provenance=provenance,
                run_id="test",
            )
            .rows[0]
            .result
        )
        assert result.match_status == "source_unavailable"
        assert result.matched_target_id is None


@pytest.mark.parametrize("marker", ("n/a", "#n/a", "N/A"))
def test_extended_missing_markers_do_not_block_confirmed_identity(marker):
    """BASE_MISSING_MARKERS in extended fields must not become reference IDs."""
    p = Provenance("fixture", "row", "hash", "accepted")
    target = CatalogTarget("1", ("P12345",), None, None, "9606", (), ())
    raw = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("family",),
        hashlib.sha256(raw.encode()).hexdigest(),
        "9606",
        raw,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=(target,),
        annotations={"1": annotation},
        family_nodes=(FamilyNode("family", (), "gpcr"),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    # Empty reference catalog is fine: missing markers must not open a channel.
    snapshot = replace(
        snapshot,
        reference_catalog=ReferenceCatalog((), (), (), (), (), (), Limits(10, 10)),
    )
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)
    result = pipeline.classify_batch(
        (
            RawTargetRow(
                "x",
                {
                    "target_id": "1",
                    "organism": "9606",
                    "ensembl_gene_id": marker,
                },
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=provenance,
        run_id="test",
    ).rows[0]
    assert result.result.match_status == "matched"
    assert result.result.matched_target_id == "1"


def test_extended_symbol_conflict_keeps_match_but_requires_review():
    """Independent gene_symbol conflict must not drop a strong match.

    Codex P2 on #13592: matched target keeps its annotation, while
    ``symbol_conflict`` elevates ``decision_status`` to ``requires_review``.
    A confirming ``hgnc_name`` channel must not hide a conflicting gene_symbol.
    """
    p = Provenance("fixture", "row", "hash", "accepted")
    hgnc = Scope("hgnc", "name", "9606", "target")
    catalog = (
        CatalogTarget(
            "1", ("P12345",), "AAA", None, "9606", ("receptor",), (), hgnc_names=("H1",)
        ),
        CatalogTarget(
            "2", ("Q12345",), "BBB", None, "9606", ("enzyme",), (), hgnc_names=("H2",)
        ),
    )
    raw = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("family",),
        hashlib.sha256(raw.encode()).hexdigest(),
        "9606",
        raw,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="v",
        complete=True,
        catalog=catalog,
        annotations={"1": annotation},
        family_nodes=(FamilyNode("family", (), "gpcr"),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    snapshot = replace(
        snapshot,
        reference_catalog=ReferenceCatalog(
            (IdentityEdge("1", hgnc, "H1", p),),
            (),
            (),
            (),
            (Coverage(hgnc, True, p),),
            (),
            Limits(10, 10),
        ),
    )
    provenance = replace(_provenance(), matching_policy_version=EXTENDED_POLICY_VERSION)

    def run(fields: dict[str, str]):
        return (
            pipeline.classify_batch(
                (RawTargetRow("x", fields, "protein"),),
                snapshot=snapshot,
                provenance=provenance,
                run_id="test",
            )
            .rows[0]
            .result
        )

    symbol_only = run({"target_id": "1", "gene_symbol": "BBB", "organism": "9606"})
    both = run(
        {
            "target_id": "1",
            "hgnc_name": "H1",
            "gene_symbol": "BBB",
            "organism": "9606",
        }
    )
    for result in (symbol_only, both):
        assert result.match_status == "matched"
        assert result.matched_target_id == "1"
        assert result.effective_class == "Receptor"
        assert result.decision_status == "requires_review"
        assert "symbol_conflict" in result.conflict_codes
        assert "symbol_conflict" in {item.code for item in result.diagnostics}


def test_reference_projection_is_opt_in_scoped_and_does_not_change_legacy():
    p = Provenance("fixture", "row", "hash", "accepted")
    reference = AcceptedReference(
        "test-v1",
        ReferenceCatalog(
            (),
            (Membership("1", "f", "9606", "target", None, p),),
            (),
            (
                TypeAssertion("1", "type", "index", "9606", "target", None, p),
                TypeAssertion("1", "component type", "c", "9606", "target", "x", p),
            ),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("f", "family", p),),
    )
    row = RawTargetRow("row", {"target_id": "1", "organism": "9606"}, "protein")
    base = _snapshot()
    # Align catalog + annotation taxon with the accepted-reference scope.
    catalog = tuple(replace(item, species="9606") for item in base.catalog)
    annotation = replace(base.annotations["1"], taxon="9606")
    base = replace(base, catalog=catalog, annotations={"1": annotation})
    legacy = _run(row, snapshot=base)
    enriched = _run(row, snapshot=replace(base, accepted_reference=reference))
    projection = enriched.rows[0].reference_projection
    assert legacy.rows[0].reference_projection is None
    assert projection is not None
    assert (projection.iuphar_family_id, projection.iuphar_type_name) == ("f", "type")
    assert projection.family_scope == projection.type_scope == "target"
    assert render_batch(legacy) == render_batch(enriched)
    # Inferred taxon from the unique provider annotation must feed projection.
    inferred = _run(
        RawTargetRow("row", {"target_id": "1"}, "protein"),
        snapshot=replace(base, accepted_reference=reference),
    ).rows[0]
    assert inferred.validated.taxon == "9606"
    no_taxon = inferred.reference_projection
    assert no_taxon is not None and no_taxon.taxon == "9606"
    assert (no_taxon.iuphar_family_id, no_taxon.iuphar_type_name) == ("f", "type")


def test_reference_projection_does_not_treat_legacy_ambiguity_as_consensus():
    p = Provenance("fixture", "row", "hash", "accepted")
    ref = AcceptedReference(
        "test-v1",
        ReferenceCatalog(
            (),
            tuple(Membership(i, "f", "Human", "target", None, p) for i in ("2", "3")),
            (),
            (),
            (),
            (),
            Limits(100, 10),
        ),
        (FamilyDefinition("f", "family", p),),
    )
    output = _run(
        RawTargetRow("row", {"uniprot": "Q12345", "organism": "Human"}, "protein"),
        snapshot=replace(_snapshot(), accepted_reference=ref),
    ).rows[0]
    assert output.result.match_status == "ambiguous"
    assert output.result.candidate_target_ids == ("2", "3")
    assert output.reference_projection is not None
    assert output.reference_projection.status == "unknown"
    assert output.reference_projection.iuphar_family_id is None


def test_reference_projection_validation_failure_stops_pipeline(monkeypatch):
    ref = AcceptedReference(
        "test-v1", ReferenceCatalog((), (), (), (), (), (), Limits(100, 10)), ()
    )

    def reject(*args):
        raise ValueError("invalid projection")

    monkeypatch.setattr(pipeline, "validate_reference_projection", reject)
    with pytest.raises(ValueError, match="invalid projection"):
        _run(
            RawTargetRow("row", {"target_id": "1"}, "protein"),
            snapshot=replace(_snapshot(), accepted_reference=ref),
        )


def test_parity_distinguishes_historical_absence_from_extended_null():
    batch = _run(RawTargetRow("row", {"uniprot": "P12345"}, "protein"))
    old = parity_rows_from_batch(batch)[0]
    extended = parity_rows_from_batch(batch, output_version="3.3.0")[0]
    assert "iuphar_family_id" not in old
    assert extended["iuphar_family_id"] == "null"
    assert json.loads(extended["accepted_annotation_ids"]) == []
    assert json.loads(extended["match_method"])


def test_reviewed_ec_subclass_ignores_unverified_prediction():
    row = RawTargetRow(
        "weak-prediction",
        {"organism": "9913", "ec": "3.1.26.n2", "predicted_l1": "Enzyme"},
        "protein",
    )
    result = pipeline.classify_batch(
        (row,),
        snapshot=_snapshot(),
        provenance=replace(
            _provenance(), matching_policy_version=REVIEWED_CLASS_POLICY_VERSION
        ),
        run_id="fixed",
    ).rows[0]
    assert result.local is not None
    assert "L1" in result.local.local_evidence_ids
    assert result.local.supported_evidence_ids == ("ec:3.1.26.n2",)
    assert result.result.effective_class == "Enzyme.Hydrolase"


def test_auxiliary_same_species_hit_stays_off_the_identity_channel():
    batch = _run(
        RawTargetRow(
            "aux",
            {
                "uniprot": "P12345",
                "uniprot_xref": "Q12345",
                "organism": "Human",
            },
            "protein",
        )
    )
    result = batch.rows[0].result
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "auxiliary_uniprot_divergence" in {item.code for item in result.diagnostics}


def test_current_rule_catalog_keeps_the_direct_iuphar_class():
    provenance = replace(_provenance(), rules_version=LOCAL_CATALOG_VERSION)
    batch = pipeline.classify_batch(
        (
            RawTargetRow(
                "ec",
                {"target_id": "1", "organism": "Human", "ec": "3.4.21.1"},
                "protein",
            ),
        ),
        snapshot=_snapshot(type_to_subclass={"gpcr": "G protein-coupled receptors"}),
        provenance=provenance,
        run_id="fixed",
    )
    result = batch.rows[0].result
    assert result.iuphar_class == "Receptor"
    assert result.iuphar_subclass == "G protein-coupled receptors"
    assert result.effective_subclasses == ("G protein-coupled receptors",)
    assert result.local_class == "Enzyme"
    assert result.effective_class == "Receptor"


def test_indexed_pipeline__empty_batch__reports_empty():
    result = _run()
    assert result.status == "empty"
    assert result.metrics["rows"] == 0 and not result.rows


def test_indexed_pipeline__all_invalid_rows__rejects_batch():
    result = _run(RawTargetRow("row", {}, "invented"))
    assert result.status == "rejected"
    assert result.rows[0].result.match_status is None
    assert result.metrics["invalid_rows"] == 1


def test_approved_channels_are_indexed_and_match_is_reproducible():
    good = RawTargetRow(
        "row-a", {"target_id": "1", "uniprot": "P12345", "organism": "Human"}, "protein"
    )
    invalid = RawTargetRow("row-b", {}, "unrecognized")
    lhs = _run(good, invalid)
    rhs = _run(invalid, good)
    assert render_batch(lhs) == render_batch(rhs)
    result = lhs.rows[0]
    assert result.result.match_status == "matched"
    assert result.result.iuphar_class == "Receptor"
    assert result.result.effective_class == "Receptor"
    assert {e.evidence_type for e in result.evidence.records} == {
        "match",
        "iuphar_raw",
        "iuphar_mapping",
    }
    assert result.result.provenance == _provenance()


def test_ambiguous_and_source_unavailable_are_not_absence():
    ambiguous = RawTargetRow(
        "r1", {"uniprot": "Q12345", "organism": "Human"}, "protein"
    )
    absent = RawTargetRow("r2", {"target_id": "99"}, "protein")
    result = _run(ambiguous, absent, snapshot=_snapshot(complete=False))
    assert result.rows[0].result.match_status == "ambiguous"
    assert result.rows[0].result.candidate_target_ids == ("2", "3")
    assert result.rows[1].result.match_status == "source_unavailable"
    assert _run(absent).rows[0].result.match_status == "not_found"


@pytest.mark.parametrize(
    ("fields", "expected_status", "expected_ids"),
    [
        ({"target_id": "1"}, "matched", ("1",)),
        ({"uniprot": "Q12345"}, "ambiguous", ("1", "2")),
        ({"name": "shared receptor"}, "ambiguous", ("1", "2")),
        ({"synonyms": "shared alias"}, "ambiguous", ("1", "2")),
        ({"uniprot": "P99999"}, "not_found", ()),
    ],
)
def test_indexed_matching_unknown_taxon_matches_full_catalog(
    fields, expected_status, expected_ids, monkeypatch
):
    catalog = (
        CatalogTarget(
            "1", ("Q12345",), None, None, None, ("shared receptor",), ("shared alias",)
        ),
        CatalogTarget(
            "2", ("Q12345",), None, None, None, ("shared receptor",), ("shared alias",)
        ),
        CatalogTarget("3", ("P12345",), None, None, None, ("other",), ()),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=True,
        catalog=catalog,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    row = RawTargetRow("row", fields, "protein")
    indexed = _run(row, snapshot=snapshot).rows[0]
    # Exercise the same public batch API with the optimization disabled.
    monkeypatch.setattr(pipeline, "_shortlist", lambda query, ctx: ctx.catalog)
    exhaustive = _run(row, snapshot=snapshot).rows[0]
    assert indexed.result.match_status == exhaustive.result.match_status
    assert indexed.result.match_status == expected_status
    assert indexed.result.candidate_target_ids == exhaustive.result.candidate_target_ids
    assert indexed.result.candidate_target_ids == expected_ids
    assert indexed.result.matched_target_id == exhaustive.result.matched_target_id
    assert indexed.match_methods == exhaustive.match_methods


def test_family_subclass_vocabulary_allows_resolution_without_type_map():
    """Codex P2: family→subclass labels must enter direct_vocabulary."""
    raw = '{"id":"2","type":"enzyme"}'
    annotation = ProviderAnnotation(
        "2",
        "enzyme",
        ("900",),
        hashlib.sha256(raw.encode()).hexdigest(),
        "Human",
        raw,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("2", ("Q12345",), "E2", "20", "Human", ("enzyme",), ()),
        ),
        annotations={"2": annotation},
        family_nodes=(FamilyNode("900", (), "enzyme"),),
        type_to_class={"enzyme": "Enzyme"},
        family_to_class={"900": "Enzyme"},
        type_to_subclass={},
        family_to_subclass={"900": "Enzymes"},
    )
    row = RawTargetRow(
        "row",
        {"target_id": "2", "uniprot": "Q12345", "organism": "Human"},
        "protein",
    )
    result = _run(row, snapshot=snapshot).rows[0].result
    assert result.iuphar_class == "Enzyme"
    assert result.iuphar_subclass == "Enzymes"
    assert result.effective_class == "Enzyme"
    assert "contract_error" not in result.conflict_codes
    assert result.effective_subclasses == ("Enzymes",)


def test_family_only_partial_serializes_confirmed_and_effective_subclasses():
    """Devin: partial family_only must fill confirmed→effective subclasses."""
    raw = '{"id":"2","families":["900"]}'
    annotation = ProviderAnnotation(
        "2",
        None,
        ("900",),
        hashlib.sha256(raw.encode()).hexdigest(),
        "Human",
        raw,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("2", ("Q12345",), "E2", "20", "Human", ("enzyme",), ()),
        ),
        annotations={"2": annotation},
        family_nodes=(FamilyNode("900", (), "enzyme"),),
        type_to_class={},
        family_to_class={"900": "Enzyme"},
        family_to_subclass={"900": "Enzymes"},
    )
    row = RawTargetRow(
        "row",
        {"target_id": "2", "uniprot": "Q12345", "organism": "Human"},
        "protein",
    )
    batch = _run(row, snapshot=snapshot)
    result = batch.rows[0].result
    assert result.iuphar_annotation_status == "partial"
    assert result.iuphar_subclass == "Enzymes"
    assert result.effective_class == "Enzyme"
    assert result.effective_subclasses == ("Enzymes",)
    payload = json.loads(render_batch(batch)["classification.json"].decode("utf-8"))
    assert payload[0]["iuphar_subclass"] == "Enzymes"
    assert payload[0]["effective_subclasses"] == ["Enzymes"]
    assert payload[0]["iuphar_annotation_status"] == "partial"


def test_mixed_local_family_nodes_preserve_official_partial_class():
    """Codex P2: local family records must not wipe an intact official graph."""
    raw = '{"id":"2","type":"enzyme"}'
    annotation = ProviderAnnotation(
        "2",
        None,
        ("900", "local:x"),
        hashlib.sha256(raw.encode()).hexdigest(),
        "Human",
        raw,
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("2", ("Q12345",), "E2", "20", "Human", ("enzyme",), ()),
        ),
        annotations={"2": annotation},
        family_nodes=(
            FamilyNode("900", (), "enzyme"),
            FamilyNode("local:x", ("900",), "enzyme"),
        ),
        type_to_class={},
        family_to_class={"900": "Enzyme"},
        family_to_subclass={"900": "Enzymes"},
    )
    row = RawTargetRow(
        "row",
        {"target_id": "2", "uniprot": "Q12345", "organism": "Human"},
        "protein",
    )
    output = _run(row, snapshot=snapshot).rows[0]
    result = output.result
    assert result.iuphar_annotation_status == "partial"
    assert result.iuphar_class == "Enzyme"
    assert result.iuphar_subclass == "Enzymes"
    assert result.effective_class == "Enzyme"
    assert result.effective_subclasses == ("Enzymes",)
    assert [path.root_to_leaf for path in output.direct.paths] == [("900",)]
    assert "contract_error" not in result.conflict_codes


def test_graph_defect_and_complex_do_not_promote_the_wrong_class():
    item = RawTargetRow("r1", {"target_id": "1", "organism": "Human"}, "protein")
    bad = _run(item, snapshot=_snapshot(broken=True)).rows[0]
    assert bad.result.iuphar_annotation_status == "partial"
    graph_error = next(d for d in bad.result.diagnostics if d.code == "graph_error")
    assert graph_error.evidence_id in bad.result.match_evidence_ids
    complex_row = RawTargetRow(
        "r2", {**item.fields, "component_ids": "iuphar:1;CHEMBL1"}, "complex"
    )
    batch = _run(complex_row)
    result = batch.rows[0].result
    assert result.decision_status == "requires_review"
    assert result.effective_class is None
    assert result.iuphar_class is None and result.matched_target_id is None
    assert [(row.component_id, row.iuphar_class) for row in batch.components] == [
        ("CHEMBL1", None),
        ("iuphar:1", "Receptor"),
    ]


@pytest.mark.parametrize("identity", ["bad/id", "bad\nid", "bad\rid"])
def test_invalid_evidence_identity_cannot_publish_derived_fields(identity):
    raw = {"uniprot": "P12345", "organism": "Human", "ec": "3.1.-.-"}
    batch = _run(RawTargetRow(identity, raw, "protein"))
    output = batch.rows[0]
    assert output.result.input_validation_status == "invalid_input"
    assert output.validated.taxon is None
    assert output.validated.uniprot_accessions == ()
    assert output.validated.ec_numbers == ()
    assert output.validated.normalized_fields == {}
    row = json.loads(render_batch(batch)["classification.json"])[0]
    assert row["taxon_id"] is None and row["uniprot_accessions"] == []
    assert row["normalized_fields"] == {} and row["ec_numbers"] is None
    assert row["raw_fields"] == raw


def test_legacy_render_excludes_unadmitted_extended_result_fields():
    batch = _run(
        RawTargetRow("row", {"target_id": "1", "organism": "Human"}, "protein")
    )
    row = json.loads(render_batch(batch)["classification.json"])[0]
    assert (
        not {
            "iuphar_family_name",
            "iuphar_family_id",
            "iuphar_type_name",
            "iuphar_type_index",
            "family_scope",
            "type_scope",
            "accepted_annotation_ids",
        }
        & row.keys()
    )


def test_auxiliary_xref_divergence_survives_primary_shortlist():
    """RF-002 / Codex P2: auxiliary hits outside the primary shortlist still diverge.

    Primary shortlist must not admit auxiliary targets into identity channels, but
    diagnostics look them up separately so same-species xref hits become
    ``auxiliary_uniprot_divergence`` rather than a false unknown.
    """
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P11111",), None, None, "Human", (), ()),
            CatalogTarget("2", ("Q88888",), None, None, "Human", (), ()),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    batch = _run(
        RawTargetRow(
            "aux-div",
            {
                "uniprot": "P11111",
                "uniprot_xref": "Q88888",
                "organism": "Human",
            },
            "protein",
        ),
        snapshot=snapshot,
    )
    result = batch.rows[0].result
    codes = {item.code for item in result.diagnostics}
    assert result.match_status == "matched"
    assert result.matched_target_id == "1"
    assert "auxiliary_uniprot_divergence" in codes
    assert "unknown_auxiliary_uniprot" not in codes


def test_auxiliary_shortlist_retains_same_id_distinct_variant():
    from iuphar_target_class.matching import (
        MatchQuery,
        resolve_match,
        validate_identity,
    )

    catalog = (
        CatalogTarget("1", ("P11111",), None, None, "Human", (), ()),
        CatalogTarget("1", ("Q88888",), None, None, "Human", (), ()),
    )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=catalog,
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    query = MatchQuery(
        None,
        ("P11111",),
        None,
        None,
        "Human",
        None,
        (),
        auxiliary_uniprot_ids=("Q88888",),
    )
    subset = pipeline._shortlist(query, snapshot)
    identities = pipeline._conflict_catalog(subset, snapshot)
    # Check the diagnostic helper independently: callers may provide only the
    # selected variant, and it must not suppress another row with the same ID.
    auxiliary = pipeline._auxiliary_diagnostic_catalog(query, subset, snapshot)
    assert auxiliary == catalog
    indexed = validate_identity(
        query,
        identities,
        pipeline.collect_candidates(query, subset),
        snapshot_complete=True,
        auxiliary_catalog=auxiliary,
    )
    assert indexed == resolve_match(query, catalog, snapshot_complete=True)
    assert not indexed.diagnostics


def test_identity_conflict_publishes_the_cross_species_witnesses():
    base = _snapshot()
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            base.catalog[0],
            replace(base.catalog[1], species="Mouse", uniprot_ids=("Q88888",)),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    batch = _run(
        RawTargetRow(
            "conflict",
            {"target_id": "1", "uniprot": "Q88888", "organism": "Human"},
            "protein",
        ),
        snapshot=snapshot,
    )
    result = batch.rows[0].result
    assert result.match_status == "identity_conflict"
    assert result.candidate_target_ids == ("1", "2")
    rendered = render_batch(batch)
    assert {row["target_id"] for row in json.loads(rendered["candidates.json"])} == {
        "1",
        "2",
    }
    evidence_sources = {
        row["source_id"] for row in json.loads(rendered["evidence.json"])
    }
    assert {"1", "2"}.issubset(evidence_sources)
    assert "primary_uniprot" in evidence_sources
    assert result.effective_class is None
    only_mouse = _run(
        RawTargetRow("filtered", {"uniprot": "Q88888", "organism": "Human"}, "protein"),
        snapshot=snapshot,
    )
    assert only_mouse.rows[0].result.match_status != "matched"


def test_shortlist_reports_cross_species_accession_conflict():
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P99999",), None, None, "9606", ("Shared",), ()),
            CatalogTarget("1", ("P12345",), None, None, "10090", ("Shared",), ()),
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    conflict = _run(
        RawTargetRow("q", {"uniprot": "P12345", "organism": "9606"}, "protein"),
        snapshot=snapshot,
    )
    assert conflict.rows[0].result.match_status == "identity_conflict"
    matched = _run(
        RawTargetRow("ok", {"uniprot": "P99999", "organism": "9606"}, "protein"),
        snapshot=snapshot,
    )
    assert matched.rows[0].result.match_status == "matched"


def test_confirmed_annotation_supplies_missing_taxon_without_rewriting_input():
    original = {"target_id": "1"}
    batch = _run(RawTargetRow("exact", original, "protein"))
    output = batch.rows[0]
    assert output.result.match_status == "matched"
    assert output.annotation.taxon == output.validated.taxon == "Human"
    assert output.validated.raw_fields == original
    assert output.validated.normalized_fields["organism"] is None
    assert (
        json.loads(render_batch(batch)["classification.json"])[0]["taxon_id"] == "Human"
    )
    ambiguous = _run(RawTargetRow("ambiguous", {"uniprot": "Q12345"}, "protein")).rows[
        0
    ]
    assert ambiguous.result.match_status != "matched"
    assert ambiguous.validated.taxon is None


def test_legacy_original_bytes_and_outputs_preserved(tmp_path):
    path = tmp_path / "legacy.csv"
    content = (
        b"input_row_id,target_kind,target_id,old_iuphar_class\nr1,protein,1,Legacy\n"
    )
    path.write_bytes(content)
    result = _run(*read_legacy_batch(content))
    artifacts = render_batch(result)
    row = json.loads(artifacts["classification.json"])[0]
    assert row["legacy_iuphar_class"] == "Legacy" and row["iuphar_class"] == "Receptor"
    assert set(artifacts) == {
        "classification.json",
        "evidence.json",
        "candidates.json",
        "components.json",
        "diagnostics.json",
        "metrics.json",
    }
    args = {
        "root": tmp_path,
        "snapshot_id": "fixture",
        "rules_version": "rules",
        "run_id": "fixed",
        "result": result,
    }
    assert publish_batch(path, **args) is not None
    assert publish_batch(path, **args) is None
    assert path.read_bytes() == content


@pytest.mark.parametrize(
    "raw,categories,depths,levels",
    [
        ("3.1.-.-", ["Hydrolases"], [2], [["3", "3.1"]]),
        (
            "1.1.1.1;3.1.-.-",
            ["Oxidoreductases", "Hydrolases"],
            [4, 2],
            [["1", "1.1", "1.1.1", "1.1.1.1"], ["3", "3.1"]],
        ),
    ],
)
def test_render_preserves_ec_categories_and_confirmed_depth(
    raw, categories, depths, levels
):
    batch = _run(RawTargetRow("ec-row", {"ec": raw}, "protein"))
    row = json.loads(render_batch(batch)["classification.json"])[0]
    assert row["raw_fields"]["ec"] == raw
    assert row["ec_categories"] == categories
    assert row["multiple_ec_categories"] is (len(categories) > 1)
    assert [number["depth"] for number in row["ec_numbers"]] == depths
    assert [number["confirmed_levels"] for number in row["ec_numbers"]] == levels


def test_diagnostic_evidence_resolves_or_is_explicitly_absent():
    batch = _run(
        RawTargetRow(
            "prediction",
            {"predicted_l1": "Enzyme", "predicted_l2": "Receptor"},
            "protein",
        ),
        RawTargetRow("bad-ec", {"ec": "bad"}, "protein"),
        RawTargetRow("direct", {"target_id": "1"}, "protein"),
    )
    rendered = render_batch(batch)
    witnesses = {item["evidence_id"] for item in json.loads(rendered["evidence.json"])}
    diagnostics = json.loads(rendered["diagnostics.json"])
    assert all(
        item["evidence_id"] is None or item["evidence_id"] in witnesses
        for item in diagnostics
    )
    predicted = [item for item in diagnostics if item["code"] == "candidate_only"]
    assert len(predicted) == 2 and all(
        item["evidence_id"] is None for item in predicted
    )
    row = next(row for row in batch.rows if row.result.input_row_id == "prediction")
    assert row.result.effective_class is None


def test_unexpected_dangling_diagnostic_is_a_contract_defect(monkeypatch):
    original = pipeline.apply_local

    def broken(*args, **kwargs):
        local = original(*args, **kwargs)
        return replace(
            local,
            diagnostics=(
                *local.diagnostics,
                Diagnostic(
                    "unexpected_witness",
                    "warning",
                    "missing real evidence",
                    "not-in-table",
                ),
            ),
        )

    monkeypatch.setattr(pipeline, "apply_local", broken)
    with pytest.raises(ContractDefect, match="unresolvable diagnostic"):
        _run(RawTargetRow("row", {"target_id": "1"}, "protein"))


def test_csv_pipeline_writes_parity_outside_the_proof_package(tmp_path):
    path = tmp_path / "source.csv"
    content = b"input_row_id,target_kind,target_id\nr1,protein,1\n"
    path.write_bytes(content)
    seal = seal_difference_bases(())
    result, output = run_csv_pipeline(
        path,
        root=tmp_path,
        snapshot=_snapshot(),
        provenance=_provenance(),
        run_id="fixed",
        parity=ParityPublication(
            original_m=(
                {
                    "input_row_id": "r1",
                    "target_id": "1",
                    "target_kind": "protein",
                    "iuphar_class": "Enzyme",
                    "iuphar_subclass": "Hydrolase",
                    "iuphar_family_ids": '["other"]',
                    "iuphar_family_paths": json.dumps(
                        [
                            {
                                "root_to_leaf": ["family"],
                                "leaf_to_root": "family",
                                "family_id": "family",
                            }
                        ],
                        indent=2,
                    ),
                    "conflict_codes": '["review"]',
                    "matched_target_id": "9",
                },
            ),
            basis_seal=seal,
        ),
    )
    assert output is not None and path.read_bytes() == content
    package = json.loads(output.read_text(encoding="utf-8"))
    assert M_PARITY_REPORT_FILENAME not in package["artifacts"]
    assert set(package["artifacts"]) <= PROOF_VERIFICATION_ARTIFACTS
    assert M_PARITY_REPORT_FILENAME not in render_batch(result)
    report = json.loads(
        (tmp_path / M_PARITY_REPORT_FILENAME).read_text(encoding="utf-8")
    )
    pair = next(
        item
        for item in report["comparisons"]
        if item["pair"] == "original_m:new_result"
    )
    fields = {item["field"]: item for item in pair["differences"]}
    assert fields["iuphar_class"]["old_value"] == "Enzyme"
    assert fields["iuphar_class"]["new_value"] == "Receptor"
    assert fields["iuphar_class"]["disposition"] == "unexplained"
    assert fields["iuphar_subclass"]["old_value"] == "Hydrolase"
    assert fields["iuphar_subclass"]["disposition"] == "new_unavailable"
    assert fields["iuphar_family_ids"]["old_value"] == '["other"]'
    assert fields["iuphar_family_ids"]["new_value"] == '["family"]'
    assert "iuphar_family_paths" not in fields
    assert fields["conflict_codes"]["old_value"] == '["review"]'
    assert fields["conflict_codes"]["new_value"] == "[]"
    assert fields["conflict_codes"]["disposition"] == "unexplained"
    assert fields["matched_target_id"]["old_value"] == "9"
    assert fields["matched_target_id"]["new_value"] == "1"
    assert pair["class_agreement_count"] == 0
    assert report["biological_accuracy"] is None
    assert report["basis_set_sha256"] == seal.basis_set_sha256


def test_same_chembl_id_does_not_drop_rows_and_io_keeps_source_fields(tmp_path):
    path = tmp_path / "source.csv"
    original = (
        b"input_row_id,target_kind,target_id,target_chembl_id,isoform_id,isoform_suffix\n"
        b"r1,protein,1,CHEMBL1,P12345-2,-2\n"
        b"r2,protein,99,CHEMBL1,,\n"
    )
    path.write_bytes(original)
    result, output = run_csv_pipeline(
        path,
        root=tmp_path,
        snapshot=_snapshot(),
        provenance=_provenance(),
        run_id="fixed",
    )
    assert output is not None and path.read_bytes() == original
    rows = json.loads(render_batch(result)["classification.json"])
    assert [(x["input_row_id"], x["target_chembl_id"]) for x in rows] == [
        ("r1", "CHEMBL1"),
        ("r2", "CHEMBL1"),
    ]
    assert rows[0]["isoform_id"] == "P12345-2" and rows[0]["isoform_suffix"] == "-2"
    assert (
        rows[0]["provider_release"] == "fixture-release"
        and len(rows[0]["payload_sha256"]) == 64
    )
    assert rows[1]["effective_class"] is None


def test_approved_runtime_uses_exact_merged_mapping_release():
    raw = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("1",),
        hashlib.sha256(raw.encode()).hexdigest(),
        None,
        raw,
    )
    args = {
        "snapshot_id": "fixture",
        "complete": False,
        "catalog": (CatalogTarget("1", (), None, None, None, (), ()),),
        "annotations": {"1": annotation},
    }
    with pytest.raises(ValueError, match="does not match approved mapping"):
        pipeline.IndexedSnapshot.from_approved_gtopdb(release="stale", **args)
    ready = pipeline.IndexedSnapshot.from_approved_gtopdb(release="2026.3.1", **args)
    assert len(ready.family_to_class) == 744 and "694" not in ready.family_to_class
    assert ready.family_to_subclass
    row = _run(RawTargetRow("r1", {"target_id": "1"}, "protein"), snapshot=ready).rows[
        0
    ]
    assert row.result.iuphar_class == "Receptor"
    assert row.result.iuphar_mapping_version == "2026.3.1"


def test_approved_snapshot_blocks_a_graph_with_a_missing_parent(monkeypatch):
    monkeypatch.setattr(pipeline, "FAMILY_ROWS", ((1, "gpcr", (9,)),))
    raw = '{"id":"1","type":"gpcr"}'
    annotation = ProviderAnnotation(
        "1",
        "gpcr",
        ("1",),
        hashlib.sha256(raw.encode()).hexdigest(),
        None,
        raw,
    )
    with pytest.raises(ValueError, match="отсутствующий родитель"):
        pipeline.IndexedSnapshot.from_approved_gtopdb(
            snapshot_id="fixture",
            release="2026.3.1",
            complete=False,
            catalog=(CatalogTarget("1", (), None, None, None, (), ()),),
            annotations={"1": annotation},
        )


def test_explicit_subclass_reaches_the_row_and_an_unrelated_cycle_blocks_it():
    base = _snapshot()
    classified = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=base.families["family"],
        type_to_class=dict(base.type_to_class),
        family_to_class={"family": "Receptor"},
        family_to_subclass={"family": "Kinase"},
    )
    row = _run(
        RawTargetRow("row-a", {"target_id": "1", "organism": "Human"}, "protein"),
        snapshot=classified,
    ).rows[0]
    assert row.result.iuphar_class == "Receptor"
    assert row.result.iuphar_subclass == "Kinase"
    assert row.result.effective_class == "Receptor"
    assert row.result.effective_source == "iuphar_normalized"
    assert row.result.effective_subclasses == ("Kinase",)
    assert "contract_error" not in row.result.conflict_codes
    mutable = {"family": "Kinase"}
    replaced = replace(classified, family_to_subclass=mutable)
    mutable["family"] = "Other"
    assert replaced.family_to_subclass["family"] == "Kinase"
    blank_map = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=base.families["family"],
        type_to_class=dict(base.type_to_class),
        family_to_class=dict(base.family_to_class),
        family_to_subclass={"family": " "},
    )
    blank_row = _run(
        RawTargetRow("row-blank", {"target_id": "1", "organism": "Human"}, "protein"),
        snapshot=blank_map,
    ).rows[0]
    assert blank_row.result.iuphar_subclass is None
    assert blank_row.result.effective_subclasses == ()
    assert row.direct is not None
    partial = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=base.families["family"],
        type_to_class={},
        family_to_class={"family": "Receptor"},
        family_to_subclass={"family": "Kinase"},
    )
    partial_row = _run(
        RawTargetRow("row-b", {"target_id": "1", "organism": "Human"}, "protein"),
        snapshot=partial,
    ).rows[0]
    assert partial_row.result.iuphar_annotation_status == "partial"
    assert partial_row.result.iuphar_subclass == "Kinase"
    assert partial_row.result.effective_subclasses == ("Kinase",)
    assert partial_row.result.effective_source == "iuphar_normalized"
    assert "contract_error" not in partial_row.result.conflict_codes
    blocked = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=(
            *base.families["family"],
            FamilyNode("left", ("right",), "other"),
            FamilyNode("right", ("left",), "other"),
        ),
        type_to_class=dict(base.type_to_class),
        family_to_class=dict(base.family_to_class),
        family_to_subclass={"family": "Kinase"},
    )
    bad = _run(
        RawTargetRow("row-a", {"target_id": "1", "organism": "Human"}, "protein"),
        snapshot=blocked,
    ).rows[0]
    assert bad.result.iuphar_subclass is None
    assert any(item.message == "цикл" for item in bad.result.diagnostics)


def test_padded_subclass_label_stays_allowed_and_keeps_the_class():
    base = _snapshot()
    classified = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=base.families["family"],
        type_to_class=dict(base.type_to_class),
        family_to_class={"family": "Receptor"},
        family_to_subclass={"family": " Kinase "},
    )
    row = _run(
        RawTargetRow("row-pad", {"target_id": "1", "organism": "Human"}, "protein"),
        snapshot=classified,
    ).rows[0]
    assert row.result.iuphar_subclass == "Kinase"
    assert row.result.effective_class == "Receptor"
    assert row.result.effective_source == "iuphar_normalized"
    assert row.result.effective_subclasses == ("Kinase",)
    assert "contract_error" not in row.result.conflict_codes
    partial = pipeline.IndexedSnapshot.build(
        snapshot_id=base.snapshot_id,
        mapping_version=base.mapping_version,
        complete=base.complete,
        catalog=base.catalog,
        annotations=dict(base.annotations),
        family_nodes=base.families["family"],
        type_to_class={},
        family_to_class={"family": "Receptor"},
        family_to_subclass={"family": " Kinase ", "other": " "},
    )
    partial_row = _run(
        RawTargetRow(
            "row-pad-partial", {"target_id": "1", "organism": "Human"}, "protein"
        ),
        snapshot=partial,
    ).rows[0]
    assert partial_row.result.iuphar_annotation_status == "partial"
    assert partial_row.result.iuphar_subclass == "Kinase"
    assert partial_row.result.effective_subclasses == ("Kinase",)
    assert partial_row.result.effective_source == "iuphar_normalized"
    assert "contract_error" not in partial_row.result.conflict_codes


def _stage0_fixture(tmp_path):
    names = (
        "content_checks.csv",
        "m_code_versions.csv",
        "provenance_map.csv",
        "stage_report.json",
    )
    for name in names:
        (tmp_path / name).write_bytes(name.encode())
    raw = b"input_row_id,target_kind,target_id\nr1,protein,1\n"
    copy = tmp_path / "frozen.bin"
    copy.write_bytes(raw)
    manifest = tmp_path / "manifest.json"
    doc = {
        "artifact": "stage0_manifest",
        "stage": "0",
        "artifact_sha256": {
            name: hashlib.sha256(name.encode()).hexdigest() for name in names
        },
        "copies": [
            {
                "source_path": "source.csv",
                "copy_path": "frozen.bin",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "byte_count": len(raw),
            }
        ],
    }
    manifest.write_text(json.dumps(doc), encoding="utf-8")
    return (
        manifest,
        copy,
        VolumePlan(
            hashlib.sha256(manifest.read_bytes()).hexdigest(),
            ("source.csv",),
            1,
            "owning test fixture only",
            "owning test fixture only",
        ),
    )


_PROJECT_TARGET_CSV = (
    b"target_chembl_id,isoform_ids,isoform_names,isoforms,organism,pH_dependence,primaryAccession,target_names,target_uniprot_id\n"
    b"CHEMBL1,,,,Human,,P12345,Receptor,P12345\n"
)


def test_project_names_are_separate_channels_and_cannot_hide_ambiguity():
    raw = _PROJECT_TARGET_CSV.replace(b",Receptor,", b",receptor | shared,")
    rows = read_chembl_target_csv_v1(
        raw, source_path="target.csv", target_kind="protein"
    )
    assert rows[0].fields["target_names"] == "receptor | shared"
    assert (
        rows[0].fields["name"] == "receptor" and rows[0].fields["synonyms"] == "shared"
    )
    batch = _run(*rows)
    assert batch.rows[0].result.match_status == "ambiguous"
    assert batch.rows[0].result.candidate_target_ids == ("1", "2", "3")
    assert batch.rows[0].result.effective_class is None


def test_stage0_original_target_copies_use_frozen_explicit_profiles(tmp_path):
    manifest, _, plan = _stage0_fixture(tmp_path)
    document = json.loads(manifest.read_bytes())
    copies = []
    profiles = []
    for name in ("targets-a.csv", "targets-b.csv"):
        copy = tmp_path / (name + ".frozen")
        copy.write_bytes(_PROJECT_TARGET_CSV)
        copies.append(
            {
                "source_path": name,
                "copy_path": copy.name,
                "sha256": hashlib.sha256(_PROJECT_TARGET_CSV).hexdigest(),
                "byte_count": len(_PROJECT_TARGET_CSV),
            }
        )
        profiles.append(SourceImport(name, "chembl_target_csv_v1", "protein"))
    document["copies"] = copies
    manifest.write_text(json.dumps(document), encoding="utf-8")
    plan = replace(
        plan,
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        selected_source_paths=tuple(p.source_path for p in profiles),
        expected_rows=2,
        source_imports=tuple(profiles),
    )
    cohort = load_admitted_cohort(manifest, plan)
    assert len({row.input_row_id for row in cohort.rows}) == 2
    with pytest.raises(ValueError, match="complete pinned Stage-0"):
        run_admitted_volume(
            manifest_path=manifest,
            plan=replace(
                plan,
                selected_source_paths=(profiles[0].source_path,),
                source_imports=(profiles[0],),
                expected_rows=1,
            ),
            snapshot=_snapshot(),
            provenance=_provenance(),
            run_id="subset",
            output_dir=tmp_path / "subset-volume",
        )
    assert not (tmp_path / "subset-volume").exists()
    for row in cohort.rows:
        assert row.target_kind == "protein"
        assert row.fields["target_chembl_id"] == "CHEMBL1"
        assert "target_id" not in row.fields
        assert row.fields["uniprot"] == row.fields["primaryAccession"] == "P12345"
        assert row.fields["organism"] == "Human"
        assert row.fields["source_record"] == "1"
    for entry in copies:
        assert (tmp_path / entry["copy_path"]).read_bytes() == _PROJECT_TARGET_CSV
    output = tmp_path / "volume"
    ticks = iter((1.0, 1.001))

    def clock():
        frozen = json.loads((output / "volume-config.json").read_bytes())
        assert frozen["source_imports"] == [
            {
                "source_path": p.source_path,
                "format_version": p.format_version,
                "target_kind": p.target_kind,
            }
            for p in profiles
        ]
        return next(ticks)

    _, result = run_admitted_volume(
        manifest_path=manifest,
        plan=plan,
        snapshot=_snapshot(),
        provenance=_provenance(),
        run_id="fixture",
        output_dir=output,
        clock=clock,
    )
    assert result["biological_accuracy_accepted"] is False
    with pytest.raises(ValueError, match="invalid CSV header"):
        load_admitted_cohort(manifest, replace(plan, source_imports=()))
    with pytest.raises(ValueError, match="duplicate or unselected"):
        load_admitted_cohort(
            manifest, replace(plan, source_imports=(*profiles, profiles[0]))
        )


@pytest.mark.parametrize("kind", ["", "inferred", "unknown"])
def test_original_target_import_never_guesses_kind(kind):
    with pytest.raises(ValueError, match="explicit target kind"):
        read_chembl_target_csv_v1(
            _PROJECT_TARGET_CSV, source_path="target.csv", target_kind=kind
        )


def test_volume_refuses_changed_cohort_and_records_config_before_run(tmp_path):
    manifest, copy, plan = _stage0_fixture(tmp_path)
    output = tmp_path / "result"
    stamps = iter((100.0, 100.01))

    def clock():
        assert (output / "volume-config.json").is_file()
        return next(stamps)

    batch, report = run_admitted_volume(
        manifest_path=manifest,
        plan=plan,
        snapshot=_snapshot(),
        provenance=_provenance(),
        run_id="fixture",
        output_dir=output,
        clock=clock,
    )
    assert batch.rows[0].result.effective_class == "Receptor"
    assert report["status"] == "PASS" and not report["biological_accuracy_accepted"]
    copy.write_bytes(copy.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="cohort source bytes differ"):
        load_admitted_cohort(manifest, plan)


@pytest.mark.parametrize("admission_complete", [True, False, None])
def test_volume_respects_scoped_admission_without_global_absence_claims(
    tmp_path, admission_complete
):
    manifest, _, plan = _stage0_fixture(tmp_path)
    scoped = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=False,
        admission_complete=admission_complete,
        catalog=(),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    output = tmp_path / "scoped-volume"
    kwargs = {
        "manifest_path": manifest,
        "plan": plan,
        "snapshot": scoped,
        "provenance": _provenance(),
        "run_id": "scoped-fixture",
        "output_dir": output,
    }
    if not admission_complete:
        with pytest.raises(ValueError, match="admitted snapshot scope"):
            run_admitted_volume(**kwargs)
        assert not output.exists()
        return
    batch, report = run_admitted_volume(**kwargs)
    assert report["status"] == "PASS"
    assert report["biological_accuracy_accepted"] is False
    assert batch.rows[0].result.match_status == "source_unavailable"
    assert batch.rows[0].result.iuphar_class is None
    assert batch.rows[0].result.matched_target_id is None


def test_legacy_target_all_without_provenance_does_not_create_direct():
    source = (
        b"input_row_id,target_kind,target_id,old_iuphar_class\n"
        b"legacy-orphan,protein,99,Receptor\n"
    )
    batch = _run(*read_legacy_batch(source))
    row = json.loads(render_batch(batch)["classification.json"])[0]
    assert row["legacy_iuphar_class"] == "Receptor"
    assert row["raw_fields"]["old_iuphar_class"] == "Receptor"
    assert row["match_status"] == "not_found"
    assert row["effective_class"] is None and row["iuphar_class"] is None
    assert not row["match_evidence_ids"]


def test_heterogeneous_complex_retains_distinct_classes_without_promoting_either():
    annotations = {}
    for key, kind in (("1", "gpcr"), ("2", "enzyme")):
        raw = json.dumps({"id": key, "type": kind})
        annotations[key] = ProviderAnnotation(
            key, kind, (), hashlib.sha256(raw.encode()).hexdigest(), "Human", raw
        )
    catalog = _snapshot().catalog
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=catalog,
        annotations=annotations,
        family_nodes=(),
        type_to_class={"gpcr": "Receptor", "enzyme": "Enzyme"},
        family_to_class={},
    )
    row = RawTargetRow(
        "complex", {"target_id": "1", "component_ids": "iuphar:1;iuphar:2"}, "complex"
    )
    batch = _run(row, snapshot=snapshot)
    assert batch.rows[0].result.decision_status == "requires_review"
    assert batch.rows[0].result.effective_class is None
    assert batch.rows[0].result.iuphar_class is None
    assert {(item.component_id, item.iuphar_class) for item in batch.components} == {
        ("iuphar:1", "Receptor"),
        ("iuphar:2", "Enzyme"),
    }
    assert all(item.payload_sha256 for item in batch.components)


def test_distinct_chembl_rows_keep_conflicting_direct_evidence():
    annotations = {}
    for key, kind, families in (
        ("1", "gpcr", ("family-gpcr", "family-enzyme")),
        ("2", "enzyme", ("family-enzyme",)),
    ):
        raw = json.dumps({"id": key, "type": kind, "families": families})
        annotations[key] = ProviderAnnotation(
            key, kind, families, hashlib.sha256(raw.encode()).hexdigest(), "Human", raw
        )
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=_snapshot().catalog,
        annotations=annotations,
        family_nodes=(
            FamilyNode("family-gpcr", (), "gpcr"),
            FamilyNode("family-enzyme", (), "enzyme"),
        ),
        type_to_class={"gpcr": "Receptor", "enzyme": "Enzyme"},
        family_to_class={"family-gpcr": "Receptor", "family-enzyme": "Enzyme"},
    )
    batch = _run(
        RawTargetRow("a", {"target_id": "1", "target_chembl_id": "CHEMBL1"}, "protein"),
        RawTargetRow("b", {"target_id": "2", "target_chembl_id": "CHEMBL1"}, "protein"),
        snapshot=snapshot,
    )
    rows = json.loads(render_batch(batch)["classification.json"])
    assert len(rows) == 2
    assert [x["target_chembl_id"] for x in rows] == ["CHEMBL1", "CHEMBL1"]
    assert rows[0]["iuphar_annotation_status"] == "conflicting"
    assert rows[0]["iuphar_class"] is None
    assert set(rows[0]["iuphar_class_candidates"]) == {"Receptor", "Enzyme"}
    assert rows[1]["iuphar_class"] == "Enzyme"
    assert all(row["match_evidence_ids"] for row in rows)


@pytest.mark.parametrize("business", ["{", "[]", "null"])
def test_bad_business_json_is_isolated_from_other_batch_rows(business):
    from iuphar_target_class.identifier_roles import RANKED_CLASS_POLICY_VERSION

    batch = pipeline.classify_batch(
        (
            RawTargetRow("bad", {"source_business_data": business}, "protein"),
            RawTargetRow(
                "good",
                {"target_id": "1", "organism": "Human", "source_business_data": "{}"},
                "protein",
            ),
        ),
        snapshot=_snapshot(),
        provenance=replace(
            _provenance(), matching_policy_version=RANKED_CLASS_POLICY_VERSION
        ),
        run_id="fixed",
    )
    rows = {row.result.input_row_id: row.result for row in batch.rows}
    assert rows["bad"].input_validation_status == "invalid_input"
    assert "source_business_data must be a JSON object" in rows["bad"].input_errors
    assert rows["good"].input_validation_status == "valid"
    assert rows["good"].matched_target_id == "1"


def test_ranked_full_name_is_indexed_outside_names_and_synonyms():
    from iuphar_target_class.identifier_roles import RANKED_CLASS_POLICY_VERSION

    old = _snapshot()
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(
            replace(
                old.catalog[0],
                names=("short",),
                synonyms=(),
                full_names=("Official receptor name",),
            ),
        ),
        annotations=old.annotations,
        family_nodes=(FamilyNode("family", (), "gpcr"),),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    batch = pipeline.classify_batch(
        (
            RawTargetRow(
                "full-name",
                {"name": "Official receptor name", "organism": "Human"},
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=replace(
            _provenance(), matching_policy_version=RANKED_CLASS_POLICY_VERSION
        ),
        run_id="fixed",
    )
    assert batch.rows[0].result.matched_target_id == "1"
    assert batch.rows[0].result.iuphar_class == "Receptor"


@pytest.mark.parametrize(
    "policy",
    [
        "hgnc-primary-uniprot-priority-v1",
        "hgnc-uniprot-channel-ec-v1",
        "hgnc-uniprot-name-ec-keyword-v1",
        "hgnc-uniprot-name-ec-keyword-tf-v1",
    ],
)
@pytest.mark.parametrize(
    ("accession", "status"),
    [("P22222", "identity_conflict"), ("Q99999", "ambiguous")],
)
def test_conflicting_or_unknown_primary_never_yields_direct_class(
    policy, accession, status
):
    catalog = (
        CatalogTarget("1", ("P11111",), None, None, "9606", ("Known protein",), ()),
        CatalogTarget("2", ("P22222",), None, None, "10090", (), ()),
    )
    raw = '{"targetId":"1","type":"gpcr","taxonId":"9606"}'
    snapshot = pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=catalog,
        annotations={
            "1": ProviderAnnotation(
                "1", "gpcr", (), hashlib.sha256(raw.encode()).hexdigest(), "9606", raw
            )
        },
        family_nodes=(),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    batch = pipeline.classify_batch(
        (
            RawTargetRow(
                "mixed",
                {
                    "uniprot": f"P11111|{accession}",
                    "organism": "9606",
                    "name": "Known protein",
                },
                "protein",
            ),
        ),
        snapshot=snapshot,
        provenance=replace(_provenance(), matching_policy_version=policy),
        run_id="fixed",
    )
    result = batch.rows[0].result
    assert result.match_status == status
    assert result.matched_target_id is None
    assert result.iuphar_class is None
    assert result.effective_class is None


def _two_class_snapshot():
    catalog = (
        CatalogTarget("1", ("P12345",), "R1", "10", "Human", ("receptor",), ()),
        CatalogTarget("2", ("Q12345",), "E2", "20", "Human", ("enzyme",), ()),
    )
    annotations = {}
    for target_id, family_type, family_id in (
        ("1", "gpcr", "10"),
        ("2", "enzyme", "20"),
    ):
        raw = f'{{"id":"{target_id}","type":"{family_type}"}}'
        annotations[target_id] = ProviderAnnotation(
            target_id,
            family_type,
            (family_id,),
            hashlib.sha256(raw.encode()).hexdigest(),
            "Human",
            raw,
        )
    return pipeline.IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=catalog,
        annotations=annotations,
        family_nodes=(
            FamilyNode("10", (), "gpcr"),
            FamilyNode("20", (), "enzyme"),
        ),
        type_to_class={"gpcr": "Receptor", "enzyme": "Enzyme"},
        family_to_class={"10": "Receptor", "20": "Enzyme"},
        type_to_subclass={
            "gpcr": "G protein-coupled receptors",
            "enzyme": "Kinases",
        },
        family_to_subclass={
            "10": "G protein-coupled receptors",
            "20": "Kinases",
        },
    )


def _classified_pair():
    return pipeline.classify_batch(
        (
            RawTargetRow("a", {"target_id": "1", "organism": "Human"}, "protein"),
            RawTargetRow(
                "b",
                {"target_id": "2", "uniprot": "Q12345", "organism": "Human"},
                "protein",
            ),
        ),
        snapshot=_two_class_snapshot(),
        provenance=_provenance(),
        run_id="fixed",
    )


def _projection_rows(batch):
    return [
        {
            "target_id": row.result.matched_target_id,
            "effective_class": row.result.effective_class,
            "effective_subclasses": list(row.result.effective_subclasses),
            "effective_source": row.result.effective_source,
            "decision_status": row.result.decision_status,
        }
        for row in batch.rows
    ]


def test_batch_metrics_miss_swapped_classes_that_full_keys_detect():
    batch = _classified_pair()
    left, right = batch.rows
    assert left.result.effective_class == "Receptor"
    assert right.result.effective_class == "Enzyme"
    swapped = (
        replace(
            left,
            result=replace(
                left.result,
                effective_class=right.result.effective_class,
                effective_subclasses=right.result.effective_subclasses,
            ),
        ),
        replace(
            right,
            result=replace(
                right.result,
                effective_class=left.result.effective_class,
                effective_subclasses=left.result.effective_subclasses,
            ),
        ),
    )
    before = dict(pipeline._batch_metrics(list(batch.rows), 0))
    after = dict(pipeline._batch_metrics(list(swapped), 0))
    assert before == after == {
        "rows": 2,
        "invalid_rows": 0,
        "classified_rows": 2,
        "class_null": 0,
    }
    expected = _projection_rows(batch)
    actual = [
        expected[0]
        | {
            "effective_class": expected[1]["effective_class"],
            "effective_subclasses": expected[1]["effective_subclasses"],
        },
        expected[1]
        | {
            "effective_class": expected[0]["effective_class"],
            "effective_subclasses": expected[0]["effective_subclasses"],
        },
    ]
    diffs = []
    for before_row, after_row in zip(expected, actual, strict=True):
        if before_row["effective_class"] != after_row["effective_class"]:
            diffs.append(before_row["target_id"])
    assert diffs == ["1", "2"]


def test_batch_metrics_miss_lost_second_subclass():
    batch = _classified_pair()
    row = batch.rows[0]
    filled = replace(
        row,
        result=replace(
            row.result,
            effective_subclasses=("G protein-coupled receptors", "Kinase"),
        ),
    )
    lost = replace(
        filled,
        result=replace(
            filled.result,
            effective_subclasses=("G protein-coupled receptors",),
        ),
    )
    before = dict(pipeline._batch_metrics([filled], 0))
    after = dict(pipeline._batch_metrics([lost], 0))
    assert before == after
    assert before["classified_rows"] == 1
    assert filled.result.effective_subclasses != lost.result.effective_subclasses
    assert set(lost.result.effective_subclasses) < set(filled.result.effective_subclasses)


def test_jun_records_kernel_metrics_apart_from_projection_metrics():
    from bioetl.domain.entities.target_classification_boundary import (
        TargetClassificationInput,
    )
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        load_profile,
    )
    from bioetl.infrastructure.adapters.iuphar.adapter_inputs import adapt_inputs
    from bioetl.infrastructure.adapters.iuphar.detail_projection import (
        project_batch_metrics,
    )

    profile_path = (
        Path(__file__).resolve().parents[3]
        / "configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"
    )
    profile = load_profile(
        profile_path,
        "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716",
    )
    business = {
        "target_id": "CHEMBL4977",
        "pref_name": "Transcription factor Jun",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": 9606,
        "organism": "Homo sapiens",
        "component_accessions": '["P05412"]',
    }
    item = TargetClassificationInput("chembl.target:CHEMBL4977", business)
    eligible, early = adapt_inputs(
        (item,), profile, include_detail=True, include_extended=False
    )
    assert early == {}
    classified = pipeline.classify_batch(
        tuple(eligible),
        snapshot=profile.snapshot.snapshot,
        provenance=replace(
            _provenance(),
            snapshot_id=profile.snapshot.snapshot.snapshot_id,
            matching_policy_version=profile.matching_policy_version,
            rules_version=profile.rules_version,
            schema_version=profile.classification_schema_version,
        ),
        run_id="jun-14679",
    )
    kernel = classified.rows[0].result
    kernel_metrics = dict(pipeline._batch_metrics(list(classified.rows), 0))
    adapter = IupharTargetClassificationAdapter(profile)
    projected = adapter.classify_batch(
        (item,),
        run_id="jun-14679",
        run_started_at="2026-12-21T00:00:00Z",
    )
    projection = projected.results[0].projection
    projection_metrics = project_batch_metrics(
        classified.metrics,
        {projected.results[0].input_row_id: projected.results[0]},
        len(eligible),
    )
    assert kernel.decision_status == "resolved"
    assert kernel.effective_class == "Receptor.Nuclear receptor"
    assert projection["decision_status"] == "resolved"
    assert projection["effective_class"] == "Receptor.Nuclear receptor"
    assert kernel_metrics == {
        "rows": 1,
        "invalid_rows": 0,
        "classified_rows": 1,
        "class_null": 0,
    }
    assert projection_metrics == {
        **kernel_metrics,
        "not_applicable": 0,
    }
    assert dict(projected.metrics) == projection_metrics
    assert kernel_metrics is not projection_metrics
