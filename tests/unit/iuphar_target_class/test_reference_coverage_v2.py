"""Synthetic software contracts for bounded reference declarations, not approval."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from iuphar_target_class.models import ProviderAnnotation, RunProvenance
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot, classify_batch
from iuphar_target_class.pipeline_acceptance import load_admitted_cohort
from iuphar_target_class.policy import LOCAL_CATALOG_VERSION
from iuphar_target_class.reference_coverage import (
    REQUIRED_REFERENCE_CATEGORIES,
    REQUIRED_REFERENCE_FIELDS,
    validate_executed_reference_coverage,
    validate_reference_coverage_receipt,
    validate_reference_specification,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from tests.unit.iuphar_target_class.test_stage0_v2 import _bundle
from tests.unit.iuphar_target_class.test_integration_acceptance import (
    acceptance_inputs as acceptance_inputs,
    _stored_proof,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def reference_inputs(tmp_path: Path):
    manifest, plan, _ = _bundle(tmp_path)
    cohort = load_admitted_cohort(manifest, plan)
    proof = tmp_path / "engineering-proof.txt"
    proof.write_bytes(
        b"Synthetic software expectation only; no real scientific review supplied"
    )
    reference = {"path": proof.name, "sha256": sha256_file(proof)}
    row_id = "chembl.target:CHEMBL1"
    matrix = {
        name: {
            "status": "out_of_scope",
            "case_row_ids": [],
            "rationale": "Excluded by this explicitly synthetic software fixture scope",
            "source_references": [reference],
        }
        for name in REQUIRED_REFERENCE_CATEGORIES
    }
    matrix["direct_type"] = {
        "status": "real_reference",
        "case_row_ids": [row_id],
        "rationale": "Exercises a reviewed-case contract using synthetic bytes only",
        "source_references": [reference],
    }
    provenance = RunProvenance(
        "synthetic-snapshot",
        "bioetl-iuphar-input-v1",
        LOCAL_CATALOG_VERSION,
        "3.1.0",
        "2026-11-16T00:00:00Z",
        "2026-11-16T00:01:00Z",
        matching_policy_version="rf002-uniprot-roles-2026-11-23",
    )
    # The synthetic row carries EC 1.1.1.1, so the local catalog now supports
    # Enzyme beside the direct Receptor label and the decision stays in review.
    expected = {
        "match_status": "matched",
        "matched_target_id": "1",
        "iuphar_class": "Receptor",
        "iuphar_annotation_status": "available",
        "decision_status": "requires_review",
    }
    spec = {
        "artifact": "bioetl_iuphar_reference_cases",
        "schema_version": 2,
        "fixture_kind": "synthetic_contract_fixture",
        "reviewer_reference": "synthetic software contract; no scientific reviewer approval",
        "approval_reference": "synthetic software contract only",
        "environment": "unit-test",
        "snapshot_manifest_sha256": "a" * 64,
        "stage0_manifest_sha256": plan.manifest_sha256,
        "selected_source_paths": list(plan.selected_source_paths),
        "expected_rows": 1,
        "source_imports": [
            {
                "source_path": item.source_path,
                "format_version": item.format_version,
                "target_kind": item.target_kind,
            }
            for item in plan.source_imports
        ],
        "cohort_manifest_sha256": cohort.cohort_manifest_sha256,
        "conversion_ledger_sha256": cohort.conversion_ledger_sha256,
        "normalization_version": provenance.normalization_version,
        "rules_version": provenance.rules_version,
        "classification_schema_version": provenance.schema_version,
        "matching_policy_version": provenance.matching_policy_version,
        "taxonomy_scope": ["9606"],
        "scope_declaration": {
            "scope_id": "synthetic-contract-scope",
            "kind": "bounded_reviewed_reference",
            "approval_reference": "synthetic scope fixture only",
            "limitations": [
                "No real biological accuracy or reviewer approval established"
            ],
            "reviewed_row_ids": [row_id],
            "unreviewed_row_ids": [],
        },
        "reference_matrix": matrix,
        "cases": [
            {
                "input_row_id": row_id,
                "categories": ["direct_type"],
                "reference_status": "real_reference",
                "expected": expected,
                "source_references": [reference],
            }
        ],
    }
    return cohort, provenance, spec


def _validate(reference_inputs, root: Path):
    cohort, provenance, spec = reference_inputs
    return validate_reference_specification(
        spec, cohort=cohort, provenance=provenance, root=root
    )


def test_bounded_scope_declares_every_category_without_accepting_accuracy(
    tmp_path: Path, reference_inputs
):
    receipt = _validate(reference_inputs, tmp_path)
    assert receipt["scientific_status"] == "bounded_reference_cases_only"
    assert receipt["biological_accuracy_accepted"] is False
    assert set(receipt["reference_coverage"]["categories"]) == set(
        REQUIRED_REFERENCE_CATEGORIES
    )


def test_extended_fields_require_reference_schema_three(
    tmp_path: Path, reference_inputs
):
    _, _, spec = reference_inputs
    spec["cases"][0]["expected"]["iuphar_family_id"] = "320"
    spec["cases"][0]["expected"]["match_methods"] = ["ensembl_gene"]
    with pytest.raises(ValueError, match="unsupported reference expectation field"):
        _validate(reference_inputs, tmp_path)
    spec["schema_version"] = 3
    assert (
        _validate(reference_inputs, tmp_path)["biological_accuracy_accepted"] is False
    )


@pytest.mark.parametrize("field", sorted(REQUIRED_REFERENCE_FIELDS))
def test_real_case_cannot_omit_required_expected_field(
    tmp_path: Path, reference_inputs, field: str
):
    _, _, spec = reference_inputs
    spec["cases"][0]["expected"].pop(field)
    with pytest.raises(ValueError, match="complete direct/match/annotation/decision"):
        _validate(reference_inputs, tmp_path)


@pytest.mark.parametrize("category", ["local_vs_direct", "non_applicable"])
def test_real_case_requires_category_specific_expected_fields(
    tmp_path: Path, reference_inputs, category: str
):
    _, _, spec = reference_inputs
    matrix = spec["reference_matrix"]
    matrix[category], matrix["direct_type"] = (
        matrix["direct_type"],
        matrix[category],
    )
    spec["cases"][0]["categories"] = [category]
    with pytest.raises(ValueError, match="category-specific expectations"):
        _validate(reference_inputs, tmp_path)


def test_missing_category_cannot_be_silently_covered_by_one_case(
    tmp_path: Path, reference_inputs
):
    _, _, spec = reference_inputs
    spec["reference_matrix"].pop("identity_conflict")
    with pytest.raises(ValueError, match="all mandatory reference categories"):
        _validate(reference_inputs, tmp_path)


def test_engineering_disposition_does_not_become_real_review_coverage(
    tmp_path: Path, reference_inputs
):
    _, _, spec = reference_inputs
    spec["reference_matrix"]["direct_type"]["status"] = "engineering_only"
    spec["cases"][0]["reference_status"] = "engineering_only"
    with pytest.raises(ValueError, match="reviewed reference coverage"):
        _validate(reference_inputs, tmp_path)


@pytest.mark.parametrize(
    "field",
    ["cohort_manifest_sha256", "conversion_ledger_sha256", "normalization_version"],
)
def test_foreign_cohort_conversion_or_profile_is_rejected(
    tmp_path: Path, reference_inputs, field: str
):
    _, _, spec = reference_inputs
    spec[field] = "d" * 64
    with pytest.raises(ValueError, match="another canonical cohort|versions differ"):
        _validate(reference_inputs, tmp_path)


def test_coverage_partition_must_account_for_every_cohort_row(
    tmp_path: Path, reference_inputs
):
    _, _, spec = reference_inputs
    spec["scope_declaration"]["unreviewed_row_ids"] = ["invented-row"]
    with pytest.raises(ValueError, match="scope differs"):
        _validate(reference_inputs, tmp_path)


def test_changed_review_proof_is_rejected_before_execution(
    tmp_path: Path, reference_inputs
):
    (tmp_path / "engineering-proof.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="proof digest mismatch"):
        _validate(reference_inputs, tmp_path)


def _full_receipt(reference_inputs, root: Path):
    _, _, spec = reference_inputs
    receipt = _validate(reference_inputs, root)
    bindings = {
        "stage0_manifest": "stage0_manifest_sha256",
        "expected_labels": "expected_labels_sha256",
        "cohort_manifest": "cohort_manifest_sha256",
        "conversion_ledger": "conversion_ledger_sha256",
        "pipeline_proof": "pipeline_proof_sha256",
        "pipeline_report": "pipeline_report_sha256",
    }
    for key in bindings.values():
        receipt.setdefault(key, spec.get(key, "b" * 64))
    outputs = dict.fromkeys(
        (
            "classification.json",
            "evidence.json",
            "candidates.json",
            "components.json",
            "diagnostics.json",
            "metrics.json",
        ),
        "c" * 64,
    )
    receipt["output_sha256"] = outputs
    refs = [
        {
            "kind": kind,
            "immutable_uri": (root / (kind + ".json")).as_uri(),
            "sha256": receipt[key],
        }
        for kind, key in bindings.items()
    ]
    refs.extend(
        {"kind": name, "immutable_uri": (root / name).as_uri(), "sha256": digest}
        for name, digest in outputs.items()
    )
    receipt["artifact_references"] = refs
    return receipt


def test_receipt_is_replayable_only_with_all_bound_reference_identities(
    tmp_path: Path, reference_inputs
):
    receipt = _full_receipt(reference_inputs, tmp_path)
    validate_reference_coverage_receipt(receipt)
    broken = copy.deepcopy(receipt)
    broken["artifact_references"].pop()
    with pytest.raises(ValueError, match="replayable reference"):
        validate_reference_coverage_receipt(broken)


def test_scientific_status_cannot_be_promoted_by_receipt_flag(
    tmp_path: Path, reference_inputs
):
    receipt = _full_receipt(reference_inputs, tmp_path)
    receipt["biological_accuracy_accepted"] = True
    with pytest.raises(ValueError, match="broad biological accuracy"):
        validate_reference_coverage_receipt(receipt)


@pytest.mark.parametrize("suffix", [".env", ".ENV.local", "config.EnV", "config%2EENV"])
def test_receipt_rejects_environment_uris_without_creating_files(
    tmp_path: Path, reference_inputs, suffix: str
):
    receipt = _full_receipt(reference_inputs, tmp_path)
    receipt["artifact_references"][0]["immutable_uri"] = "file:///proof/" + suffix
    with pytest.raises(ValueError, match="environment files"):
        validate_reference_coverage_receipt(receipt)


def test_declared_scenario_must_actually_occur(tmp_path: Path, reference_inputs):
    cohort, provenance, spec = reference_inputs
    _validate(reference_inputs, tmp_path)
    raw = canonical_json_bytes({"targetId": 1, "type": "gpcr"}).decode()
    snapshot = IndexedSnapshot.build(
        snapshot_id="synthetic-snapshot",
        mapping_version="synthetic",
        complete=True,
        catalog=(
            CatalogTarget("1", ("P12345",), None, None, "9606", ("Fixture",), ()),
        ),
        annotations={
            "1": ProviderAnnotation(
                "1", "gpcr", (), sha256_bytes(raw.encode()), "9606", raw
            )
        },
        family_nodes=(),
        type_to_class={"gpcr": "Receptor"},
        family_to_class={},
    )
    batch = classify_batch(
        cohort.rows, snapshot=snapshot, provenance=provenance, run_id="software-fixture"
    )
    validate_executed_reference_coverage(batch, spec)
    row = batch.rows[0]
    changed = replace(
        batch,
        rows=(replace(row, result=replace(row.result, iuphar_mapping_rule_id=None)),),
    )
    with pytest.raises(AssertionError, match="scenario did not execute"):
        validate_executed_reference_coverage(changed, spec)


def test_full_v2_producer_binds_actual_replay_dependencies(
    tmp_path: Path, acceptance_inputs, reference_inputs
):
    from iuphar_target_class.integration_acceptance import run_integration_acceptance

    old_request, snapshot = acceptance_inputs
    cohort, _, spec = reference_inputs
    stage0 = tmp_path / "stage0/manifest.json"
    spec["snapshot_manifest_sha256"] = old_request.snapshot_manifest_sha256
    labels = tmp_path / "labels-v2.json"
    labels.write_bytes(canonical_json_bytes(spec))
    proof = _stored_proof(
        tmp_path / "v2-proof",
        snapshot,
        old_request.provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
    )
    report = json.loads(old_request.pipeline_report.read_bytes())
    facts = report["observations"]["Target Classification"]["facts"]
    facts.update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
    )
    report_path = tmp_path / "v2-report.json"
    report_path.write_bytes(canonical_json_bytes(report))
    request = replace(
        old_request,
        stage0_manifest=stage0,
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        pipeline_proof=proof,
        pipeline_report=report_path,
    )
    output = tmp_path / "reference-v2-output"
    receipt = run_integration_acceptance(request, snapshot=snapshot, output_dir=output)
    assert receipt["status"] == "PASS", receipt
    assert receipt["schema_version"] == 2
    validate_reference_coverage_receipt(receipt)
    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    kinds = {item["kind"] for item in receipt["artifact_references"]}
    assert {
        "stage0_manifest",
        "expected_labels",
        "conversion_ledger",
        "cohort_manifest",
        "pipeline_proof",
        "pipeline_report",
        "stage0_evidence",
    }.issubset(kinds)
    for reference in receipt["artifact_references"]:
        actual = Path(url2pathname(urlsplit(reference["immutable_uri"]).path))
        assert sha256_file(actual) == reference["sha256"]


@pytest.mark.parametrize(
    ("include_family", "include_type"), [(True, False), (True, True), (False, True)]
)
def test_full_v3_producer_binds_overlay_bytes(
    tmp_path, acceptance_inputs, reference_inputs, include_family, include_type
):
    from iuphar_target_class.integration_acceptance import run_integration_acceptance

    old_request, snapshot = acceptance_inputs
    cohort, _, spec = reference_inputs
    source_digest = spec["cases"][0]["source_references"][0]["sha256"]
    overlay_document = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": snapshot.snapshot_id,
        "dictionary_version": "fixture",
        "memberships": [
            {
                "target_id": "1",
                "family_id": "320",
                "taxon": "9606",
                "entity": "protein",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "1",
                    "source_hash": source_digest,
                    "decision_ref": "fixture",
                },
            }
        ],
        "type_assertions": [],
        "family_names": [
            {
                "family_id": "320",
                "name": "Fixture family",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "1",
                    "source_hash": source_digest,
                    "decision_ref": "fixture",
                },
            }
        ],
        "limits": {"max_records": 20, "max_candidates": 20},
    }
    if not include_family:
        overlay_document["memberships"] = []
        overlay_document["family_names"] = []
    if include_type:
        overlay_document["type_assertions"].append(
            {
                "target_id": "1",
                "type_name": "Receptor",
                "type_index": "1-02",
                "taxon": "9606",
                "entity": "protein",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "1",
                    "source_hash": source_digest,
                    "decision_ref": "fixture",
                },
            }
        )
    overlay = canonical_json_bytes(overlay_document)
    spec["schema_version"] = 3
    spec["snapshot_manifest_sha256"] = old_request.snapshot_manifest_sha256
    spec["cases"][0]["expected"]["accepted_annotation_ids"] = ["fixture"]
    if include_family:
        spec["cases"][0]["expected"].update(
            iuphar_family_id="320",
            iuphar_family_name="Fixture family",
            family_scope="9606:protein",
        )
    if include_type:
        spec["cases"][0]["expected"].update(
            iuphar_type_name="Receptor",
            iuphar_type_index="1-02",
            type_scope="9606:protein",
        )
    labels = tmp_path / "labels-v3.json"
    labels.write_bytes(canonical_json_bytes(spec))
    shadow_profile = canonical_json_bytes(
        {
            "extended_reference": {
                "path": "overlay.json",
                "sha256": sha256_bytes(overlay),
            }
        }
    )
    request = replace(
        old_request,
        stage0_manifest=tmp_path / "stage0/manifest.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        extended_reference_bytes=overlay,
        shadow_profile_bytes=shadow_profile,
    )
    proof = _stored_proof(
        tmp_path / "v3-proof",
        snapshot,
        request.provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        extended_reference=request.extended_reference,
        profile_sha256=sha256_bytes(shadow_profile),
    )
    report = json.loads(old_request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"].update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
        profile_sha256=sha256_bytes(shadow_profile),
    )
    report_path = tmp_path / "v3-report.json"
    report_path.write_bytes(canonical_json_bytes(report))
    request = replace(request, pipeline_proof=proof, pipeline_report=report_path)
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "v3-output"
    )
    different_shadow = canonical_json_bytes(
        {
            "extended_reference": {
                "path": "overlay.json",
                "sha256": sha256_bytes(overlay),
            },
            "other": True,
        }
    )
    rejected = run_integration_acceptance(
        replace(request, shadow_profile_bytes=different_shadow),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-wrong-shadow",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "shadow profile digest mismatch" in rejected["reason"]
    rejected = run_integration_acceptance(
        replace(request, shadow_profile_bytes=None),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-missing-shadow",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "requires immutable shadow profile" in rejected["reason"]
    rejected = run_integration_acceptance(
        replace(
            request, shadow_profile_bytes=b'{"extended_reference":{"sha256":"wrong"}}'
        ),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-wrong-overlay-pin",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "overlay digest mismatch" in rejected["reason"]
    assert receipt["status"] == "PASS", receipt
    assert receipt["extended_reference_sha256"] == sha256_bytes(overlay)
    assert receipt["reference_cases_schema_version"] == 3
    assert (tmp_path / "v3-output/extended-reference.json").read_bytes() == overlay
    assert receipt["shadow_profile_sha256"] == sha256_bytes(shadow_profile)
    assert (tmp_path / "v3-output/shadow-profile.json").read_bytes() == shadow_profile
    shadow_refs = [
        item
        for item in receipt["artifact_references"]
        if item["kind"] == "shadow_profile"
    ]
    assert len(shadow_refs) == 1
    assert shadow_refs[0]["sha256"] == sha256_bytes(shadow_profile)
    from bioetl.infrastructure.adapters.iuphar import validate_acceptance_receipt

    validate_acceptance_receipt(
        receipt, snapshot_manifest_sha256=request.snapshot_manifest_sha256
    )

    no_scope_spec = copy.deepcopy(spec)
    scope_field = "family_scope" if include_family else "type_scope"
    del no_scope_spec["cases"][0]["expected"][scope_field]
    no_scope_labels = tmp_path / "labels-v3-without-scope.json"
    no_scope_labels.write_bytes(canonical_json_bytes(no_scope_spec))
    rejected = run_integration_acceptance(
        replace(
            request,
            expected_labels=no_scope_labels,
            expected_labels_sha256=sha256_file(no_scope_labels),
        ),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-unreviewed-scope",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "unreviewed exact-scope" in rejected["reason"]

    no_ids_spec = copy.deepcopy(spec)
    del no_ids_spec["cases"][0]["expected"]["accepted_annotation_ids"]
    no_ids_labels = tmp_path / "labels-v3-without-annotation-ids.json"
    no_ids_labels.write_bytes(canonical_json_bytes(no_ids_spec))
    rejected = run_integration_acceptance(
        replace(
            request,
            expected_labels=no_ids_labels,
            expected_labels_sha256=sha256_file(no_ids_labels),
        ),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-unreviewed-annotation-ids",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "unreviewed exact-scope" in rejected["reason"]

    # Correct values do not qualify provenance absent from the reviewed case.
    wrong_provenance = json.loads(overlay)
    fact_kind = (
        "family_names"
        if include_family and include_type
        else "memberships"
        if include_family
        else "type_assertions"
    )
    wrong_provenance[fact_kind][0]["provenance"]["source_hash"] = "0" * 64
    wrong_bytes = canonical_json_bytes(wrong_provenance)
    wrong_profile = canonical_json_bytes(
        {
            "extended_reference": {
                "path": "overlay.json",
                "sha256": sha256_bytes(wrong_bytes),
            }
        }
    )
    wrong_request = replace(
        request,
        extended_reference_bytes=wrong_bytes,
        shadow_profile_bytes=wrong_profile,
    )
    wrong_proof = _stored_proof(
        tmp_path / "v3-unreviewed-provenance-proof",
        snapshot,
        request.provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        extended_reference=wrong_request.extended_reference,
        profile_sha256=sha256_bytes(wrong_profile),
    )
    wrong_report = json.loads(report_path.read_bytes())
    wrong_report["observations"]["Target Classification"]["facts"].update(
        evidence_manifest_uri=wrong_proof.as_uri(),
        evidence_manifest_sha256=sha256_file(wrong_proof),
        profile_sha256=sha256_bytes(wrong_profile),
    )
    wrong_report_path = tmp_path / "v3-unreviewed-provenance-report.json"
    wrong_report_path.write_bytes(canonical_json_bytes(wrong_report))
    rejected = run_integration_acceptance(
        replace(
            wrong_request, pipeline_proof=wrong_proof, pipeline_report=wrong_report_path
        ),
        snapshot=snapshot,
        output_dir=tmp_path / "v3-unreviewed-provenance",
    )
    assert rejected["status"] == "BLOCKED_INPUT"
    assert "unreviewed exact-scope" in rejected["reason"]

    # A single reviewed outcome must not admit unrelated facts in the same
    # overlay, even when those facts do not affect the reviewed row.
    for field, extra in (
        (
            "memberships",
            {
                "target_id": "2",
                "family_id": "320",
                "taxon": "9606",
                "entity": "protein",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "2",
                    "source_hash": "fixture",
                    "decision_ref": "fixture",
                },
            },
        ),
        (
            "type_assertions",
            {
                "target_id": "2",
                "type_name": "Receptor",
                "type_index": "1-02",
                "taxon": "9606",
                "entity": "protein",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "2",
                    "source_hash": "fixture",
                    "decision_ref": "fixture",
                },
            },
        ),
        (
            "family_names",
            {
                "family_id": "320",
                "name": "Fixture family",
                "provenance": {
                    "origin_group": "fixture",
                    "source_row": "unreviewed",
                    "source_hash": source_digest,
                    "decision_ref": "unreviewed-decision",
                },
            },
        ),
    ):
        broader = json.loads(overlay)
        broader[field].append(extra)
        broader_bytes = canonical_json_bytes(broader)
        broader_profile = canonical_json_bytes(
            {
                "extended_reference": {
                    "path": "overlay.json",
                    "sha256": sha256_bytes(broader_bytes),
                }
            }
        )
        broader_request = replace(
            request,
            extended_reference_bytes=broader_bytes,
            shadow_profile_bytes=broader_profile,
        )
        broader_proof = _stored_proof(
            tmp_path / f"v3-unreviewed-proof-{field}",
            snapshot,
            request.provenance,
            row_id=cohort.rows[0].input_row_id,
            rows=cohort.rows,
            extended_reference=broader_request.extended_reference,
            profile_sha256=sha256_bytes(broader_profile),
        )
        broader_report = json.loads(report_path.read_bytes())
        broader_report["observations"]["Target Classification"]["facts"].update(
            evidence_manifest_uri=broader_proof.as_uri(),
            evidence_manifest_sha256=sha256_file(broader_proof),
            profile_sha256=sha256_bytes(broader_profile),
        )
        broader_report_path = tmp_path / f"v3-unreviewed-report-{field}.json"
        broader_report_path.write_bytes(canonical_json_bytes(broader_report))
        rejected = run_integration_acceptance(
            replace(
                broader_request,
                pipeline_proof=broader_proof,
                pipeline_report=broader_report_path,
            ),
            snapshot=snapshot,
            output_dir=tmp_path / f"v3-unreviewed-{field}",
        )
        assert rejected["status"] == "BLOCKED_INPUT"
        assert "unreviewed exact-scope" in rejected["reason"]


def test_produced_exact_scope_receipt_admits_v33_profile(
    tmp_path: Path, acceptance_inputs, reference_inputs
):
    """Exercise receipt production through the actual V33 loader and adapter.

    Every source, review and pipeline proof in this test is synthetic; this is
    not an acceptance of a biological dataset.
    """
    from bioetl.infrastructure.adapters.iuphar import (
        IupharTargetClassificationAdapter,
        load_profile,
        load_snapshot_manifest,
    )
    from iuphar_target_class.integration_acceptance import run_integration_acceptance
    from tests.helpers.iuphar_snapshot import (
        synthetic_export_row,
        synthetic_snapshot_bundle,
    )

    old_request, _ = acceptance_inputs
    cohort, _, spec = reference_inputs
    root, bundle = synthetic_snapshot_bundle(
        tmp_path / "provider", rows=[synthetic_export_row(family_id="320")]
    )
    loaded_snapshot = load_snapshot_manifest(
        root / "snapshot.json", bundle.snapshot_sha256
    )
    snapshot = loaded_snapshot.snapshot
    provenance = replace(old_request.provenance, snapshot_id=snapshot.snapshot_id)
    source = {
        "origin_group": "synthetic",
        "source_row": "1",
        "source_hash": spec["cases"][0]["source_references"][0]["sha256"],
        "decision_ref": "synthetic-review-only",
    }
    overlay = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": snapshot.snapshot_id,
        "dictionary_version": "synthetic-only",
        "memberships": [
            {
                "target_id": "1",
                "family_id": "320",
                "taxon": "9606",
                "entity": "protein",
                "provenance": source,
            }
        ],
        "type_assertions": [],
        "family_names": [
            {"family_id": "320", "name": "synthetic family", "provenance": source}
        ],
        "limits": {"max_records": 20, "max_candidates": 20},
    }
    overlay_bytes = canonical_json_bytes(overlay)
    (root / "overlay.json").write_bytes(overlay_bytes)
    profile = json.loads((root / "profile.json").read_bytes())
    profile["extended_reference"] = {
        "path": "overlay.json",
        "sha256": sha256_bytes(overlay_bytes),
    }
    shadow_bytes = canonical_json_bytes(profile)
    spec["schema_version"] = 3
    spec["snapshot_manifest_sha256"] = bundle.snapshot_sha256
    matrix = spec["reference_matrix"]
    matrix["direct_family"], matrix["direct_type"] = (
        matrix["direct_type"],
        matrix["direct_family"],
    )
    spec["cases"][0]["categories"] = ["direct_family"]
    spec["cases"][0]["expected"].update(
        iuphar_annotation_status="partial",
        iuphar_family_id="320",
        iuphar_family_name="synthetic family",
        family_scope="9606:protein",
        accepted_annotation_ids=["synthetic-review-only"],
    )
    labels = tmp_path / "producer-consumer-labels.json"
    labels.write_bytes(canonical_json_bytes(spec))
    request = replace(
        old_request,
        stage0_manifest=tmp_path / "stage0/manifest.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        snapshot_manifest_sha256=bundle.snapshot_sha256,
        provenance=provenance,
        extended_reference_bytes=overlay_bytes,
        shadow_profile_bytes=shadow_bytes,
    )
    proof = _stored_proof(
        tmp_path / "producer-consumer-proof",
        snapshot,
        provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        extended_reference=request.extended_reference,
        profile_sha256=sha256_bytes(shadow_bytes),
        snapshot_manifest_sha256=bundle.snapshot_sha256,
    )
    report = json.loads(old_request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"].update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
        snapshot_manifest_sha256=bundle.snapshot_sha256,
        profile_sha256=sha256_bytes(shadow_bytes),
    )
    report_path = tmp_path / "producer-consumer-report.json"
    report_path.write_bytes(canonical_json_bytes(report))
    receipt = run_integration_acceptance(
        replace(request, pipeline_proof=proof, pipeline_report=report_path),
        snapshot=snapshot,
        output_dir=tmp_path / "producer-consumer-output",
    )
    assert receipt["status"] == "PASS", receipt
    receipt_bytes = canonical_json_bytes(receipt)
    (root / "acceptance.json").write_bytes(receipt_bytes)
    profile["acceptance"] = {
        "path": "acceptance.json",
        "sha256": sha256_bytes(receipt_bytes),
    }
    final_profile = canonical_json_bytes(profile)
    (root / "enrich-profile.json").write_bytes(final_profile)
    admitted = load_profile(root / "enrich-profile.json", sha256_bytes(final_profile))
    adapter = IupharTargetClassificationAdapter(admitted, table_contract="3.3.0")
    result = adapter.classify_record(
        {
            "target_id": "CHEMBL1",
            "target_type": "SINGLE PROTEIN",
            "taxonomy_id": 9606,
            "organism": "Homo sapiens",
            "component_accessions": '["P12345"]',
        },
        input_row_id="synthetic",
        run_id="synthetic",
        run_started_at="2026-11-16T00:00:00Z",
    )
    assert result.projection["iuphar_family_id"] == "320"
    assert result.projection["iuphar_family_name"] == "synthetic family"
    assert result.projection["iuphar_type_name"] is None
    assert result.projection["iuphar_type_index"] is None
    overlay["memberships"][0]["family_id"] = "321"
    (root / "overlay.json").write_bytes(canonical_json_bytes(overlay))
    with pytest.raises(ValueError, match="digest"):
        load_profile(root / "enrich-profile.json", sha256_bytes(final_profile))
