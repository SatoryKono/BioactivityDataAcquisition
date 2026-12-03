"""Synthetic V33 producer-to-loader controls, not biological qualification."""

from __future__ import annotations

import copy
import csv
import io
import json
from dataclasses import replace

import pytest

from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    LocalTargetClassificationEvidenceStore,
    load_profile,
)
from bioetl.infrastructure.adapters.iuphar.cohort_contract import KERNEL_EXTENDED_V1
from bioetl.infrastructure.adapters.iuphar.cohort_projection import CANONICAL_FORMAT_V2
from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
    EXTENDED_PROFILE_VERSIONS,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
)
from iuphar_target_class.bioetl_input import project_target_fields
from iuphar_target_class.integration_acceptance import (
    IntegrationAcceptanceRequest,
    _verified_channel_source,
    run_integration_acceptance,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline_acceptance import load_admitted_cohort
from iuphar_target_class.pipeline_proof import (
    PipelineExecutionBinding,
    _reconcile_extended_input,
)
from iuphar_target_class.reference_coverage import REQUIRED_REFERENCE_CATEGORIES
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from tests.helpers.iuphar_snapshot import synthetic_snapshot_bundle, write_fixture_json
from tests.unit.iuphar_target_class.test_stage0_v2 import _bundle

pytestmark = pytest.mark.unit


def _synthetic_shadow_profile(tmp_path):
    """Build source-pinned local dependencies without manufacturing a receipt."""
    root, base = synthetic_snapshot_bundle(tmp_path)
    snapshot = json.loads((root / "snapshot.json").read_bytes())
    sources = {}
    for name, header, fields in (
        (
            "_IUPHAR_target.csv",
            TARGET_HEADER,
            {
                "target_id": "1",
                "gene_name": "GENE1",
                "Type_name": "enzyme",
                "type_index": "2",
            },
        ),
        (
            "_IUPHAR_family.csv",
            FAMILY_HEADER,
            {"family_id": "1", "family_name": "synthetic family", "target_id": "1"},
        ),
    ):
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerow(fields)
        data = stream.getvalue().encode()
        (root / name).write_bytes(data)
        sources[name] = {"path": name, "sha256": sha256_bytes(data)}
    provenance = {
        "source": "_IUPHAR_family.csv",
        "origin_group": "synthetic",
        "source_row": "1",
        "source_hash": sources["_IUPHAR_family.csv"]["sha256"],
        "decision_ref": "synthetic-test-only",
    }
    review = {
        "artifact": "bioetl_iuphar_reviewed_inputs",
        "schema_version": 2,
        "source_sha256": {name: item["sha256"] for name, item in sources.items()},
        "limits": {"max_records": 100, "max_candidates": 10},
        "identity_edges": [],
        "family_graph": [],
        "coverage": [],
        "ledger": [],
        "memberships": [
            {
                "target_id": "1",
                "family_id": "1",
                "taxon": "9606",
                "entity": "protein",
                "component": None,
                "provenance": provenance,
            }
        ],
        "type_assertions": [],
    }
    review_sha = write_fixture_json(root / "extended-review.json", review)
    bundle_sha = write_fixture_json(
        root / "reference.json",
        {
            "artifact": "bioetl_iuphar_exact_scope_reference",
            "schema_version": 1,
            "snapshot_id": snapshot["snapshot_id"],
            "snapshot_manifest_sha256": base.snapshot_sha256,
            "dictionary_version": "synthetic-v1",
            "sources": sources,
            "reviewed_inputs": {"path": "extended-review.json", "sha256": review_sha},
            "family_names": [
                {"family_id": "1", "name": "synthetic family", "provenance": provenance}
            ],
        },
    )
    keys = (
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
    )
    profile = {
        "artifact": "bioetl_iuphar_profile",
        "schema_version": 3,
        "snapshot": {"path": "snapshot.json", "sha256": base.snapshot_sha256},
        "reference_bundle": {"path": "reference.json", "sha256": bundle_sha},
        "acceptance": None,
        **dict(zip(keys, EXTENDED_PROFILE_VERSIONS, strict=True)),
    }
    return root, profile


@pytest.fixture
def synthetic_occurrence(tmp_path):
    """Use the actual adapter and evidence store; the report envelope is synthetic."""
    profile_root, document = _synthetic_shadow_profile(tmp_path / "profile")
    shadow_path = profile_root / "shadow.json"
    shadow_sha = write_fixture_json(shadow_path, document)
    profile = load_profile(shadow_path, shadow_sha, require_acceptance=False)
    manifest, plan, _ = _bundle(
        tmp_path,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
    )
    cohort = load_admitted_cohort(manifest, plan)
    row = cohort.rows[0]
    business = json.loads(row.fields["source_business_data"])
    started = "2026-11-16T00:01:00Z"
    run_id = "synthetic-adapter-occurrence"
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.3.0")
    result = adapter.classify_record(
        business, input_row_id=row.input_row_id, run_id=run_id, run_started_at=started
    )
    store = LocalTargetClassificationEvidenceStore(
        tmp_path / "proof-store",
        mode="shadow",
        snapshot_manifest_sha256=profile.snapshot.snapshot_manifest_sha256,
        profile_sha256=shadow_sha,
        normalization_version=profile.normalization_version,
        rules_version=profile.rules_version,
        classification_schema_version=profile.classification_schema_version,
        matching_policy_version=profile.matching_policy_version,
    )
    store.publish_result(result, run_id=run_id, batch_id="batch")
    store.finalize_run(run_id=run_id, expected_row_ids=(row.input_row_id,))
    proof = tmp_path / "proof-store" / run_id / "manifest.json"
    proof_doc = json.loads(proof.read_bytes())
    report = tmp_path / "synthetic-report.json"
    keys = (
        "run_id",
        "mode",
        "snapshot_manifest_sha256",
        "profile_sha256",
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
        "row_count",
    )
    write_fixture_json(
        report,
        {
            "schema_version": "pipeline_run_report_v2",
            "identity": {
                "pipeline": "chembl_target",
                "run_id": run_id,
                "status": "success",
            },
            "observations": {
                "Target Classification": {
                    "verdict": "OK",
                    "reason": "verified_target_classification_evidence",
                    "facts": {
                        **{key: proof_doc[key] for key in keys},
                        "evidence_manifest_uri": proof.as_uri(),
                        "evidence_manifest_sha256": sha256_file(proof),
                    },
                }
            },
        },
    )
    source = {"path": "review.txt", "sha256": sha256_file(tmp_path / "review.txt")}
    matrix = {
        category: {
            "status": "out_of_scope",
            "case_row_ids": [],
            "rationale": "Synthetic mechanical fixture only",
            "source_references": [source],
        }
        for category in REQUIRED_REFERENCE_CATEGORIES
    }
    matrix["direct_family"] = {
        "status": "real_reference",
        "case_row_ids": [row.input_row_id],
        "rationale": "Hand-authored expected family; no scientific review",
        "source_references": [source],
    }
    spec = {
        "artifact": "bioetl_iuphar_reference_cases",
        "schema_version": 3,
        "reviewer_reference": "synthetic fixture; not a biological review",
        "approval_reference": "synthetic fixture; not production approval",
        "environment": "isolated synthetic test",
        "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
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
        "normalization_version": profile.normalization_version,
        "rules_version": profile.rules_version,
        "classification_schema_version": profile.classification_schema_version,
        "matching_policy_version": profile.matching_policy_version,
        "taxonomy_scope": ["9606"],
        "scope_declaration": {
            "scope_id": "synthetic-only",
            "kind": "bounded_reviewed_reference",
            "approval_reference": "synthetic only",
            "limitations": ["No biological qualification or live admission"],
            "reviewed_row_ids": [row.input_row_id],
            "unreviewed_row_ids": [],
        },
        "reference_matrix": matrix,
        "cases": [
            {
                "input_row_id": row.input_row_id,
                "categories": ["direct_family"],
                "reference_status": "real_reference",
                "expected": {
                    "match_status": "matched",
                    "matched_target_id": "1",
                    "iuphar_class": "Receptor",
                    "iuphar_annotation_status": "partial",
                    "decision_status": "requires_review",
                    "iuphar_family_id": "1",
                    "iuphar_family_name": "synthetic family",
                    "match_methods": ["uniprot_xref"],
                },
                "source_references": [source],
            }
        ],
    }
    labels = tmp_path / "expected.json"
    labels_sha = write_fixture_json(labels, spec)
    provenance = RunProvenance(
        profile.snapshot.snapshot.snapshot_id,
        profile.normalization_version,
        profile.rules_version,
        profile.classification_schema_version,
        profile.snapshot.retrieved_at,
        started,
        matching_policy_version=profile.matching_policy_version,
    )
    request = IntegrationAcceptanceRequest(
        manifest,
        labels,
        labels_sha,
        profile.snapshot.snapshot_manifest_sha256,
        provenance,
        "synthetic-acceptance",
        proof,
        report,
        species_taxon_ids=profile.snapshot.species_taxon_ids,
        extended_reference=profile.extended_reference,
        require_extended_reference=True,
    )
    return tmp_path, profile_root, document, profile, request, spec


def test_synthetic_adapter_proof_reconciles_then_loader_remains_fail_closed(
    synthetic_occurrence,
):
    _, profile_root, document, profile, request, _ = synthetic_occurrence
    receipt = run_integration_acceptance(
        request, snapshot=profile.snapshot.snapshot, output_dir=profile_root / "actual"
    )
    # This is a proof-verifier regression with a synthetic report envelope;
    # it does not assert that a full chembl_target pipeline actually ran.
    assert receipt["checks"]["pipeline_integration"] == "PASS", receipt
    assert receipt["status"] == "BLOCKED_INPUT"
    assert "V33 qualification unavailable" in receipt["reason"]
    assert receipt["biological_accuracy_accepted"] is False
    assert all(
        receipt["checks"][name] == "NOT_RUN"
        for name in (
            "coverage_exclusions",
            "extended_reference",
            "method_specific_scope",
            "reference_semantic_schema",
        )
    )
    assert "capabilities" not in receipt
    receipt_path = profile_root / "actual" / "acceptance.json"
    document["acceptance"] = {
        "path": "actual/acceptance.json",
        "sha256": sha256_file(receipt_path),
    }
    candidate = profile_root / "candidate.json"
    digest = write_fixture_json(candidate, document)
    with pytest.raises(ValueError, match="acceptance has not passed"):
        load_profile(candidate, digest, require_acceptance=True)


@pytest.mark.parametrize(
    "name",
    ["snapshot.json", "reference.json", "extended-review.json", "_IUPHAR_family.csv"],
)
def test_shadow_loader_rejects_mutated_pinned_dependencies(synthetic_occurrence, name):
    _, profile_root, _, _, _, _ = synthetic_occurrence
    shadow = profile_root / "shadow.json"
    profile_sha = sha256_file(shadow)
    dependency = profile_root / name
    dependency.write_bytes(dependency.read_bytes() + b"tamper")
    with pytest.raises(ValueError, match="digest|hash|SHA"):
        load_profile(shadow, profile_sha, require_acceptance=False)


def test_synthetic_producer_rejects_wrong_expected_value_and_changed_proofs(
    synthetic_occurrence,
):
    root, profile_root, _, profile, request, spec = synthetic_occurrence
    wrong = copy.deepcopy(spec)
    wrong["cases"][0]["expected"]["iuphar_family_name"] = "invented family"
    labels = root / "wrong-expected.json"
    digest = write_fixture_json(labels, wrong)
    result = run_integration_acceptance(
        replace(request, expected_labels=labels, expected_labels_sha256=digest),
        snapshot=profile.snapshot.snapshot,
        output_dir=profile_root / "wrong-expected",
    )
    assert result["status"] == "FAIL"
    assert "reference mismatch" in result["reason"]
    proof = root / "review.txt"
    original = proof.read_bytes()
    proof.write_bytes(original + b"tamper")
    result = run_integration_acceptance(
        request,
        snapshot=profile.snapshot.snapshot,
        output_dir=profile_root / "tampered",
    )
    assert result["status"] == "BLOCKED_INPUT"
    assert "digest mismatch" in result["reason"]
    proof.write_bytes(original)
    manifest = json.loads(request.pipeline_proof.read_bytes())
    output = next(
        request.pipeline_proof.parent / name
        for name in manifest["artifact_sha256"]
        if name.endswith("/classification.json")
    )
    output.write_bytes(output.read_bytes() + b"tamper")
    result = run_integration_acceptance(
        request,
        snapshot=profile.snapshot.snapshot,
        output_dir=profile_root / "tampered-output",
    )
    assert result["status"] == "BLOCKED_INPUT"
    assert result["reason"] == "integration artifact digest mismatch"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_hash", "0" * 64),
        ("source_record", "1"),
        ("taxon", "10090"),
        ("values", ["FORGED"]),
    ],
)
def test_rehashed_pipeline_proof_rejects_changed_runtime_channel(
    synthetic_occurrence, field, value
):
    _, profile_root, _, profile, request, _ = synthetic_occurrence
    proof = request.pipeline_proof
    manifest = json.loads(proof.read_bytes())
    name = next(
        name
        for name in manifest["artifact_sha256"]
        if name.endswith("/classification.json")
    )
    output = proof.parent / name
    rows = json.loads(output.read_bytes())
    channels = json.loads(rows[0]["raw_fields"]["identity_channels"])
    channels[0][field] = value
    rows[0]["raw_fields"]["identity_channels"] = canonical_json_bytes(channels).decode()
    output.write_bytes(canonical_json_bytes(rows))
    row_manifest = output.parent / "row-manifest.json"
    row_doc = json.loads(row_manifest.read_bytes())
    row_doc["artifact_sha256"]["classification.json"] = sha256_file(output)
    row_manifest.write_bytes(canonical_json_bytes(row_doc))
    manifest["artifact_sha256"][name] = sha256_file(output)
    manifest["artifact_sha256"][row_manifest.relative_to(proof.parent).as_posix()] = (
        sha256_file(row_manifest)
    )
    proof.write_bytes(canonical_json_bytes(manifest))
    report = json.loads(request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"][
        "evidence_manifest_sha256"
    ] = sha256_file(proof)
    request.pipeline_report.write_bytes(canonical_json_bytes(report))
    result = run_integration_acceptance(
        request,
        snapshot=profile.snapshot.snapshot,
        output_dir=profile_root / "rehash-tamper",
    )
    assert result["status"] == "BLOCKED_INPUT"
    assert result["reason"] == "pipeline proof input differs from the admitted cohort"


