"""Synthetic engineering fixtures; no real reference admission is implied.

EX-010 exact-scope projection (#13587), kept alongside consensus annotation tests.
"""

from __future__ import annotations

import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.detail_projection import row_result
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import RawTargetRow, RunProvenance
from iuphar_target_class.normalization import validate_input
from iuphar_target_class.pipeline import (
    IndexedSnapshot,
    classify_batch,
    classify_target,
)
from iuphar_target_class.pipeline_io import render_batch
from iuphar_target_class.reference_annotations import (
    ExactScopeReference,
    FamilyName,
    resolve_reference_projection,
    validate_exact_scope_projection,
)
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)

P = Provenance("fixture", "row", "hash", "decision")


def reference(*, memberships=None, types=None, names=None, limit=20):
    return ExactScopeReference(
        "fixture",
        "test-dictionary-v1",
        ReferenceCatalog(
            (),
            tuple(
                memberships
                if memberships is not None
                else (Membership("1", "0320", "Human", "protein", None, P),)
            ),
            (),
            tuple(
                types
                if types is not None
                else (
                    TypeAssertion("1", "Receptor", "1-02", "Human", "protein", None, P),
                )
            ),
            (),
            (),
            Limits(limit, 20),
        ),
        tuple(names if names is not None else (FamilyName("0320", "Family", P),)),
    )


def snapshot():
    return IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=True,
        catalog=(CatalogTarget("1", ("P12345",), "GENE", "10", "Human", (), ()),),
        annotations={},
        family_nodes=(FamilyNode("family", (), ""),),
        type_to_class={},
        family_to_class={},
    )


def batch(ref=None, *, required=False):
    return classify_batch(
        (RawTargetRow("row", {"uniprot": "P12345", "organism": "Human"}, "protein"),),
        snapshot=snapshot(),
        provenance=RunProvenance("fixture", "v1", "v1", "v1", "t", "t"),
        run_id="test",
        extended_reference=ref,
        require_extended_reference=required,
    )


