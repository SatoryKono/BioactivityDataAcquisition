"""Smoke checks for the offline IUPHAR acceptance CLI entrypoint."""

from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

import pytest

from scripts.engineering.qa import iuphar_target_acceptance
from scripts.engineering.qa.iuphar_target_acceptance import main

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
    assert main(_candidate_args()) == 0
    request = captured["request"]
    assert request.snapshot_manifest_sha256 == candidate.snapshot_sha256
    assert request.extended_reference is reference
    assert request.require_extended_reference is True
    assert request.species_taxon_ids == base.species_taxon_ids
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
