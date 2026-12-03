"""Smoke checks for the offline IUPHAR acceptance CLI entrypoint."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from iuphar_target_class.identifier_roles import EXTENDED_POLICY_CAPABILITIES
from iuphar_target_class.integration_acceptance import (
    QualificationPlanBinding,
    run_integration_acceptance,
)
from iuphar_target_class.stage0.io import canonical_json_bytes, sha256_file
from scripts.engineering.qa import iuphar_target_acceptance
from scripts.engineering.qa.iuphar_target_acceptance import main
from tests.unit.infrastructure.adapters.iuphar.test_extended_snapshot_candidate import (
    candidate_inputs as candidate_inputs,
)
from tests.unit.iuphar_target_class.test_extended_qualification import _synthetic
from tests.unit.iuphar_target_class.test_integration_acceptance import (
    acceptance_inputs as acceptance_inputs,
    production_v33_profile as production_v33_profile,
    production_v33_request as production_v33_request,
    _stored_proof,
)
from tests.unit.iuphar_target_class.test_reference_coverage_v2 import (
    reference_inputs as reference_inputs,
)

pytestmark = pytest.mark.unit


def test_iuphar_target_acceptance_help_imports_load_profile() -> None:
    with pytest.raises(SystemExit) as exited:
        main(["--help"])
    assert exited.value.code == 0


def test_iuphar_target_acceptance_forwards_matching_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matching_policy = "rf002-uniprot-roles-2026-11-23"
    extended_reference = object()
    profile = SimpleNamespace(
        snapshot=SimpleNamespace(
            snapshot=SimpleNamespace(snapshot_id="test-snapshot"),
            completeness=SimpleNamespace(publishable=True),
            retrieved_at="2026-11-23T00:00:00Z",
            snapshot_manifest_sha256="a" * 64,
            species_taxon_ids=frozenset({"9606"}),
        ),
        normalization_version="bioetl-iuphar-input-v1",
        rules_version="local-rules-2026.11.23",
        classification_schema_version="3.1.0",
        matching_policy_version=matching_policy,
        extended_reference=extended_reference,
    )
    requests = []

    def capture_request(request, **_kwargs):
        requests.append(request)
        return {"status": "PASS"}

    monkeypatch.setattr(
        iuphar_target_acceptance, "load_profile", lambda *_a, **_kw: profile
    )
    monkeypatch.setattr(
        iuphar_target_acceptance, "run_integration_acceptance", capture_request
    )
    monkeypatch.setattr(
        iuphar_target_acceptance, "publish_acceptance_reports", lambda *_a, **_kw: None
    )

    result = main(
        [
            "--profile",
            "profile.json",
            "--profile-sha256",
            "a" * 64,
            "--stage0-manifest",
            "stage0.json",
            "--expected-labels",
            "labels.json",
            "--expected-labels-sha256",
            "b" * 64,
            "--run-id",
            "test-run",
            "--run-started-at",
            "2026-11-23T00:00:00Z",
            "--output-dir",
            "unwritten",
        ]
    )

    assert result == 0
    assert len(requests) == 1
    assert requests[0].provenance.matching_policy_version == matching_policy
    assert requests[0].extended_reference is extended_reference
    assert requests[0].profile_reference is None


def _candidate_args() -> list[str]:
    return [
        "--candidate",
        "--profile",
        "profile.json",
        "--profile-sha256",
        "a" * 64,
        "--stage0-manifest",
        "stage0.json",
        "--expected-labels",
        "labels.json",
        "--expected-labels-sha256",
        "b" * 64,
        "--run-id",
        "run",
        "--run-started-at",
        "2026-11-23T00:00:00Z",
        "--output-dir",
        "unwritten",
    ]


def test_candidate_qualification_pins_verified_inputs(monkeypatch, capsys):
    reference = object()
    snapshot = SimpleNamespace(snapshot_id="extended")
    base = SimpleNamespace(
        completeness=SimpleNamespace(publishable=True),
        retrieved_at="2026-11-22T00:00:00Z",
        species_taxon_ids=frozenset({"9606"}),
    )
    candidate = SimpleNamespace(
        base=base,
        snapshot=snapshot,
        snapshot_sha256="c" * 64,
        profile_sha256="a" * 64,
        to_exact_scope_reference=lambda: reference,
    )
    captured = {}

    def load(path, digest):
        assert (path, digest) == (Path("profile.json"), "a" * 64)
        return candidate

    def run(request, **kwargs):
        captured.update(request=request, **kwargs)
        return {"status": "PASS"}

    def publish(*args, **kwargs):
        captured["published"] = kwargs

    monkeypatch.setattr(iuphar_target_acceptance, "load_extended_candidate", load)
    monkeypatch.setattr(iuphar_target_acceptance, "run_integration_acceptance", run)
    monkeypatch.setattr(iuphar_target_acceptance, "publish_acceptance_reports", publish)
    assert (
        main(
            [
                *_candidate_args(),
                "--qualification-plan",
                "plan.json",
                "--qualification-plan-sha256",
                "d" * 64,
                "--qualification-policy",
                "policy.json",
                "--qualification-policy-sha256",
                "e" * 64,
            ]
        )
        == 0
    )
    request = captured["request"]
    assert request.snapshot_manifest_sha256 == candidate.snapshot_sha256
    assert request.extended_reference is reference
    assert request.require_extended_reference is True
    assert request.profile_reference is None
    assert request.species_taxon_ids == base.species_taxon_ids
    assert request.qualification_plan == QualificationPlanBinding(
        Path("plan.json"), "d" * 64, Path("policy.json"), "e" * 64
    )
    assert captured["snapshot"] is snapshot
    assert captured["published"]["profile_sha256"] == candidate.profile_sha256
    provenance = request.provenance
    assert (
        provenance.normalization_version,
        provenance.rules_version,
        provenance.schema_version,
        provenance.matching_policy_version,
    ) == (iuphar_target_acceptance.EXTENDED_PROFILE_VERSIONS)
    assert provenance.snapshot_id == "extended"
    assert "not admission" in capsys.readouterr().out


def test_qualification_cli_requires_every_pin_before_loading_profile(monkeypatch):
    monkeypatch.setattr(
        iuphar_target_acceptance,
        "load_extended_candidate",
        lambda *_: pytest.fail("partial diagnostics must fail before profile loading"),
    )
    with pytest.raises(SystemExit) as exited:
        main([*_candidate_args(), "--qualification-plan", "plan.json"])
    assert exited.value.code == 2


def test_v33_cli_uses_real_pinned_profile_and_keeps_unexecuted_checks_blocked(
    tmp_path, production_v33_request
):
    request, _, profile = production_v33_request
    binding = request.profile_reference
    output = tmp_path / "cli-result"
    result = main(
        [
            "--profile",
            str(binding.profile_path),
            "--profile-sha256",
            binding.profile_sha256,
            "--stage0-manifest",
            str(request.stage0_manifest),
            "--expected-labels",
            str(request.expected_labels),
            "--expected-labels-sha256",
            request.expected_labels_sha256,
            "--pipeline-proof",
            str(request.pipeline_proof),
            "--pipeline-report",
            str(request.pipeline_report),
            "--run-id",
            request.run_id,
            "--run-started-at",
            request.provenance.run_started_at,
            "--output-dir",
            str(output),
        ]
    )
    receipt = json.loads((output / "acceptance.json").read_bytes())
    assert result == 2
    assert receipt["status"] == "BLOCKED_INPUT"
    assert (
        receipt["snapshot_manifest_sha256"] == profile.snapshot.snapshot_manifest_sha256
    )
    assert (
        receipt["reference_bundle_sha256"] == profile.reference_pins["reference_bundle"]
    )
    assert receipt["checks"]["extended_reference"] == "PASS"
    assert receipt["checks"]["coverage_exclusions"] == "NOT_RUN"
    assert receipt["checks"]["method_specific_scope"] == "NOT_RUN"
    assert "capabilities" not in receipt


def test_profile_verifier_rejects_a_loaded_profile_without_extended_reference(
    monkeypatch,
):
    calls = []

    def load(path, digest, *, require_acceptance):
        calls.append((path, digest, require_acceptance))
        return SimpleNamespace(extended_reference=None)

    monkeypatch.setattr(iuphar_target_acceptance, "load_profile", load)
    path = Path("shadow-profile.json")
    with pytest.raises(ValueError, match="no verified extended reference"):
        iuphar_target_acceptance._verify_profile_reference(path, "a" * 64)
    assert calls == [(path, "a" * 64, False)]


@pytest.mark.parametrize("tamper", [False, True])
def test_v33_producer_reverifies_pinned_bytes_before_publication(
    tmp_path, production_v33_request, reference_inputs, tamper
):
    """All reviewed inputs here are synthetic and cannot establish qualification."""
    request, snapshot, _ = production_v33_request
    cohort, _, spec = reference_inputs
    spec.update(
        schema_version=3,
        snapshot_manifest_sha256=request.snapshot_manifest_sha256,
        normalization_version=request.provenance.normalization_version,
        rules_version=request.provenance.rules_version,
        classification_schema_version=request.provenance.schema_version,
        matching_policy_version=request.provenance.matching_policy_version,
    )
    # The synthetic official export is family-only, unlike the legacy fixture.
    matrix = spec["reference_matrix"]
    matrix["direct_family"], matrix["direct_type"] = (
        matrix["direct_type"],
        matrix["direct_family"],
    )
    spec["cases"][0]["categories"] = ["direct_family"]
    spec["cases"][0]["expected"].update(
        iuphar_annotation_status="partial",
        iuphar_family_name=None,
        iuphar_family_id=None,
        iuphar_type_name=None,
        iuphar_type_index=None,
        family_scope=None,
        type_scope=None,
        accepted_annotation_ids=[],
        match_methods=["uniprot_xref"],
    )
    diagnostic = _synthetic(tmp_path, support=1)
    diagnostic.policy["methods"] = diagnostic.policy["methods"][:1]
    diagnostic.plan["strata"] = diagnostic.plan["strata"][:1]
    diagnostic.plan["strata"][0]["capabilities"] = sorted(EXTENDED_POLICY_CAPABILITIES)
    diagnostic.plan["cases"] = diagnostic.plan["cases"][:1]
    diagnostic.plan["cases"][0]["case_id"] = cohort.rows[0].input_row_id
    diagnostic.plan["cases"][0]["expected"] = spec["cases"][0]["expected"]
    diagnostic.plan["universe_case_ids"] = [cohort.rows[0].input_row_id]
    diagnostic.plan["exclusions"] = []
    diagnostic.plan["snapshot_id"] = snapshot.snapshot_id
    diagnostic.plan["snapshot_manifest_sha256"] = request.snapshot_manifest_sha256
    diagnostic.plan["stage0_manifest_sha256"] = cohort.manifest_sha256
    prepared = diagnostic.prepare()
    labels = tmp_path / "v33-labels.json"
    labels.write_bytes(canonical_json_bytes(spec))
    binding = request.profile_reference
    proof = _stored_proof(
        tmp_path / "v33-store",
        snapshot,
        request.provenance,
        row_id=cohort.rows[0].input_row_id,
        rows=cohort.rows,
        snapshot_sha256=request.snapshot_manifest_sha256,
        profile_sha256=binding.profile_sha256,
        extended_reference=request.extended_reference,
    )
    proof_document = json.loads(proof.read_bytes())
    report = json.loads(request.pipeline_report.read_bytes())
    facts = report["observations"]["Target Classification"]["facts"]
    for name in (
        "run_id",
        "mode",
        "snapshot_manifest_sha256",
        "profile_sha256",
        "normalization_version",
        "rules_version",
        "classification_schema_version",
        "matching_policy_version",
        "row_count",
    ):
        facts[name] = proof_document[name]
    facts.update(
        evidence_manifest_uri=proof.as_uri(),
        evidence_manifest_sha256=sha256_file(proof),
    )
    report_path = tmp_path / "v33-report.json"
    report_path.write_bytes(canonical_json_bytes(report))
    calls = []

    def verify(path, digest):
        calls.append((path, digest))
        if tamper and len(calls) == 2:
            reference_path = path.parent / "reference.json"
            reference_path.write_bytes(reference_path.read_bytes() + b" ")
        return iuphar_target_acceptance._verify_profile_reference(path, digest)

    request = replace(
        request,
        stage0_manifest=tmp_path / "stage0/manifest.json",
        expected_labels=labels,
        expected_labels_sha256=sha256_file(labels),
        pipeline_proof=proof,
        pipeline_report=report_path,
        profile_reference=replace(binding, verifier=verify),
        qualification_plan=QualificationPlanBinding(
            prepared.plan_path,
            prepared.plan_sha256,
            prepared.policy_path,
            prepared.policy_sha256,
        ),
    )
    receipt = run_integration_acceptance(
        request, snapshot=snapshot, output_dir=tmp_path / "v33-result"
    )
    assert len(calls) == 2, receipt
    assert receipt["status"] == "BLOCKED_INPUT"
    assert receipt["checks"]["coverage_exclusions"] == "NOT_RUN"
    assert receipt["checks"]["method_specific_scope"] == "NOT_RUN"
    assert "capabilities" not in receipt
    measured = receipt["qualification_diagnostics"]
    assert measured["scope"] == "statistical_diagnostic_not_admission"
    assert measured["strata"][0]["errors"] == 0
    assert measured["strata"][0]["denominator"] == 1
    assert measured["statistical_checks_passed"] is False
    assert measured["production_admission"] is False
    if tamper:
        assert "digest" in receipt["reason"].lower()
        assert receipt["checks"]["pipeline_integration"] == "NOT_RUN"
    else:
        assert receipt["checks"]["pipeline_integration"] == "PASS"
        assert "not executed" in receipt["reason"]


def test_candidate_draft_fails_before_acceptance(monkeypatch):
    def reject():
        raise ValueError("exact-scope qualification requires reviewed schema 3")

    monkeypatch.setattr(
        iuphar_target_acceptance,
        "load_extended_candidate",
        lambda *_: SimpleNamespace(to_exact_scope_reference=reject),
    )
    monkeypatch.setattr(
        iuphar_target_acceptance,
        "run_integration_acceptance",
        lambda *_a, **_kw: pytest.fail("must not run acceptance"),
    )
    with pytest.raises(SystemExit) as exited:
        main(_candidate_args())
    assert exited.value.code == 2