def test_pinned_top1_family_projection_requires_exact_species_and_membership():
    """Project only the single GtoPdb 2636/851 relation represented by this fixture."""
    root = Path(__file__).resolve().parents[3] / "configs/reference/iuphar/2026.3.1"
    # Protein scope comes from the pinned selection declaration below; this
    # fixture does not pin or independently revalidate the live ChEMBL records.
    cases = (
        ("9606", "P11387", "Human", "NP_003277", "CHEMBL1781"),
        ("10116", "Q9WUL0", "Rat", "NP_072137", "CHEMBL1075164"),
        ("10090", "Q04750", "Mouse", "NP_033434", "CHEMBL2814"),
    )
    with (root / "sources/acquisition/raw/targets_and_families.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        next(stream)  # Version header precedes the CSV column names.
        raw = next(
            row
            for number, row in enumerate(csv.DictReader(stream), 1)
            if number == 1430
        )
    assert (raw["Target id"], raw["Family id"], raw["Family name"]) == (
        "2636",
        "851",
        "DNA topoisomerases",
    )
    for _, accession, species, refseq, _ in cases:
        assert (raw[f"{species} SwissProt"], raw[f"{species} protein RefSeq"]) == (
            accession,
            refseq,
        )

    targets = json.loads((root / "targets.json").read_text(encoding="utf-8"))
    variants = [item for item in targets if item["targetId"] == "2636"]
    assert len(variants) == len(cases)
    assert {item["taxonId"]: item["uniprotIds"] for item in variants} == {
        taxon: [accession] for taxon, accession, _, _, _ in cases
    }
    assert all(
        item["annotationCapability"] == "family_only"
        and item["familyIds"] == ["851"]
        and item["familyRows"]
        == [
            {
                "familyId": "851",
                "familyName": "DNA topoisomerases",
                "familyType": "enzyme",
                "sourceRecord": 1430,
            }
        ]
        for item in variants
    )

    coverage = json.loads(
        (root / "sources/coverage/coverage.json").read_text(encoding="utf-8")
    )["scope"]
    assert coverage["selection_basis"] == "reviewed_single_protein_targets"
    assert "2636" in coverage["included_target_ids"]
    evidence = json.loads(
        (root / "sources/coverage/independent-evidence.json").read_text(
            encoding="utf-8"
        )
    )["direct_reference_result"]["cases"]
    assert {
        (item["taxon"], item["primary_uniprot"], item["target_chembl_id"])
        for item in evidence
        if item["expected_iuphar_target_id"] == "2636"
    } == {(taxon, accession, chembl_id) for taxon, accession, _, _, chembl_id in cases}

    ref = reference(
        memberships=tuple(
            Membership("2636", "851", taxon, "protein", None, P)
            for taxon, _, _, _, _ in cases
        ),
        names=(FamilyName("851", "DNA topoisomerases", P),),
        types=(),  # The raw family type does not establish a V33 type pair.
    )
    snap = IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture",
        complete=False,
        catalog=tuple(
            CatalogTarget("2636", (accession,), None, None, taxon, (), ())
            for taxon, accession, _, _, _ in cases
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    classified = classify_batch(
        (
            *tuple(
                RawTargetRow(
                    chembl_id, {"uniprot": accession, "organism": taxon}, "protein"
                )
                for taxon, accession, _, _, chembl_id in cases
            ),
            RawTargetRow(
                "wrong-species", {"uniprot": "P11387", "organism": "9913"}, "protein"
            ),
        ),
        snapshot=snap,
        provenance=RunProvenance("fixture", "v1", "v1", "v1", "t", "t"),
        run_id="test",
        extended_reference=ref,
        require_extended_reference=True,
    )
    rendered = json.loads(
        render_batch(classified, output_version="3.3.0", extended_reference=ref)[
            "classification.json"
        ]
    )
    results = {row.result.input_row_id: row.result for row in classified.rows}
    published = {row["input_row_id"]: row for row in rendered}
    assert len(results) == len(published) == len(cases) + 1
    assert results["wrong-species"].iuphar_family_id is None
    assert results["wrong-species"].iuphar_family_name is None
    assert results["wrong-species"].family_scope is None
    assert published["wrong-species"]["iuphar_family_id"] is None
    assert published["wrong-species"]["family_scope"] is None
    for taxon, _, _, _, chembl_id in cases:
        result = results[chembl_id]
        assert (result.match_status, result.matched_target_id) == ("matched", "2636")
        assert (result.iuphar_family_id, result.iuphar_family_name) == (
            "851",
            "DNA topoisomerases",
        )
        assert result.family_scope == f"{taxon}:protein"
        assert (
            result.iuphar_type_name,
            result.iuphar_type_index,
            result.type_scope,
        ) == (
            None,
            None,
            None,
        )
        assert published[chembl_id]["iuphar_family_id"] == "851"
        assert published[chembl_id]["family_scope"] == f"{taxon}:protein"
        assert published[chembl_id]["iuphar_type_name"] is None
        assert published[chembl_id]["iuphar_type_index"] is None
        validate_exact_scope_projection(result, ref, taxon=taxon, entity="protein")
        # 2637 is a real target, but its membership is outside this fixture.
        for forged in (
            replace(result, iuphar_family_id="0851"),
            replace(result, matched_target_id="2637"),
        ):
            with pytest.raises(ValueError, match="not accepted"):
                validate_exact_scope_projection(
                    forged, ref, taxon=taxon, entity="protein"
                )
        for wrong_scope in (("9913", "protein"), (taxon, "complex")):
            with pytest.raises(ValueError, match="not accepted"):
                validate_exact_scope_projection(
                    result, ref, taxon=wrong_scope[0], entity=wrong_scope[1]
                )


def test_explicit_reference_projection_and_legacy_bytes():
    legacy = batch()
    extended = batch(reference(), required=True)
    result = extended.rows[0].result
    assert result.matched_target_id == "1"
    assert (result.iuphar_family_id, result.iuphar_family_name) == ("0320", "Family")
    assert (result.iuphar_type_name, result.iuphar_type_index) == ("Receptor", "1-02")
    validate_exact_scope_projection(
        result, reference(), taxon="Human", entity="protein"
    )
    with pytest.raises(ValueError, match="not accepted"):
        validate_exact_scope_projection(
            replace(result, iuphar_family_name="invented"),
            reference(),
            taxon="Human",
            entity="protein",
        )
    assert render_batch(legacy) == render_batch(extended)
    with pytest.raises(ValueError, match="not validated"):
        render_batch(extended, output_version="3.3.0")
    rendered = render_batch(
        extended, output_version="3.3.0", extended_reference=reference()
    )
    row = json.loads(rendered["classification.json"])[0]
    assert row["iuphar_family_id"] == "0320"
    assert row["iuphar_type_index"] == "1-02"
    assert row["family_scope"] == "Human:protein"


def test_bioetl_row_projection_requires_matching_reference():
    ref = reference()
    classified = batch(ref, required=True)
    with pytest.raises(ValueError, match="validation unavailable"):
        row_result(classified, "profile", include_detail=False, include_extended=True)
    with pytest.raises(ValueError, match="requires the V33"):
        row_result(classified, "profile", include_detail=False, extended_reference=ref)
    with pytest.raises(ValueError, match="not accepted"):
        row_result(
            classified,
            "profile",
            include_detail=False,
            include_extended=True,
            extended_reference=reference(names=(FamilyName("0320", "other", P),)),
        )
    projected = row_result(
        classified,
        "profile",
        include_detail=False,
        include_extended=True,
        extended_reference=ref,
    )
    assert projected.projection["iuphar_family_id"] == "0320"
    assert projected.projection["iuphar_type_index"] == "1-02"
    artifacts = {artifact.name: artifact.payload for artifact in projected.artifacts}
    assert (
        json.loads(artifacts["classification.json"])[0]["family_scope"]
        == "Human:protein"
    )
    forged = replace(
        classified,
        rows=(
            replace(
                classified.rows[0],
                result=replace(
                    classified.rows[0].result, iuphar_family_name="invented"
                ),
            ),
        ),
    )
    with pytest.raises(ValueError, match="not accepted"):
        row_result(
            forged,
            "profile",
            include_detail=False,
            include_extended=True,
            extended_reference=ref,
        )
    with pytest.raises(ValueError, match="not accepted"):
        row_result(
            batch(),
            "profile",
            include_detail=False,
            include_extended=True,
            extended_reference=ref,
        )


def test_missing_reference_and_dictionary_fail_closed():
    with pytest.raises(ValueError, match="reference is required"):
        batch(required=True)
    with pytest.raises(ValueError, match="reference is required"):
        classify_batch(
            (),
            snapshot=snapshot(),
            provenance=RunProvenance("fixture", "v1", "v1", "3.3.0", "t", "t"),
            run_id="test",
        )
    with pytest.raises(ValueError, match="dictionary is incomplete"):
        batch(reference(names=()), required=True)
    with pytest.raises(ValueError, match="snapshot"):
        batch(replace(reference(), snapshot_id="wrong"), required=True)


def test_scope_conflicts_and_resource_limit():
    facts = (
        Membership("1", "0320", "Human", "protein", None, P),
        Membership("1", "0853", "Human", "protein", None, P),
    )
    ref = reference(
        memberships=facts,
        names=(FamilyName("0320", "A", P), FamilyName("0853", "B", P)),
    )
    projection = resolve_reference_projection(
        ref, target_id="1", taxon="Human", entity="protein"
    )
    assert projection.family_id is None and projection.family_name is None
    assert projection.type_index == "1-02"
    assert (
        resolve_reference_projection(
            ref, target_id="1", taxon="Mouse", entity="protein"
        ).family_id
        is None
    )
    with pytest.raises(ValueError, match="resource limit"):
        resolve_reference_projection(
            replace(ref, catalog=replace(ref.catalog, limits=Limits(1, 20))),
            target_id="1",
            taxon="Human",
            entity="protein",
        )


def test_extended_ids_block_uniprot_projection_until_scoped():
    """Fail-closed: UniProt match must not project while extended IDs are present."""
    snap = snapshot()
    provenance = RunProvenance("fixture", "v1", "v1", "v1", "t", "t")
    row = validate_input(
        RawTargetRow("row", {"uniprot": "P12345", "organism": "Human"}, "protein"),
        provenance=provenance,
        catalog=frozenset({"1"}),
    )
    assert row.input_validation_status == "valid"
    # Control: without extended IDs the UniProt channel still matches and projects.
    matched = classify_target(
        row,
        snapshot=snap,
        run_id="test",
        extended_reference=reference(),
        require_extended_reference=True,
    )
    assert matched.result.match_status == "matched"
    assert matched.result.iuphar_family_id == "0320"

    blocked = classify_target(
        replace(row, ensembl_gene_ids=("ENSG00000000001",)),
        snapshot=snap,
        run_id="test",
        extended_reference=reference(),
        require_extended_reference=True,
    )
    assert blocked.result.match_status == "source_unavailable"
    assert blocked.result.matched_target_id is None
    assert blocked.result.iuphar_family_id is None
    assert blocked.result.iuphar_family_name is None
    assert blocked.result.iuphar_type_name is None
    assert blocked.result.iuphar_type_index is None
    assert blocked.result.accepted_annotation_ids == ()
