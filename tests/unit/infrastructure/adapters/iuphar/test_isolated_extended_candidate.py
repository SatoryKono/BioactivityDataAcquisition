"""Isolation and source verification for unreviewed EX-007 candidates."""

from __future__ import annotations

import csv
import hashlib
import json

import pytest

from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar._extended_candidate import (
    load_isolated_extended_candidate,
)
from bioetl.infrastructure.adapters.iuphar._extended_qualification import (
    load_isolated_extended_qualification,
)
from iuphar_target_class.reference_catalog import Limits, Scope
from scripts.ops.generate_iuphar_extended_candidate import HEADERS, build, encoded


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def candidate(tmp_path):
    root = tmp_path / "extended-v1"
    source = tmp_path / "2026.3.1" / "sources" / "reviewed"
    root.mkdir()
    source.mkdir(parents=True)
    for name, headers in HEADERS.items():
        with (source / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=headers)
            writer.writeheader()
            writer.writerow(
                {
                    "family_id": "01",
                    "target_id": "3",
                    "Type_name": "Type",
                    "type_index": "x",
                }
            )
    snapshot, profile = build(source)
    (root / "snapshot.json").write_bytes(encoded(snapshot))
    path = root / "candidate-profile.json"
    path.write_bytes(encoded(profile))
    return path, source


def _load(path, usage="isolated_qualification"):
    return load_isolated_extended_candidate(
        path, _digest(path.read_bytes()), usage=usage
    )


def test_candidate_verifies_and_cannot_be_loaded_as_production(candidate):
    path, _ = candidate
    loaded = _load(path)
    assert loaded.snapshot_bytes == (path.parent / "snapshot.json").read_bytes()
    with pytest.raises(ValueError, match="unsupported IUPHAR artifact schema"):
        load_profile(path, _digest(path.read_bytes()))
    with pytest.raises(ValueError, match="isolated_qualification"):
        _load(path, usage="production")


def test_qualification_preserves_unreviewed_scope_and_provenance(candidate):
    path, _ = candidate
    result = load_isolated_extended_qualification(
        path,
        _digest(path.read_bytes()),
        usage="isolated_qualification",
        limits=Limits(max_records=100, max_candidates=10),
    )
    catalog = result.reference.catalog
    assert result.snapshot.reference_catalog is catalog
    assert result.snapshot.accepted_reference is result.reference
    assert result.snapshot.complete is False
    assert result.snapshot.admission_complete is False
    assert result.snapshot.official_species == frozenset()
    assert result.snapshot.catalog == ()
    assert catalog.type_assertions == catalog.identity_edges == catalog.coverage == ()
    assert catalog.memberships and all(row.taxon is None for row in catalog.memberships)
    assert all(
        row.provenance.decision_ref.startswith("unreviewed:")
        for row in catalog.memberships
    )
    assert all(row.provenance.source_row == "2" for row in catalog.memberships)
    assert (
        json.loads(result.candidate.snapshot_bytes)["type_ledger"][0]["status"]
        == "unresolved"
    )
    assert (
        catalog.search(Scope("gene", "symbol", "9606", "target"), "X").status
        == "unknown"
    )


def test_qualification_requires_explicit_isolation(candidate):
    path, _ = candidate
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_isolated_extended_qualification(
            path,
            _digest(path.read_bytes()),
            usage="production",
            limits=Limits(max_records=100, max_candidates=10),
        )


def test_source_tampering_rejected(candidate):
    path, source = candidate
    (source / "_IUPHAR_target.csv").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="digest mismatch"):
        _load(path)


def test_rehashed_snapshot_tampering_still_rejected(candidate):
    path, _ = candidate
    snapshot_path = path.parent / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    snapshot["type_ledger"][0]["type"] = "invented"
    snapshot_path.write_bytes(encoded(snapshot))
    profile = json.loads(path.read_bytes())
    profile["snapshot"]["sha256"] = _digest(snapshot_path.read_bytes())
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError, match="deterministic CSV rebuild"):
        _load(path)


@pytest.mark.parametrize(
    "field,value",
    [("acceptance", {}), ("curator_reviewed", True), ("schema_version", 3)],
)
def test_invalid_profile_rejected(candidate, field, value):
    path, _ = candidate
    profile = json.loads(path.read_bytes())
    profile[field] = value
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError):
        _load(path)
