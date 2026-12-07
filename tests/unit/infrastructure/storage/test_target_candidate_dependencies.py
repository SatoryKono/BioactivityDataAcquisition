"""Synthetic typed closure checks for experimental IUPHAR candidates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
from bioetl.infrastructure.storage.target_migration_dependencies import (
    collect_target_candidate_dependencies,
    collect_target_profile_runtime_files,
)

pytestmark = pytest.mark.unit


def test_candidate_closure_and_tampering(tmp_path: Path) -> None:
    def write(name: str, content: bytes) -> dict[str, str]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return {"path": name, "sha256": hashlib.sha256(content).hexdigest()}

    def document(name: str, value: dict) -> dict[str, str]:
        return write(name, json.dumps(value).encode())

    target = write("targets.json", b"targets")
    audit = write("audit.json", b"audit")
    raw = write("raw.csv", b"raw")
    evidence = write("evidence.txt", b"evidence")
    acquisition = document(
        "acquisition.json",
        {
            "artifact": "bioetl_iuphar_acquisition",
            "schema_version": 1,
            "raw_artifacts": {"raw": raw},
        },
    )
    review = document(
        "review.json",
        {
            "artifact": "bioetl_iuphar_scope_review",
            "schema_version": 1,
            "evidence_references": [evidence],
        },
    )
    coverage = document(
        "coverage.json",
        {"artifact": "bioetl_iuphar_coverage", "schema_version": 1, "review": review},
    )
    base = document(
        "base.json",
        {
            "artifact": "bioetl_iuphar_snapshot",
            "schema_version": 2,
            "targets": target,
            "projection_audit": audit,
            "acquisition": acquisition,
            "coverage": coverage,
        },
    )
    reviewed = write("reviewed.json", b"reviewed")
    policy = write("policy.json", b"policy")
    sources = {
        name: write(name, name.encode())
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    snapshot = document(
        "snapshot.json",
        {
            "artifact": "bioetl_iuphar_extended_snapshot_candidate",
            "schema_version": 1,
            "format": "gtopdb_extended_candidate_v1",
            "base_snapshot": base,
            "reviewed_inputs": reviewed,
            "admission_policy": policy,
            "supplemental_csvs": sources,
            "normalization_sha256": "0" * 64,
        },
    )
    profile = document(
        "profile.json",
        {
            "artifact": "bioetl_iuphar_extended_candidate_profile",
            "schema_version": 1,
            "snapshot": snapshot,
            "acceptance": None,
        },
    )
    kwargs = {
        "workspace": tmp_path,
        "profile": tmp_path / "profile.json",
        "profile_sha256": profile["sha256"],
    }
    result = collect_target_candidate_dependencies(**kwargs)
    assert set(result) == {
        p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()
    }
    (tmp_path / "policy.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest mismatch"):
        collect_target_candidate_dependencies(**kwargs)


@pytest.mark.parametrize(
    "bad_path", ["../outside", "/outside", "https://example.com/a"]
)
def test_candidate_rejects_escaping_reference(tmp_path: Path, bad_path: str) -> None:
    raw = json.dumps(
        {
            "artifact": "bioetl_iuphar_extended_candidate_profile",
            "schema_version": 1,
            "snapshot": {"path": bad_path, "sha256": "0" * 64},
            "acceptance": None,
        }
    ).encode()
    profile = tmp_path / "profile.json"
    profile.write_bytes(raw)
    with pytest.raises(ValueError):
        collect_target_candidate_dependencies(
            workspace=tmp_path,
            profile=profile,
            profile_sha256=hashlib.sha256(raw).hexdigest(),
        )


@pytest.mark.parametrize("version", ["v3", "v3.1"])
def test_gold_runtime_dependencies_admit_the_archived_profile(
    tmp_path: Path, version: str
) -> None:
    root = Path(__file__).resolve().parents[4]
    profile = (
        root / f"configs/reference/iuphar/2026.3.1/profile-gold-family-{version}.json"
    )
    payload = profile.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    registry = json.loads(payload)["gold_family_approvals"]

    def copy_file(name: str, data: bytes) -> None:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    files = collect_target_profile_runtime_files(profile, digest, on_file=copy_file)
    assert files[registry["path"]] == registry["sha256"]
    archived = load_profile(tmp_path / profile.name, digest, require_acceptance=True)
    assert archived.reference_pins["gold_family_approvals"] == registry["sha256"]
