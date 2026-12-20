"""Family decisions require independent, exactly scoped evidence."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.family_candidates import (
    FamilyAssertion,
    parse_family_assertions,
    render_family_candidate_companion,
)
from iuphar_target_class.hierarchy import FamilyNode
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation, RawTargetRow, RunProvenance
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.pipeline_io import (
    publish_family_candidate_companion,
    render_batch,
)

pytestmark = pytest.mark.unit


def _component_row() -> dict[str, object]:
    return {
        "target_id": "CHEMBL999",
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "primary_component_id": 12,
        "component_accessions": ["Q00001"],
        "pref_name": "Exchanger",
        "target_components": [
            {
                "accession": "Q00001",
                "component_type": "PROTEIN",
                "relationship": "SINGLE PROTEIN",
                "component_id": 12,
            }
        ],
    }


def _snapshot() -> IndexedSnapshot:
    return IndexedSnapshot.build(
        snapshot_id="fixture",
        mapping_version="fixture-release",
        complete=True,
        catalog=(CatalogTarget("1", ("P19634",), None, None, "9606", (), ()),),
        annotations={},
        family_nodes=(FamilyNode("root", (), ""), FamilyNode("leaf", ("root",), "")),
        family_to_class={},
        type_to_class={},
    )


def _assertion() -> FamilyAssertion:
    return FamilyAssertion(
        target_id="CHEMBL999",
        taxon="9606",
        accession="Q00001",
        component_id="12",
        family_id="leaf",
        graph_release="fixture-release",
        rule_version="candidate-fixture-v1",
        source="Test reference",
        source_release="test-v1",
        evidence="fixture exact component assertion",
        level="family",
    )


def test_reviewed_component_can_add_family_without_changing_existing_class(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    row = RawTargetRow(
        "row", project_target_fields(_component_row(), "9606"), "protein"
    )
    batch = classify_batch(
        (row,),
        snapshot=snapshot,
        provenance=RunProvenance("fixture", "base", "rules", "schema", "t", "t"),
        run_id="fixture",
    )
    resolved = replace(batch.rows[0].result, effective_class="Transporter")
    batch = replace(batch, rows=(replace(batch.rows[0], result=resolved),))
    baseline = dict(render_batch(batch))
    family = _assertion()
    ancestor = replace(family, family_id="root", level="ancestor")
    wrong_taxon = replace(family, taxon="10090")
    wrong_release = replace(family, graph_release="another-release")
    for assertions, status, level in (
        ((), "unassigned", None),
        ((family,), "candidate", "family"),
        ((ancestor,), "candidate", "ancestor"),
        ((wrong_taxon, wrong_release), "unassigned", None),
        ((ancestor, family), "conflicting", None),
    ):
        report = json.loads(
            render_family_candidate_companion(batch, snapshot, assertions)
        )
        assert report["rows"][0]["status"] == status
        assert report["rows"][0].get("level") == level
    assert render_family_candidate_companion(batch, snapshot, (family, ancestor)) == (
        render_family_candidate_companion(batch, snapshot, (ancestor, family, family))
    )
    complex_batch = replace(
        batch,
        rows=(
            replace(
                batch.rows[0],
                validated=replace(batch.rows[0].validated, target_kind="complex"),
            ),
        ),
    )
    complex_result = json.loads(
        render_family_candidate_companion(complex_batch, snapshot, (family,))
    )["rows"][0]
    assert complex_result["reason"] == "candidate_requires_protein_entity"
    assert dict(render_batch(batch)) == baseline
    destination = tmp_path / "family-companion.json"
    digest = publish_family_candidate_companion(
        batch,
        snapshot=snapshot,
        assertions=(family,),
        destination=destination,
        root=tmp_path,
    )
    assert sha256(destination.read_bytes()).hexdigest() == digest
    with pytest.raises(ValueError, match="family graph release"):
        publish_family_candidate_companion(
            batch,
            snapshot=replace(snapshot, mapping_version="different-release"),
            assertions=(),
            destination=tmp_path / "mismatched.json",
            root=tmp_path,
        )
    assert not (tmp_path / "mismatched.json").exists()
    with pytest.raises(FileExistsError):
        publish_family_candidate_companion(
            batch,
            snapshot=snapshot,
            assertions=(ancestor,),
            destination=destination,
            root=tmp_path,
        )


def test_assertion_document_checks_bytes_version_and_exact_fields() -> None:
    row = _assertion()
    document = {"version": "1.0.0", "assertions": [asdict(row), asdict(row)]}
    content = json.dumps(document).encode()
    assert parse_family_assertions(
        content, expected_sha256=sha256(content).hexdigest()
    ) == (row,)
    with pytest.raises(ValueError, match="digest"):
        parse_family_assertions(content, expected_sha256="0" * 64)
    for invalid in (
        {**document, "version": "2.0.0"},
        {**document, "assertions": [{"family_id": "leaf"}]},
    ):
        raw = json.dumps(invalid).encode()
        with pytest.raises(ValueError):
            parse_family_assertions(raw, expected_sha256=sha256(raw).hexdigest())


def test_official_family_survives_candidate_and_conflicting_identity_abstains() -> None:
    payload = '{"id":"1","type":"transporter","familyIds":["leaf"]}'
    snap = IndexedSnapshot.build(
        snapshot_id="pinned",
        mapping_version="r1",
        complete=True,
        catalog=(CatalogTarget("1", ("Q00001",), None, None, "9606", (), ()),),
        annotations={
            "1": ProviderAnnotation(
                "1",
                "transporter",
                ("leaf",),
                sha256(payload.encode()).hexdigest(),
                "9606",
                payload,
            )
        },
        family_nodes=(FamilyNode("root", (), ""), FamilyNode("leaf", ("root",), "")),
        family_to_class={"leaf": "Transporter"},
        type_to_class={"transporter": "Transporter"},
    )
    raw = RawTargetRow("r", project_target_fields(_component_row(), "9606"), "protein")
    batch = classify_batch(
        (raw,),
        snapshot=snap,
        provenance=RunProvenance("pinned", "base", "rules", "schema", "t", "t"),
        run_id="f",
    )
    candidate = replace(_assertion(), graph_release="r1", family_id="root")

    def result(item):
        return json.loads(render_family_candidate_companion(item, snap, (candidate,)))[
            "rows"
        ][0]

    complex_provider = replace(snap, complex_ids=frozenset({"1"}))
    incompatible = json.loads(
        render_family_candidate_companion(batch, complex_provider, (candidate,))
    )["rows"][0]
    assert (
        incompatible["status"] == "unassigned"
        and incompatible["reason"] == "complex_annotation_for_protein"
    )
    inconsistent = replace(batch.rows[0].result, iuphar_mapping_version="stale-mapping")
    with pytest.raises(ValueError, match="graph release"):
        result(replace(batch, rows=(replace(batch.rows[0], result=inconsistent),)))
    official = result(batch)
    assert official["status"] == "official"
    assert official["provider_target_id"] == "1"
    assert official["paths"][0]["root_to_leaf"] == ["root", "leaf"]
    row = batch.rows[0]
    ambiguous = replace(
        row,
        result=replace(
            row.result, match_status="ambiguous", candidate_target_ids=("2", "1")
        ),
    )
    conflict = result(replace(batch, rows=(ambiguous,)))
    assert conflict["status"] == "conflicting"
    assert conflict["target_candidates"] == ["1", "2"]
    with pytest.raises(ValueError, match="snapshot differ"):
        render_family_candidate_companion(batch, _snapshot(), ())


def test_family_agreement_does_not_authorize_orthology_transfer() -> None:
    from bioetl.infrastructure.audit.orthology_donor_audit import build_report

    report = build_report()
    assert all(row["transfer"] == "NO" for row in report["ledgers"]["pairs"])
    assert report["balances"]["coverage_delta"] == 0
    assert report["balances"]["new_concrete_subclass_recipients"] == 0