@pytest.fixture
def declared_channels(tmp_path):
    manifest, plan, export = _bundle(
        tmp_path,
        canonical_format_version=CANONICAL_FORMAT_V2,
        input_contract_version=KERNEL_EXTENDED_V1,
        ensembl_gene_id="ENSG00000146648",
        entrez_gene_id="1956",
        hgnc_name="EGFR",
        gene_name="EGFR",
    )
    cohort = load_admitted_cohort(manifest, plan)
    row = cohort.rows[0]
    canonical = dict(row.fields)
    runtime = project_target_fields(
        json.loads(canonical["source_business_data"]),
        "9606",
        input_contract_version=KERNEL_EXTENDED_V1,
    )
    source = _verified_channel_source(cohort, canonical)
    assert source == (export.raw_sha256, "1")
    return cohort, canonical, runtime, source


def test_declared_channels_reconcile_only_after_both_provenances_are_verified(
    declared_channels,
):
    _, canonical, runtime, source = declared_channels
    binding = PipelineExecutionBinding("row", canonical, {}, source)
    assert _reconcile_extended_input(runtime, binding)
    # Canonical kernel output is not a runtime adapter occurrence.
    assert not _reconcile_extended_input(canonical, binding)
    assert not _reconcile_extended_input(
        runtime, replace(binding, verified_channel_source=None)
    )


