"""Synthetic offline extended candidate contracts, not biological approval."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import load_extended_candidate, load_profile
from bioetl.infrastructure.adapters.iuphar._manifest import sha256
from bioetl.infrastructure.adapters.iuphar.snapshot_candidate import (
    normalization_fingerprint,
)
from bioetl.infrastructure.adapters.iuphar.snapshot_evidence import load_source_evidence
from bioetl.infrastructure.adapters.iuphar.snapshot_payload import (
    compile_extended_snapshot_bundle,
    publish_extended_snapshot_bundle,
    verify_extended_snapshot_bundle,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    FAMILY_HEADER,
    TARGET_HEADER,
)
from iuphar_target_class.stage0.io import canonical_json_bytes
from tests.helpers.iuphar_snapshot import synthetic_snapshot_sources

pytestmark = pytest.mark.unit


@pytest.fixture
def candidate_inputs(tmp_path):
    a, ah, c, ch = synthetic_snapshot_sources(tmp_path / "inputs")
    evidence = load_source_evidence(a, ah, c, ch)
    sources = {
        "_IUPHAR_target.csv": (",".join(TARGET_HEADER) + "\n").encode(),
        "_IUPHAR_family.csv": (",".join(FAMILY_HEADER) + "\n").encode(),
    }
    limits = {"max_records": 20, "max_candidates": 20}
    review = canonical_json_bytes(
        {
            "artifact": "bioetl_iuphar_reviewed_inputs",
            "schema_version": 2,
            "source_sha256": {name: sha256(raw) for name, raw in sources.items()},
            "limits": limits,
            "identity_edges": [],
            "memberships": [],
            "family_graph": [],
            "type_assertions": [],
            "coverage": [],
            "ledger": [],
        }
    )
    policy = canonical_json_bytes(
        {
            "schema": "bioetl_iuphar_admission_policy",
            "schema_version": 1,
            "reviewer": "synthetic reviewer",
            "limits": limits,
            "methods": [
                {
                    "name": "synthetic",
                    "scopes": ["test"],
                    "max_error": 0.1,
                    "confidence": 0.95,
                    "min_support": 1,
                    "statistical_method": "fixture",
                }
            ],
        }
    )
    return evidence, {
        "reviewed_inputs": review,
        "admission_policy": policy,
        "supplemental_csvs": sources,
        "normalization_sha256": normalization_fingerprint(),
    }


def test_fingerprint_is_computed_and_rejects_mismatch(
    candidate_inputs, tmp_path, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import snapshot_candidate

    evidence, kwargs = candidate_inputs
    expected = kwargs.pop("normalization_sha256")
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    assert json.loads(bundle.files["snapshot.json"])["normalization_sha256"] == expected
    with pytest.raises(ValueError, match="normalization fingerprint"):
        compile_extended_snapshot_bundle(
            evidence, **kwargs, normalization_sha256="a" * 64
        )
    root = tmp_path / "candidate"
    publish_extended_snapshot_bundle(bundle, root)
    monkeypatch.setattr(
        snapshot_candidate, "normalization_fingerprint", lambda: "b" * 64
    )
    with pytest.raises(ValueError, match="normalization fingerprint"):
        verify_extended_snapshot_bundle(root, bundle.profile_sha256)


def test_fingerprint_binds_normalization_source(monkeypatch):
    from bioetl.infrastructure.adapters.iuphar import snapshot_candidate

    loader = snapshot_candidate.normalization.__spec__.loader
    original = loader.get_source
    expected = normalization_fingerprint()
    monkeypatch.setattr(
        loader, "get_source", lambda name: original(name) + "\n# changed"
    )
    assert normalization_fingerprint() != expected
    monkeypatch.setattr(loader, "get_source", lambda name: None)
    with pytest.raises(ValueError, match="source unavailable"):
        normalization_fingerprint()


@pytest.mark.parametrize(
    "module_name", ["identifier_normalization", "identity_channels"]
)
def test_fingerprint_binds_extended_normalization_modules(monkeypatch, module_name):
    from bioetl.infrastructure.adapters.iuphar import snapshot_candidate

    module = getattr(snapshot_candidate, module_name)
    loader = module.__spec__.loader
    original = loader.get_source
    expected = normalization_fingerprint()
    monkeypatch.setattr(
        loader, "get_source", lambda name: original(name) + "\n# changed"
    )
    assert normalization_fingerprint() != expected


def test_candidate_roundtrip_and_tampering(candidate_inputs, tmp_path):
    evidence, kwargs = candidate_inputs
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    assert bundle == compile_extended_snapshot_bundle(evidence, **kwargs)
    assert json.loads(bundle.files["profile.json"])["acceptance"] is None
    root = tmp_path / "published"
    publish_extended_snapshot_bundle(bundle, root)
    assert verify_extended_snapshot_bundle(root, bundle.profile_sha256) == bundle
    candidate = load_extended_candidate(root / "profile.json", bundle.profile_sha256)
    assert candidate.profile_sha256 == bundle.profile_sha256
    assert candidate.reference_catalog.identity_edges == ()
    assert candidate.admission_policy.methods[0].name == "synthetic"
    from bioetl.infrastructure.storage.target_migration_dependencies import (
        collect_target_candidate_dependencies,
    )

    dependencies = collect_target_candidate_dependencies(
        workspace=tmp_path,
        profile=root / "profile.json",
        profile_sha256=bundle.profile_sha256,
    )
    assert {name.removeprefix("published/") for name in dependencies} == set(
        bundle.files
    )
    with pytest.raises(ValueError, match="schema"):
        load_profile(root / "profile.json", bundle.profile_sha256)
    with pytest.raises(ValueError, match="schema"):
        load_profile(
            root / "profile.json", bundle.profile_sha256, require_acceptance=False
        )
    with pytest.raises(FileExistsError):
        publish_extended_snapshot_bundle(bundle, root)
    (root / "sources/reviewed/_IUPHAR_target.csv").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        verify_extended_snapshot_bundle(root, bundle.profile_sha256)


def test_failed_publication_leaves_no_visible_candidate(
    candidate_inputs, tmp_path, monkeypatch
):
    from bioetl.infrastructure.adapters.iuphar import snapshot_candidate

    evidence, kwargs = candidate_inputs
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    root = tmp_path / "published"

    def fail_publish(staging, output):
        assert staging.is_dir()
        assert not output.exists()
        raise OSError("injected publication failure")

    monkeypatch.setattr(snapshot_candidate, "_publish_directory", fail_publish)
    with pytest.raises(OSError, match="injected publication failure"):
        publish_extended_snapshot_bundle(bundle, root)
    assert not root.exists()
    assert not list(tmp_path.glob(".iuphar-candidate-*"))


@pytest.mark.parametrize(
    "change", ["traversal", "hash", "policy", "fingerprint", "format"]
)
def test_candidate_rejects_bad_inputs(candidate_inputs, change):
    evidence, kwargs = candidate_inputs
    if change == "traversal":
        kwargs["supplemental_csvs"] = {"../outside.csv": b"bad"}
    elif change == "hash":
        kwargs["supplemental_csvs"] = {
            **kwargs["supplemental_csvs"],
            "_IUPHAR_target.csv": b"bad",
        }
    elif change == "policy":
        policy = json.loads(kwargs["admission_policy"])
        policy["reviewer"] = ""
        kwargs["admission_policy"] = canonical_json_bytes(policy)
    elif change == "fingerprint":
        kwargs["normalization_sha256"] = "invalid"
    else:
        review = json.loads(kwargs["reviewed_inputs"])
        review["schema_version"] = 3
        kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    with pytest.raises(ValueError):
        compile_extended_snapshot_bundle(evidence, **kwargs)


def test_draft_policy_cannot_promote_unapproved_coverage(candidate_inputs):
    evidence, kwargs = candidate_inputs
    policy = json.loads(kwargs["admission_policy"])
    policy.update(status="DRAFT", reviewer=None)
    kwargs["admission_policy"] = canonical_json_bytes(policy)
    review = json.loads(kwargs["reviewed_inputs"])
    source = "_IUPHAR_target.csv"
    review["coverage"] = [
        {
            "scope": {
                "namespace": "symbol",
                "field": "gene",
                "taxon": "9606",
                "entity": "target",
                "component": None,
            },
            "complete": True,
            "provenance": {
                "source": source,
                "source_hash": sha256(kwargs["supplemental_csvs"][source]),
                "source_row": "1",
                "origin_group": "draft",
                "decision_ref": "draft",
            },
        }
    ]
    kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    with pytest.raises(ValueError, match="draft policy"):
        compile_extended_snapshot_bundle(evidence, **kwargs)


def test_repo_draft_builds_without_admitting_review_queue(candidate_inputs, tmp_path):
    evidence, kwargs = candidate_inputs
    root = Path("configs/reference/iuphar")
    draft = root / "extended-v1"
    sources = root / "2026.3.1/sources/reviewed"
    kwargs["reviewed_inputs"] = (draft / "reviewed-inputs.json").read_bytes()
    kwargs["admission_policy"] = (draft / "admission-policy.json").read_bytes()
    kwargs["supplemental_csvs"] = {
        name: (sources / name).read_bytes()
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    output = tmp_path / "draft"
    publish_extended_snapshot_bundle(bundle, output)
    loaded = load_extended_candidate(output / "profile.json", bundle.profile_sha256)
    assert loaded.admission_policy.status == "DRAFT"
    assert loaded.admission_policy.reviewer is None
    assert not loaded.reference_catalog.identity_edges
    assert not loaded.reference_catalog.coverage
    with pytest.raises(ValueError):
        load_profile(output / "profile.json", bundle.profile_sha256)


def test_reload_rejects_tampered_closure(candidate_inputs, tmp_path):
    evidence, kwargs = candidate_inputs
    bundle = compile_extended_snapshot_bundle(evidence, **kwargs)
    for index, name in enumerate(sorted(bundle.files)):
        root = tmp_path / str(index)
        publish_extended_snapshot_bundle(bundle, root)
        (root / name).write_bytes(b"tampered")
        with pytest.raises((ValueError, UnicodeDecodeError)):
            verify_extended_snapshot_bundle(root, bundle.profile_sha256)
        with pytest.raises((ValueError, UnicodeDecodeError)):
            load_extended_candidate(root / "profile.json", bundle.profile_sha256)


def test_review_source_names_reject_traversal(candidate_inputs):
    evidence, kwargs = candidate_inputs
    review = json.loads(kwargs["reviewed_inputs"])
    review["source_sha256"]["../escape.csv"] = "a" * 64
    kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    with pytest.raises(ValueError):
        compile_extended_snapshot_bundle(evidence, **kwargs)


@pytest.mark.parametrize("defect", ["schema", "digest", "unknown_source"])
def test_raw_acquisition_review_requires_bound_schema3_source(candidate_inputs, defect):
    evidence, kwargs = candidate_inputs
    review = json.loads(kwargs["reviewed_inputs"])
    review.update(schema_version=3, family_definitions=[], type_pairs=[])
    review["source_sha256"]["acquisition:targets_csv"] = sha256(
        evidence.raw_artifacts["targets_csv"]
    )
    if defect == "schema":
        review["schema_version"] = 2
    elif defect == "digest":
        review["source_sha256"]["acquisition:targets_csv"] = "a" * 64
    else:
        review["source_sha256"]["acquisition:unknown"] = "a" * 64
    kwargs["reviewed_inputs"] = canonical_json_bytes(review)
    with pytest.raises(ValueError):
        compile_extended_snapshot_bundle(evidence, **kwargs)


@pytest.mark.parametrize("raw_source", [False, True])
def test_cli_extended_candidate(candidate_inputs, tmp_path, raw_source):
    from scripts.engineering.qa.iuphar_snapshot_build import main

    evidence, kwargs = candidate_inputs
    if raw_source:
        doc = json.loads(kwargs["reviewed_inputs"])
        doc.update(schema_version=3, family_definitions=[], type_pairs=[])
        doc["source_sha256"]["acquisition:targets_csv"] = sha256(
            evidence.raw_artifacts["targets_csv"]
        )
        kwargs["reviewed_inputs"] = canonical_json_bytes(doc)
    inputs = tmp_path / "inputs"
    review = inputs / "reviewed.json"
    policy = inputs / "policy.json"
    review.write_bytes(kwargs["reviewed_inputs"])
    policy.write_bytes(kwargs["admission_policy"])
    for name, raw in kwargs["supplemental_csvs"].items():
        (inputs / name).write_bytes(raw)
    output = tmp_path / "cli-output"
    assert (
        main(
            [
                "--extended-candidate",
                "--acquisition",
                str(inputs / "acquisition.json"),
                "--acquisition-sha256",
                evidence.acquisition_sha256,
                "--coverage",
                str(inputs / "coverage.json"),
                "--coverage-sha256",
                evidence.coverage_sha256,
                "--output-dir",
                str(output),
                "--reviewed-inputs",
                str(review),
                "--reviewed-inputs-sha256",
                sha256(review.read_bytes()),
                "--supplemental-csv-dir",
                str(inputs),
                "--admission-policy",
                str(policy),
                "--admission-policy-sha256",
                sha256(policy.read_bytes()),
                "--normalization-sha256",
                kwargs["normalization_sha256"],
            ]
        )
        == 0
    )
    verify_extended_snapshot_bundle(
        output, sha256((output / "profile.json").read_bytes())
    )
    if raw_source:
        profile_sha256 = sha256((output / "profile.json").read_bytes())
        load_extended_candidate(output / "profile.json", profile_sha256)
        (output / "sources/acquisition/official-fixture.csv").write_bytes(b"tampered")
        with pytest.raises(ValueError, match="digest mismatch"):
            load_extended_candidate(output / "profile.json", profile_sha256)
