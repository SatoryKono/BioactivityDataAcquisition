"""Smoke checks for the offline IUPHAR acceptance CLI entrypoint."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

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
    tmp_path,
) -> None:
    matching_policy = "rf002-uniprot-roles-2026-11-23"
    overlay = b'{"fixture": true}'
    (tmp_path / "overlay.json").write_bytes(overlay)
    profile_bytes = json.dumps(
        {
            "extended_reference": {
                "path": "overlay.json",
                "sha256": hashlib.sha256(overlay).hexdigest(),
            }
        }
    ).encode()
    (tmp_path / "profile.json").write_bytes(profile_bytes)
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
            str(tmp_path / "profile.json"),
            "--profile-sha256",
            hashlib.sha256(profile_bytes).hexdigest(),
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
    assert requests[0].extended_reference_bytes == overlay
    assert requests[0].shadow_profile_bytes == profile_bytes


def test_iuphar_target_acceptance_rejects_overlay_outside_pinned_bundle(tmp_path):
    from tests.helpers.iuphar_snapshot import write_fixture_json
    from tests.unit.infrastructure.adapters.iuphar.test_exact_scope_bundle import (
        _fixture,
    )

    root, bundle, profile, _ = _fixture(tmp_path)
    review = json.loads((root / "extended-review.json").read_bytes())
    overlay = {
        "artifact": "bioetl_iuphar_exact_scope_reference",
        "schema_version": 1,
        "snapshot_id": bundle["snapshot_id"],
        "dictionary_version": bundle["dictionary_version"],
        "memberships": review["memberships"],
        "type_assertions": review["type_assertions"],
        "family_names": bundle["family_names"],
        "limits": {"max_records": 99, "max_candidates": 10},
    }
    legacy = json.loads((root / "profile.json").read_bytes())
    legacy["reference_bundle"] = profile["reference_bundle"]
    legacy["extended_reference"] = {
        "path": "overlay.json",
        "sha256": write_fixture_json(root / "overlay.json", overlay),
    }
    profile_path = root / "shadow.json"
    digest = write_fixture_json(profile_path, legacy)
    with pytest.raises(ValueError, match="differs from the source-verified bundle"):
        main(
            [
                "--profile",
                str(profile_path),
                "--profile-sha256",
                digest,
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
                str(root / "unwritten"),
            ]
        )
    assert not (root / "unwritten").exists()
