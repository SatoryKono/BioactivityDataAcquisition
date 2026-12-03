"""Synthetic source-binding checks, not biological qualification evidence."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from iuphar_target_class.integration_acceptance import (
    IntegrationAcceptanceRequest,
    _verify_bundle_facts,
    run_integration_acceptance,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.reference_catalog import Coverage, LedgerEntry
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from tests.helpers.iuphar_snapshot import write_fixture_json
from tests.unit.infrastructure.adapters.iuphar.test_exact_scope_bundle import _fixture
from tests.unit.iuphar_target_class.test_integration_acceptance import (
    acceptance_inputs as acceptance_inputs,
)
from tests.unit.iuphar_target_class.test_reference_coverage_v2 import (
    reference_inputs as reference_inputs,
)


@pytest.fixture
def loaded_bundle(tmp_path: Path):
    root, bundle, profile, _ = _fixture(tmp_path / "provider")
    review = json.loads((root / "extended-review.json").read_bytes())
    family_source = dict(review["memberships"][0]["provenance"])
    target_source = {
        **family_source,
        "source": "_IUPHAR_target.csv",
        "source_hash": bundle["sources"]["_IUPHAR_target.csv"]["sha256"],
    }
    review["identity_edges"] = [
        {
            "target_id": "1",
            "scope": {
                "namespace": "gene",
                "field": "gene_name",
                "taxon": "9606",
                "entity": "target",
                "component": None,
            },
            "value": "GENE1",
            "provenance": target_source,
        }
    ]
    review["family_graph"] = [
        {
            "child_family_id": "1",
            "parent_family_id": "2",
            "provenance": family_source,
        }
    ]
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    profile["reference_bundle"]["sha256"] = write_fixture_json(
        root / "reference.json", bundle
    )
    profile["acceptance"] = None
    profile_path = root / "candidate.json"
    profile_hash = write_fixture_json(profile_path, profile)
    loaded = load_profile(profile_path, profile_hash, require_acceptance=False)
    reference = loaded.extended_reference
    assert reference is not None
    provenance = RunProvenance(
        loaded.snapshot.snapshot.snapshot_id,
        loaded.normalization_version,
        loaded.rules_version,
        loaded.classification_schema_version,
        loaded.snapshot.retrieved_at,
        "2026-11-16T00:00:00Z",
        matching_policy_version=loaded.matching_policy_version,
    )
    labels = tmp_path / "labels.json"
    labels_raw = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_reference_cases",
            "schema_version": 3,
            "reviewer_reference": "synthetic-only",
            "approval_reference": "synthetic-only",
            "environment": "synthetic-test",
            "snapshot_manifest_sha256": loaded.snapshot.snapshot_manifest_sha256,
            "cases": [
                {
                    "input_row_id": "synthetic",
                    "reference_status": "real_reference",
                    "expected": {
                        "iuphar_family_id": "1",
                        "iuphar_family_name": "synthetic family",
                        "match_methods": [],
                    },
                }
            ],
        }
    )
    labels.write_bytes(labels_raw)
    request = IntegrationAcceptanceRequest(
        stage0_manifest=tmp_path / "unused-stage0.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_bytes(labels_raw),
        snapshot_manifest_sha256=loaded.snapshot.snapshot_manifest_sha256,
        provenance=provenance,
        run_id="synthetic-only",
        shadow_profile_bytes=profile_path.read_bytes(),
        reference_bundle_bytes=(root / "reference.json").read_bytes(),
        bundle_review_bytes=(root / "extended-review.json").read_bytes(),
        bundle_reference=reference,
    )
    return root, bundle, review, profile, loaded, request


def test_loaded_relations_reach_the_public_acceptance_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loaded_bundle
) -> None:
    _, _, _, _, loaded, request = loaded_bundle
    reference = loaded.extended_reference
    assert reference is not None
    assert loaded.snapshot.snapshot.reference_catalog is reference.catalog
    assert (
        len(reference.catalog.identity_edges)
        == len(reference.catalog.family_graph)
        == 1
    )
    _verify_bundle_facts(request)

    edge = reference.catalog.identity_edges[0]
    for value in (edge.value, "not-in-the-reference"):
        search = reference.catalog.search(edge.scope, value)
        assert search.status == "unknown"
        assert search.coverage_complete is False

    def stop_at_stage0(*_args):
        raise ValueError("reached Stage-0 admission")

    monkeypatch.setattr(
        "iuphar_target_class.integration_acceptance._admit_acceptance_cohort",
        stop_at_stage0,
    )
    receipt = run_integration_acceptance(
        request, snapshot=loaded.snapshot.snapshot, output_dir=tmp_path / "output"
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["reason"] == "reached Stage-0 admission"
    assert receipt["reference_cases_accepted"] is False
    assert receipt["biological_accuracy_accepted"] is False
    assert not receipt.get("capabilities")


def test_source_pinned_gene_name_without_coverage_stays_unavailable(
    loaded_bundle,
) -> None:
    _, _, _, _, loaded, _ = loaded_bundle
    result = IupharTargetClassificationAdapter(
        loaded, table_contract="3.3.0"
    ).classify_record(
        {
            "target_id": "CHEMBL1",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "organism": "Homo sapiens",
            "gene_name": "GENE1",
        },
        input_row_id="synthetic",
        run_id="synthetic-only",
        run_started_at="2026-11-16T00:00:00Z",
    )
    classification = next(
        artifact.payload
        for artifact in result.artifacts
        if artifact.name == "classification.json"
    )
    assert json.loads(classification)[0]["match_status"] == "source_unavailable"


@pytest.mark.parametrize("kind", ["identity_edges", "family_graph"])
def test_either_source_verified_relation_can_be_loaded_alone(
    loaded_bundle, kind: str
) -> None:
    root, bundle, review, profile, _, request = loaded_bundle
    other = "family_graph" if kind == "identity_edges" else "identity_edges"
    review[other] = []
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    profile["reference_bundle"]["sha256"] = write_fixture_json(
        root / "reference.json", bundle
    )
    profile_path = root / "candidate.json"
    loaded = load_profile(
        profile_path,
        write_fixture_json(profile_path, profile),
        require_acceptance=False,
    )
    assert loaded.extended_reference is not None
    assert len(getattr(loaded.extended_reference.catalog, kind)) == 1
    assert not getattr(loaded.extended_reference.catalog, other)
    _verify_bundle_facts(
        replace(
            request,
            reference_bundle_bytes=(root / "reference.json").read_bytes(),
            bundle_review_bytes=(root / "extended-review.json").read_bytes(),
            bundle_reference=loaded.extended_reference,
        )
    )


def test_duplicate_facts_follow_the_loader_catalog_set_semantics(loaded_bundle) -> None:
    root, bundle, review, profile, _, request = loaded_bundle
    for kind in ("identity_edges", "family_graph"):
        review[kind].append(dict(review[kind][0]))
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    profile["reference_bundle"]["sha256"] = write_fixture_json(
        root / "reference.json", bundle
    )
    profile_path = root / "candidate.json"
    loaded = load_profile(
        profile_path,
        write_fixture_json(profile_path, profile),
        require_acceptance=False,
    )
    reference = loaded.extended_reference
    assert reference is not None
    assert (
        len(reference.catalog.identity_edges)
        == len(reference.catalog.family_graph)
        == 1
    )
    _verify_bundle_facts(
        replace(
            request,
            reference_bundle_bytes=(root / "reference.json").read_bytes(),
            bundle_review_bytes=(root / "extended-review.json").read_bytes(),
            bundle_reference=reference,
        )
    )


def test_source_verified_relations_do_not_qualify_unexecuted_capabilities(
    tmp_path: Path, loaded_bundle, acceptance_inputs, reference_inputs
) -> None:
    root, _, _, _, loaded, request = loaded_bundle
    old_request, _ = acceptance_inputs
    cohort, _, spec = reference_inputs
    reference = loaded.extended_reference
    assert reference is not None
    source = tmp_path / "family-source.csv"
    source.write_bytes((root / "_IUPHAR_family.csv").read_bytes())
    spec.update(
        schema_version=3,
        snapshot_manifest_sha256=request.snapshot_manifest_sha256,
        classification_schema_version=request.provenance.schema_version,
        matching_policy_version=request.provenance.matching_policy_version,
    )
    matrix = spec["reference_matrix"]
    matrix["direct_family"], matrix["direct_type"] = (
        matrix["direct_type"],
        matrix["direct_family"],
    )
    case = spec["cases"][0]
    case["categories"] = ["direct_family"]
    case["source_references"] = [{"path": source.name, "sha256": sha256_file(source)}]
    case["expected"].update(
        iuphar_annotation_status="partial",
        iuphar_family_id="1",
        iuphar_family_name="synthetic family",
        family_scope="9606:protein",
        accepted_annotation_ids=["synthetic-test-only"],
        match_methods=["uniprot_xref"],
    )
    labels = tmp_path / "relation-labels.json"
    labels.write_bytes(canonical_json_bytes(spec))
    request = replace(
        request,
        stage0_manifest=tmp_path / "stage0/manifest.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        pipeline_proof=old_request.pipeline_proof,
        pipeline_report=old_request.pipeline_report,
        species_taxon_ids=frozenset({"9606"}),
    )
    assert len(cohort.rows) == 1
    receipt = run_integration_acceptance(
        request, snapshot=loaded.snapshot.snapshot, output_dir=tmp_path / "full-output"
    )
    assert receipt["status"] == "BLOCKED_INPUT", receipt
    assert "extended capabilities lack reviewed execution" in receipt["reason"]
    assert receipt["checks"]["stage0_admission"] == "PASS"
    assert receipt["checks"]["reference_cases"] == "PASS"
    assert receipt["checks"]["evidence_integrity"] == "PASS"
    assert receipt["checks"]["semantic_determinism"] == "PASS"
    assert receipt["checks"]["method_specific_scope"] == "FAIL"
    assert receipt["reference_cases_accepted"] is False
    assert receipt["biological_accuracy_accepted"] is False
    assert not receipt.get("capabilities")


@pytest.mark.parametrize("kind", ["identity_edges", "family_graph"])
@pytest.mark.parametrize("mutation", ["field", "provenance", "scope"])
def test_repinned_record_cannot_differ_from_loaded_reference(
    loaded_bundle, kind: str, mutation: str
) -> None:
    _, bundle, review, _, _, request = loaded_bundle
    record = review[kind][0]
    if mutation == "field":
        record["value" if kind == "identity_edges" else "parent_family_id"] = "forged"
    elif mutation == "provenance":
        record["provenance"]["source_row"] = "99"
    elif kind == "identity_edges":
        record["scope"]["taxon"] = "10090"
    else:
        record["provenance"]["decision_ref"] = "forged"
    review_raw = canonical_json_bytes(review)
    bundle["reviewed_inputs"]["sha256"] = sha256_bytes(review_raw)
    with pytest.raises(ValueError, match="bundle differs from its pinned facts"):
        _verify_bundle_facts(
            replace(
                request,
                bundle_review_bytes=review_raw,
                reference_bundle_bytes=canonical_json_bytes(bundle),
            )
        )


@pytest.mark.parametrize("kind", ["identity_edges", "family_graph"])
@pytest.mark.parametrize("field", ["source", "source_hash"])
def test_repinned_relation_provenance_must_match_its_source(
    loaded_bundle, kind: str, field: str
) -> None:
    _, bundle, review, _, _, request = loaded_bundle
    provenance = review[kind][0]["provenance"]
    provenance[field] = (
        ("_IUPHAR_family.csv" if kind == "identity_edges" else "_IUPHAR_target.csv")
        if field == "source"
        else "0" * 64
    )
    review_raw = canonical_json_bytes(review)
    bundle["reviewed_inputs"]["sha256"] = sha256_bytes(review_raw)
    with pytest.raises(ValueError, match="unpinned source"):
        _verify_bundle_facts(
            replace(
                request,
                bundle_review_bytes=review_raw,
                reference_bundle_bytes=canonical_json_bytes(bundle),
            )
        )


@pytest.mark.parametrize("mutated_document", ["bundle", "review"])
def test_bundle_and_review_must_pin_the_same_source_bytes(
    loaded_bundle, mutated_document: str
) -> None:
    _, bundle, review, _, _, request = loaded_bundle
    if mutated_document == "bundle":
        bundle["sources"]["_IUPHAR_target.csv"]["sha256"] = "0" * 64
    else:
        review["source_sha256"]["_IUPHAR_target.csv"] = "0" * 64
    review_raw = canonical_json_bytes(review)
    bundle["reviewed_inputs"]["sha256"] = sha256_bytes(review_raw)
    with pytest.raises(ValueError, match="source pins differ"):
        _verify_bundle_facts(
            replace(
                request,
                bundle_review_bytes=review_raw,
                reference_bundle_bytes=canonical_json_bytes(bundle),
            )
        )


def test_review_bytes_must_match_the_bundle_pin(loaded_bundle) -> None:
    _, _, _, _, _, request = loaded_bundle
    with pytest.raises(ValueError, match="review or snapshot digest mismatch"):
        _verify_bundle_facts(replace(request, bundle_review_bytes=b"{}"))


def test_bundle_bytes_must_match_the_shadow_profile_pin(
    tmp_path: Path, loaded_bundle
) -> None:
    _, _, _, _, loaded, request = loaded_bundle
    receipt = run_integration_acceptance(
        replace(request, reference_bundle_bytes=b"{}"),
        snapshot=loaded.snapshot.snapshot,
        output_dir=tmp_path / "changed-bundle",
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["reason"] == "shadow profile overlay digest mismatch"


def test_executing_snapshot_must_match_loaded_catalog(
    tmp_path: Path, loaded_bundle
) -> None:
    _, _, _, _, loaded, request = loaded_bundle
    reference = request.bundle_reference
    assert reference is not None
    changed_catalog = replace(reference.catalog, identity_edges=())
    snapshot = replace(loaded.snapshot.snapshot, reference_catalog=changed_catalog)
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "changed-snapshot"
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["reason"] == "reference bundle differs from the executing profile"


@pytest.mark.parametrize("kind", ["identity_edges", "memberships", "type_assertions"])
@pytest.mark.parametrize("taxon", ["10090", None])
def test_acceptance_rejects_bundle_taxon_not_in_pinned_snapshot(
    tmp_path: Path, loaded_bundle, kind: str, taxon: str | None
) -> None:
    """Re-pinning CSV-backed facts cannot establish an absent target/taxon pair."""
    root, bundle, review, profile, _, request = loaded_bundle
    target_source = review["identity_edges"][0]["provenance"]
    review["type_assertions"] = [
        {
            "target_id": "1",
            "type_name": "enzyme",
            "type_index": "2",
            "taxon": "9606",
            "entity": "protein",
            "component": None,
            "provenance": target_source,
        }
    ]
    record = review[kind][0]
    if kind == "identity_edges":
        record["scope"]["taxon"] = taxon
    else:
        record["taxon"] = taxon
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    bundle_hash = write_fixture_json(root / "reference.json", bundle)
    profile["reference_bundle"]["sha256"] = bundle_hash
    shadow = root / "candidate.json"
    loaded = load_profile(
        shadow, write_fixture_json(shadow, profile), require_acceptance=False
    )
    assert loaded.extended_reference is not None
    request = replace(
        request,
        shadow_profile_bytes=shadow.read_bytes(),
        reference_bundle_bytes=(root / "reference.json").read_bytes(),
        bundle_review_bytes=(root / "extended-review.json").read_bytes(),
        bundle_reference=loaded.extended_reference,
    )
    receipt = run_integration_acceptance(
        request, snapshot=loaded.snapshot.snapshot, output_dir=tmp_path / "bad-scope"
    )
    assert receipt["status"] == "BLOCKED_INPUT"
    assert (
        receipt["reason"] == "reference target/taxon is absent from the pinned snapshot"
    )

    stored_receipt = json.loads((root / "v33-receipt.json").read_bytes())
    stored_receipt["reference_bundle_sha256"] = bundle_hash
    for item in stored_receipt["artifact_references"]:
        if item["kind"] == "reference_bundle":
            item["sha256"] = bundle_hash
    profile["acceptance"] = {
        "path": "v33-receipt.json",
        "sha256": write_fixture_json(root / "v33-receipt.json", stored_receipt),
    }
    final = root / "final-profile.json"
    with pytest.raises(ValueError, match="target/taxon is absent"):
        load_profile(final, write_fixture_json(final, profile), require_acceptance=True)


@pytest.mark.parametrize("kind", ["identity_edges", "family_graph"])
def test_unpinned_in_memory_relation_is_rejected(loaded_bundle, kind: str) -> None:
    _, _, _, _, _, request = loaded_bundle
    reference = request.bundle_reference
    assert reference is not None
    records = getattr(reference.catalog, kind)
    forged_catalog = replace(reference.catalog, **{kind: ()})
    assert records
    with pytest.raises(ValueError):
        _verify_bundle_facts(
            replace(
                request, bundle_reference=replace(reference, catalog=forged_catalog)
            )
        )


@pytest.mark.parametrize("kind", ["identity_edges", "family_graph"])
def test_public_loader_rejects_repinned_record_without_csv_support(
    loaded_bundle, kind: str
) -> None:
    root, bundle, review, profile, _, _ = loaded_bundle
    review[kind][0]["value" if kind == "identity_edges" else "parent_family_id"] = (
        "forged"
    )
    bundle["reviewed_inputs"]["sha256"] = write_fixture_json(
        root / "extended-review.json", review
    )
    profile["reference_bundle"]["sha256"] = write_fixture_json(
        root / "reference.json", bundle
    )
    profile_path = root / "candidate.json"
    profile_hash = write_fixture_json(profile_path, profile)
    with pytest.raises(ValueError, match="source row"):
        load_profile(profile_path, profile_hash, require_acceptance=False)


@pytest.mark.parametrize("source", ["_IUPHAR_target.csv", "_IUPHAR_family.csv"])
def test_public_loader_rejects_tampered_csv_bytes(loaded_bundle, source: str) -> None:
    root, _, _, profile, _, _ = loaded_bundle
    path = root / source
    path.write_bytes(path.read_bytes() + b"tampered")
    profile_path = root / "candidate.json"
    with pytest.raises(ValueError, match="digest mismatch"):
        load_profile(
            profile_path,
            write_fixture_json(profile_path, profile),
            require_acceptance=False,
        )


@pytest.mark.parametrize("kind", ["coverage", "ledger"])
def test_unsupported_coverage_and_ledger_remain_rejected(
    loaded_bundle, kind: str
) -> None:
    _, bundle, review, _, _, request = loaded_bundle
    review[kind] = [{}]
    review_raw = canonical_json_bytes(review)
    bundle["reviewed_inputs"]["sha256"] = sha256_bytes(review_raw)
    with pytest.raises(ValueError, match="outside reviewed scope"):
        _verify_bundle_facts(
            replace(
                request,
                bundle_review_bytes=review_raw,
                reference_bundle_bytes=canonical_json_bytes(bundle),
            )
        )


@pytest.mark.parametrize("kind", ["coverage", "ledger"])
def test_unpinned_in_memory_coverage_and_ledger_remain_rejected(
    loaded_bundle, kind: str
) -> None:
    _, _, _, _, _, request = loaded_bundle
    reference = request.bundle_reference
    assert reference is not None
    edge = reference.catalog.identity_edges[0]
    fact = (
        Coverage(edge.scope, True, edge.provenance)
        if kind == "coverage"
        else LedgerEntry(
            edge.scope, edge.value, edge.target_id, "accepted", edge.provenance, "test"
        )
    )
    catalog = replace(reference.catalog, **{kind: (fact,)})
    with pytest.raises(ValueError, match="outside reviewed scope"):
        _verify_bundle_facts(
            replace(request, bundle_reference=replace(reference, catalog=catalog))
        )
