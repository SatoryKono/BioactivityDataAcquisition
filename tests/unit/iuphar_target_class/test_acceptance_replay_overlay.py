"""Synthetic replay contracts only; no biological or production approval is implied."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.adapters.iuphar._stage0_conversion_replay import (
    verify_stage0_canonical_conversion,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import (
    load_reference_bundle,
    load_snapshot_manifest,
)
from iuphar_target_class import acceptance_replay, integration_acceptance
from iuphar_target_class.acceptance_replay import verify_legacy_overlay_receipt_bindings
from iuphar_target_class.identifier_roles import EXTENDED_POLICY_VERSION
from iuphar_target_class.integration_acceptance import run_integration_acceptance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)
from tests.unit.infrastructure.adapters.iuphar.test_exact_scope_bundle import _fixture
from tests.unit.iuphar_target_class.test_integration_acceptance import (
    _rewrite_stored_artifact,
    _stored_proof,
    acceptance_inputs as acceptance_inputs,
)
from tests.unit.iuphar_target_class.test_reference_coverage_v2 import (
    reference_inputs as reference_inputs,
    v3_overlay_inputs as v3_overlay_inputs,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def include_family():
    return True


@pytest.fixture
def include_type():
    return False


@pytest.fixture
def replay_inputs(tmp_path: Path, v3_overlay_inputs):
    """Produce a real synthetic receipt, Stage-0 conversion and row-store proof.

    The bundle pin is a synthetic placeholder: source verification and equality
    with the flat overlay are the caller's separate production obligations.
    """
    request, snapshot, cohort, _, overlay, shadow_raw, _, report_path = (
        v3_overlay_inputs
    )
    overlay_path = tmp_path / "overlay.json"
    overlay_path.write_bytes(overlay)
    profile = json.loads(shadow_raw)
    profile.update(
        normalization_version=request.provenance.normalization_version,
        rules_version=request.provenance.rules_version,
        classification_schema_version=request.provenance.schema_version,
        matching_policy_version=request.provenance.matching_policy_version,
        reference_bundle={"path": "synthetic-bundle.json", "sha256": "e" * 64},
    )
    shadow_raw = canonical_json_bytes(profile)
    request = replace(request, shadow_profile_bytes=shadow_raw)
    proof = _stored_proof(
        tmp_path / "overlay-replay-proof",
        snapshot,
        request.provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        extended_reference=request.extended_reference,
        profile_sha256=sha256_bytes(shadow_raw),
    )
    report = json.loads(report_path.read_bytes())
    report["observations"]["Target Classification"]["facts"].update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
        profile_sha256=sha256_bytes(shadow_raw),
    )
    report_path.write_bytes(canonical_json_bytes(report))
    request = replace(request, pipeline_proof=proof)
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "overlay-replay-output"
    )
    assert receipt["status"] == "PASS", receipt
    profile["acceptance"] = {"path": "acceptance.json", "sha256": "f" * 64}
    return {
        "profile": profile,
        "receipt": receipt,
        "snapshot": snapshot,
        "request": request,
        "overlay_path": overlay_path,
    }


def _replay(inputs, **overrides):
    request = inputs["request"]
    arguments = {
        "snapshot": inputs["snapshot"],
        "snapshot_sha256": request.snapshot_manifest_sha256,
        "retrieved_at": request.provenance.retrieved_at,
        "species_taxon_ids": request.species_taxon_ids,
        "reference": request.extended_reference,
        "reference_path": inputs["overlay_path"],
        "reference_digest": sha256_file(inputs["overlay_path"]),
        "verify_conversion": verify_stage0_canonical_conversion,
    }
    arguments.update(overrides)
    return verify_legacy_overlay_receipt_bindings(
        inputs["profile"], inputs["receipt"], **arguments
    )


def _replace_artifact(inputs, kind: str, raw: bytes):
    receipt = inputs["receipt"]
    artifact = next(
        item for item in receipt["artifact_references"] if item["kind"] == kind
    )
    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    path = Path(url2pathname(urlsplit(artifact["immutable_uri"]).path))
    path.write_bytes(raw)
    artifact["sha256"] = sha256_bytes(raw)
    return artifact["sha256"]


@pytest.mark.parametrize(
    ("include_family", "include_type"),
    [(True, False), (True, True), (False, True)],
    indirect=True,
)
def test_synthetic_producer_receipt_replays_real_conversion_and_outputs(replay_inputs):
    calls = []

    def checked_conversion(path, digest, selected):
        verify_stage0_canonical_conversion(path, digest, selected)
        calls.append((path, digest, selected))

    assert _replay(replay_inputs, verify_conversion=checked_conversion) is None
    request = replay_inputs["request"]
    labels = json.loads(request.expected_labels.read_bytes())
    assert calls == [
        (
            request.stage0_manifest,
            replay_inputs["receipt"]["stage0_manifest_sha256"],
            tuple(labels["selected_source_paths"]),
        )
    ]


def test_synthetic_source_verified_bundle_and_legacy_producer_can_replay(
    tmp_path: Path, acceptance_inputs, reference_inputs, monkeypatch
):
    """Synthetic source rows and stored execution, not biological approval."""
    old_request, _ = acceptance_inputs
    cohort, _, spec = reference_inputs
    root, bundle, _, _ = _fixture(tmp_path / "source-verified")
    snapshot = load_snapshot_manifest(
        root / "snapshot.json", bundle["snapshot_manifest_sha256"]
    )
    bundle_path = root / "reference.json"
    bundle_digest = sha256_file(bundle_path)
    source_verified = load_reference_bundle(
        bundle_path, bundle_digest, snapshot=snapshot
    )
    review = json.loads((root / "extended-review.json").read_bytes())
    overlay = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_exact_scope_reference",
            "schema_version": 1,
            "snapshot_id": bundle["snapshot_id"],
            "dictionary_version": bundle["dictionary_version"],
            "memberships": review["memberships"],
            "type_assertions": review["type_assertions"],
            "family_names": bundle["family_names"],
            "limits": review["limits"],
        }
    )
    overlay_path = root / "overlay.json"
    overlay_path.write_bytes(overlay)
    profile = json.loads((root / "profile.json").read_bytes())
    profile.update(
        reference_bundle={"path": "reference.json", "sha256": bundle_digest},
        extended_reference={"path": "overlay.json", "sha256": sha256_bytes(overlay)},
    )
    shadow = canonical_json_bytes(profile)
    source = {
        "path": "_IUPHAR_family.csv",
        "sha256": sha256_file(root / "_IUPHAR_family.csv"),
    }
    spec.update(
        schema_version=3, snapshot_manifest_sha256=bundle["snapshot_manifest_sha256"]
    )
    matrix = spec["reference_matrix"]
    matrix["direct_family"], matrix["direct_type"] = (
        matrix["direct_type"],
        matrix["direct_family"],
    )
    for entry in matrix.values():
        entry["source_references"] = [source]
    case = spec["cases"][0]
    case["categories"] = ["direct_family"]
    case["source_references"] = [source]
    case["expected"].update(
        iuphar_annotation_status="partial",
        iuphar_family_id="1",
        iuphar_family_name="synthetic family",
        family_scope="9606:protein",
        accepted_annotation_ids=["synthetic-test-only"],
    )
    labels = root / "synthetic-labels.json"
    labels.write_bytes(canonical_json_bytes(spec))
    provenance = replace(
        old_request.provenance,
        snapshot_id=snapshot.snapshot.snapshot_id,
        retrieved_at=snapshot.retrieved_at,
    )
    request = replace(
        old_request,
        stage0_manifest=tmp_path / "stage0/manifest.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        snapshot_manifest_sha256=snapshot.snapshot_manifest_sha256,
        provenance=provenance,
        extended_reference_bytes=overlay,
        shadow_profile_bytes=shadow,
    )
    assert request.extended_reference == source_verified
    proof = _stored_proof(
        tmp_path / "source-verified-proof",
        snapshot.snapshot,
        provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        extended_reference=request.extended_reference,
        profile_sha256=sha256_bytes(shadow),
        snapshot_manifest_sha256=snapshot.snapshot_manifest_sha256,
    )
    report = json.loads(old_request.pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["facts"].update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
        snapshot_manifest_sha256=snapshot.snapshot_manifest_sha256,
        profile_sha256=sha256_bytes(shadow),
    )
    report_path = tmp_path / "source-verified-report.json"
    report_path.write_bytes(canonical_json_bytes(report))
    request = replace(request, pipeline_proof=proof, pipeline_report=report_path)
    receipt = run_integration_acceptance(
        request,
        snapshot=snapshot.snapshot,
        output_dir=tmp_path / "source-verified-output",
    )
    assert receipt["status"] == "PASS", receipt
    receipt_path = root / "executed-receipt.json"
    receipt_path.write_bytes(canonical_json_bytes(receipt))
    profile["acceptance"] = {
        "path": receipt_path.name,
        "sha256": sha256_file(receipt_path),
    }
    profile_path = root / "accepted-profile.json"
    profile_path.write_bytes(canonical_json_bytes(profile))
    accepted = load_profile(profile_path, sha256_file(profile_path))
    assert accepted.extended_reference == source_verified
    assert accepted.snapshot.snapshot.reference_catalog is None
    # A receipt can be moved with its proof files: relative artifact URIs are
    # resolved from the receipt, not from the process working directory.
    _, classification = acceptance_replay._receipt_artifact(
        receipt, "classification.json"
    )
    (root / "relative-classification.json").write_bytes(classification)
    relative_receipt = json.loads(canonical_json_bytes(receipt))
    classification_ref = next(
        item
        for item in relative_receipt["artifact_references"]
        if item["kind"] == "classification.json"
    )
    classification_ref["immutable_uri"] = "file:relative-classification.json"
    relative_receipt_path = root / "relative-receipt.json"
    relative_receipt_path.write_bytes(canonical_json_bytes(relative_receipt))
    relative_profile = dict(
        profile,
        acceptance={
            "path": relative_receipt_path.name,
            "sha256": sha256_file(relative_receipt_path),
        },
    )
    relative_profile_path = root / "relative-profile.json"
    relative_profile_path.write_bytes(canonical_json_bytes(relative_profile))
    monkeypatch.chdir(tmp_path)
    assert (
        load_profile(
            relative_profile_path, sha256_file(relative_profile_path)
        ).extended_reference
        == source_verified
    )
    escaped = tmp_path / "escaped-classification.json"
    escaped.write_bytes(classification)
    (root / "classification-link.json").symlink_to(escaped)
    for uri in ("file:../escaped-classification.json", "file:classification-link.json"):
        classification_ref["immutable_uri"] = uri
        relative_receipt_path.write_bytes(canonical_json_bytes(relative_receipt))
        relative_profile["acceptance"]["sha256"] = sha256_file(relative_receipt_path)
        relative_profile_path.write_bytes(canonical_json_bytes(relative_profile))
        with pytest.raises(ValueError, match="relative acceptance artifact"):
            load_profile(relative_profile_path, sha256_file(relative_profile_path))
    classification_ref["immutable_uri"] = "file:relative-classification.json"
    relative_receipt_path.write_bytes(canonical_json_bytes(relative_receipt))
    relative_profile["acceptance"]["sha256"] = sha256_file(relative_receipt_path)
    relative_profile_path.write_bytes(canonical_json_bytes(relative_profile))
    (root / "relative-classification.json").write_bytes(classification + b"tampered")
    with pytest.raises(ValueError, match="acceptance artifact digest mismatch"):
        load_profile(relative_profile_path, sha256_file(relative_profile_path))
    # The migration closure must preserve the same executed overlay receipt,
    # not just a shadow profile without its acceptance dependencies.
    from bioetl.infrastructure.storage.target_migration_dependencies import (
        collect_target_dependencies,
    )

    config = tmp_path / "deployment.json"
    config.write_text(
        json.dumps(
            {
                "pipeline": {
                    "target_classification": {
                        "mode": "enrich",
                        "snapshot_manifest": str(profile_path),
                        "snapshot_manifest_sha256": sha256_file(profile_path),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    dependencies = collect_target_dependencies(workspace=tmp_path, configs=(config,))
    for kind in ("extended_reference", "shadow_profile"):
        artifact, raw = acceptance_replay._receipt_artifact(receipt, kind)
        assert dependencies[artifact.relative_to(tmp_path).as_posix()] == sha256_bytes(
            raw
        )
    verify_legacy_overlay_receipt_bindings(
        profile,
        receipt,
        snapshot=snapshot.snapshot,
        snapshot_sha256=snapshot.snapshot_manifest_sha256,
        retrieved_at=snapshot.retrieved_at,
        species_taxon_ids=snapshot.species_taxon_ids,
        reference=source_verified,
        reference_path=overlay_path,
        reference_digest=sha256_bytes(overlay),
        verify_conversion=verify_stage0_canonical_conversion,
    )
    _, classification = acceptance_replay._receipt_artifact(
        receipt, "classification.json"
    )
    digest = _replace_artifact(
        {"receipt": receipt}, "classification.json", classification + b" "
    )
    receipt["output_sha256"]["classification.json"] = digest
    receipt_path.write_bytes(canonical_json_bytes(receipt))
    profile["acceptance"]["sha256"] = sha256_file(receipt_path)
    profile_path.write_bytes(canonical_json_bytes(profile))
    with pytest.raises(ValueError, match="output differs from the replayed execution"):
        load_profile(profile_path, sha256_file(profile_path))


def test_replay_does_not_activate_extended_matching_catalog(replay_inputs, monkeypatch):
    reference = replay_inputs["request"].extended_reference
    snapshot = replace(replay_inputs["snapshot"], reference_catalog=reference.catalog)
    seen = []

    def checked_classify(rows, **kwargs):
        assert kwargs["snapshot"].reference_catalog is None
        assert kwargs["provenance"].matching_policy_version != EXTENDED_POLICY_VERSION
        seen.append(True)
        return classify_batch(rows, **kwargs)

    monkeypatch.setattr(acceptance_replay, "classify_batch", checked_classify)
    monkeypatch.setattr(integration_acceptance, "classify_batch", checked_classify)
    _replay(replay_inputs, snapshot=snapshot)
    assert len(seen) == 2


def test_replay_does_not_require_extended_only_capabilities(replay_inputs, monkeypatch):
    def reject_extended_gate(*args):
        raise AssertionError("extended-only capability gate must not run")

    monkeypatch.setattr(
        acceptance_replay, "_require_extended_capability_coverage", reject_extended_gate
    )
    _replay(replay_inputs)


def test_rejects_rehashed_receipt_overlay_different_from_profile(replay_inputs):
    digest = _replace_artifact(replay_inputs, "extended_reference", b"{}")
    replay_inputs["receipt"]["extended_reference_sha256"] = digest
    with pytest.raises(ValueError, match="overlay differs from the profile"):
        _replay(replay_inputs)


def test_rejects_reference_object_that_does_not_match_overlay_bytes(replay_inputs):
    reference = replay_inputs["request"].extended_reference
    with pytest.raises(ValueError, match="overlay differs from the verified reference"):
        _replay(replay_inputs, reference=replace(reference, dictionary_version="other"))


def test_rejects_rehashed_shadow_profile_different_from_selected_profile(replay_inputs):
    shadow = dict(replay_inputs["profile"], extra="synthetic-tampering")
    digest = _replace_artifact(
        replay_inputs, "shadow_profile", canonical_json_bytes(shadow)
    )
    replay_inputs["receipt"]["shadow_profile_sha256"] = digest
    with pytest.raises(ValueError, match="shadow profile differs"):
        _replay(replay_inputs)


def test_rejects_overlay_not_pinned_by_rehashed_shadow_profile(replay_inputs):
    profile = replay_inputs["profile"]
    profile["extended_reference"]["sha256"] = "0" * 64
    shadow = {key: value for key, value in profile.items() if key != "acceptance"}
    digest = _replace_artifact(
        replay_inputs, "shadow_profile", canonical_json_bytes(shadow)
    )
    replay_inputs["receipt"]["shadow_profile_sha256"] = digest
    proof = json.loads(replay_inputs["request"].pipeline_proof.read_bytes())
    proof["profile_sha256"] = digest
    digest = _replace_artifact(
        replay_inputs, "pipeline_proof", canonical_json_bytes(proof)
    )
    replay_inputs["receipt"]["pipeline_proof_sha256"] = digest
    with pytest.raises(ValueError, match="shadow profile overlay digest mismatch"):
        _replay(replay_inputs)


def test_rejects_species_absent_from_snapshot(replay_inputs):
    snapshot = replay_inputs["snapshot"]
    other_target = replace(snapshot.catalog[0], species="10090")
    with pytest.raises(ValueError, match="target/taxon is absent"):
        _replay(replay_inputs, snapshot=replace(snapshot, catalog=(other_target,)))


@pytest.mark.parametrize("mutation", ["schema", "coverage"])
def test_rejects_rehashed_unreviewed_or_wrong_schema_labels(replay_inputs, mutation):
    request = replay_inputs["request"]
    labels = json.loads(request.expected_labels.read_bytes())
    if mutation == "schema":
        labels["schema_version"] = 2
        error = "schema-3"
    else:
        del labels["cases"][0]["expected"]["accepted_annotation_ids"]
        error = "unreviewed exact-scope"
    digest = _replace_artifact(
        replay_inputs, "expected_labels", canonical_json_bytes(labels)
    )
    replay_inputs["receipt"]["expected_labels_sha256"] = digest
    with pytest.raises(ValueError, match=error):
        _replay(replay_inputs)


def test_rejects_scope_different_from_reviewed_labels(replay_inputs):
    replay_inputs["receipt"]["scope_declaration"]["scope_id"] = "changed"
    with pytest.raises(ValueError, match="scope differs"):
        _replay(replay_inputs)


def test_rejects_rehashed_labels_disagreeing_with_executed_classification(
    replay_inputs,
):
    labels = json.loads(replay_inputs["request"].expected_labels.read_bytes())
    labels["cases"][0]["expected"]["iuphar_class"] = "synthetic-wrong-class"
    digest = _replace_artifact(
        replay_inputs, "expected_labels", canonical_json_bytes(labels)
    )
    replay_inputs["receipt"]["expected_labels_sha256"] = digest
    with pytest.raises(ValueError, match="cases do not replay successfully"):
        _replay(replay_inputs)


def test_rejects_positive_review_case_outside_profile_species(replay_inputs):
    with pytest.raises(ValueError, match="not eligible in the pipeline"):
        _replay(replay_inputs, species_taxon_ids=frozenset({"10090"}))


def test_rejects_tampered_stage0_conversion_source(replay_inputs):
    manifest_path = replay_inputs["request"].stage0_manifest
    manifest = json.loads(manifest_path.read_bytes())
    copy = next(
        item
        for item in manifest["copies"]
        if item["source_path"] == "export/raw-source.bin"
    )
    path = manifest_path.parent / copy["copy_path"]
    path.write_bytes(path.read_bytes() + b"tampering")
    with pytest.raises(ValueError, match="Stage-0 source"):
        _replay(replay_inputs)


@pytest.mark.parametrize(
    "name",
    [
        "classification.json",
        "evidence.json",
        "candidates.json",
        "components.json",
        "diagnostics.json",
        "metrics.json",
    ],
)
def test_rejects_each_rehashed_output_that_differs_from_reexecution(
    replay_inputs, name
):
    _, original = acceptance_replay._receipt_artifact(replay_inputs["receipt"], name)
    digest = _replace_artifact(replay_inputs, name, original + b" ")
    replay_inputs["receipt"]["output_sha256"][name] = digest
    with pytest.raises(ValueError, match="output differs from the replayed execution"):
        _replay(replay_inputs)


def test_rejects_rehashed_pipeline_proof_from_another_profile(replay_inputs):
    proof = json.loads(replay_inputs["request"].pipeline_proof.read_bytes())
    proof["profile_sha256"] = "0" * 64
    digest = _replace_artifact(
        replay_inputs, "pipeline_proof", canonical_json_bytes(proof)
    )
    replay_inputs["receipt"]["pipeline_proof_sha256"] = digest
    with pytest.raises(ValueError, match="pipeline proof differs"):
        _replay(replay_inputs)


def test_rejects_rehashed_pipeline_result_different_from_replayed_rows(replay_inputs):
    request = replay_inputs["request"]
    _rewrite_stored_artifact(
        request,
        "classification.json",
        lambda rows: rows[0].update(iuphar_family_name="synthetic-forgery"),
    )
    for kind, path in (
        ("pipeline_proof", request.pipeline_proof),
        ("pipeline_report", request.pipeline_report),
    ):
        digest = _replace_artifact(replay_inputs, kind, path.read_bytes())
        replay_inputs["receipt"][kind + "_sha256"] = digest
    with pytest.raises(ValueError, match="pipeline proof result differs"):
        _replay(replay_inputs)


def test_rejects_rehashed_report_without_pipeline_occurrence(replay_inputs):
    report = json.loads(replay_inputs["request"].pipeline_report.read_bytes())
    report["observations"]["Target Classification"]["verdict"] = "FAIL"
    digest = _replace_artifact(
        replay_inputs, "pipeline_report", canonical_json_bytes(report)
    )
    replay_inputs["receipt"]["pipeline_report_sha256"] = digest
    with pytest.raises(
        ValueError, match="integration proof identity or version mismatch"
    ):
        _replay(replay_inputs)


def test_rejects_wrong_retrieval_and_extended_policy(replay_inputs):
    with pytest.raises(ValueError, match="different snapshot retrieval"):
        _replay(replay_inputs, retrieved_at="wrong-retrieval")
    replay_inputs["receipt"]["matching_policy_version"] = EXTENDED_POLICY_VERSION
    with pytest.raises(ValueError, match="legacy matching policy"):
        _replay(replay_inputs)