@pytest.mark.parametrize(
    ("side", "field", "value"),
    [
        ("canonical", "source_hash", "0" * 64),
        ("canonical", "source_record", "2"),
        ("canonical", "taxon", "10090"),
        ("canonical", "origin_group", "forged-origin"),
        ("canonical", "values", ["FORGED"]),
        ("runtime", "source_hash", "0" * 64),
        ("runtime", "source_record", "1"),
        ("runtime", "source_field", "forged"),
        ("runtime", "component_scope", "complex"),
        ("runtime", "raw_tokens", ["FORGED"]),
    ],
)
def test_declared_channels_reject_provenance_scope_or_value_tamper(
    declared_channels, side, field, value
):
    _, original, observed, source = declared_channels
    canonical, runtime = dict(original), dict(observed)
    fields = canonical if side == "canonical" else runtime
    channels = json.loads(fields["identity_channels"])
    channels[0][field] = value
    fields["identity_channels"] = json.dumps(channels)
    assert not _reconcile_extended_input(
        runtime, PipelineExecutionBinding("row", canonical, {}, source)
    )


@pytest.mark.parametrize("field", ["ensembl_gene_id", "entrez_gene_id"])
def test_declared_channels_reject_forged_canonical_alias(declared_channels, field):
    _, original, runtime, source = declared_channels
    canonical = dict(original)
    canonical[field] = "invented"
    assert not _reconcile_extended_input(
        runtime, PipelineExecutionBinding("row", canonical, {}, source)
    )


@pytest.mark.parametrize("field", ["source_hash", "source_record"])
def test_conversion_binding_rejects_changed_source_hash_or_record(
    declared_channels, field
):
    cohort, original, _, _ = declared_channels
    canonical = dict(original)
    channels = json.loads(canonical["identity_channels"])
    channels[0][field] = "0" * 64 if field == "source_hash" else "2"
    canonical["identity_channels"] = json.dumps(channels)
    with pytest.raises(ValueError, match="source binding"):
        _verified_channel_source(cohort, canonical)
