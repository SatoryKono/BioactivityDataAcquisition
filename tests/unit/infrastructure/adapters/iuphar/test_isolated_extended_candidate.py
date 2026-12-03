"""Isolation and source verification for unreviewed EX-007 candidates."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import _extended_candidate
from bioetl.infrastructure.adapters.iuphar import (
    load_isolated_candidate_bundle,
    load_profile,
    write_isolated_candidate_bundle,
)
from bioetl.infrastructure.adapters.iuphar._extended_candidate import (
    load_isolated_extended_candidate,
)
from bioetl.infrastructure.adapters.iuphar._extended_qualification import (
    load_isolated_extended_qualification,
)
from bioetl.infrastructure.adapters.iuphar.supplemental_csv import (
    parse_supplemental_csv,
)
from iuphar_target_class.reference_annotations import resolve_reference_annotations
from iuphar_target_class.reference_catalog import Limits, Scope
from scripts.ops.generate_iuphar_extended_candidate import HEADERS, build, encoded


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def test_checked_in_memberships_trace_to_every_pinned_csv_record():
    """Literal source trace is evidence, not curator acceptance of the candidate."""
    root = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/extended-v1"
    profile = json.loads((root / "candidate-profile.json").read_bytes())
    snapshot_bytes = (root / profile["snapshot"]["path"]).read_bytes()
    assert _digest(snapshot_bytes) == profile["snapshot"]["sha256"]
    snapshot = json.loads(snapshot_bytes)
    source_rows = {}
    expected = set()
    for source in profile["sources"].values():
        raw = (root / source["path"]).read_bytes()
        assert _digest(raw) == source["sha256"]
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
        source_rows[source["path"]] = (source["sha256"], rows)
        for number, row in enumerate(rows, 2):
            targets = [value.strip() for value in row["target_id"].split("|")]
            families = [value.strip() for value in row["family_id"].split("|")]
            if len(targets) == 1 or len(families) == 1:
                expected.update(
                    (source["path"], number, target, family)
                    for target in targets
                    for family in families
                    if target and family
                )
    actual = set()
    for relation in snapshot["relations"]:
        if relation["kind"] != "membership":
            continue
        provenance = relation["provenance"]
        digest, rows = source_rows[provenance["source"]]
        assert provenance["source_sha256"] == digest
        assert provenance["source_records"]
        for number in provenance["source_records"]:
            assert 2 <= number < len(rows) + 2
            actual.add(
                (
                    provenance["source"],
                    number,
                    relation["target_id"],
                    relation["family_id"],
                )
            )
    assert actual == expected
    assert actual


def test_checked_in_candidate_can_be_verified_in_a_bounded_target_scope():
    """Scope is an isolated literal projection, not acceptance or species evidence."""
    root = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/extended-v1"
    path = root / "candidate-profile.json"
    candidate = load_isolated_extended_candidate(
        path,
        _digest(path.read_bytes()),
        usage="isolated_qualification",
        limits=Limits(max_records=100, max_candidates=5),
        target_ids=("3134",),
    )
    assert candidate.target_ids == ("3134",)
    assert _digest(candidate.snapshot_bytes) == candidate.snapshot_sha256
    assert {item.target_id for item in candidate.reference.catalog.memberships} == {
        "3134"
    }
    assert all(item.taxon is None for item in candidate.reference.catalog.memberships)
    assert all(
        item.provenance.decision_ref.startswith("unreviewed:")
        for item in candidate.reference.catalog.memberships
    )
    assert {
        (
            item.family_id,
            Path(item.provenance.origin_group).name,
            item.provenance.source_row,
        )
        for item in candidate.reference.catalog.memberships
    } == {
        ("1041", "_IUPHAR_target.csv", "40"),
        ("1041", "_IUPHAR_target.csv", "6491"),
        ("1041", "_IUPHAR_family.csv", "793"),
    }
    assert {
        (item.child_family_id, item.parent_family_id)
        for item in candidate.reference.catalog.family_graph
    } == {("1041", "0947"), ("0947", "0690")}
    projection = resolve_reference_annotations(
        ("3134",), candidate.reference, taxon=None, entity="target"
    )
    assert (projection.iuphar_family_id, projection.iuphar_family_name) == (
        "1041",
        "Metal-dependent protein phosphatase family",
    )
    assert projection.iuphar_type_name is projection.iuphar_type_index is None
    excluded = resolve_reference_annotations(
        ("1",), candidate.reference, taxon=None, entity="target"
    )
    assert excluded.iuphar_family_id is None
    assert excluded.status == "unknown"


def test_candidate_membership_provenance_resolves_in_supplemental_parser():
    """All literal memberships resolve to their cited supplemental data records."""
    root = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/extended-v1"
    path = root / "candidate-profile.json"
    profile = json.loads(path.read_bytes())
    candidate = load_isolated_extended_candidate(
        path,
        _digest(path.read_bytes()),
        usage="isolated_qualification",
        limits=Limits(max_records=100000, max_candidates=500),
    )
    sources = {
        name: parse_supplemental_csv((root / reference["path"]).read_bytes(), name)
        for name, reference in profile["sources"].items()
    }
    memberships = candidate.reference.catalog.memberships
    assert len(memberships) == 27506
    assert (
        len(
            {
                (row.target_id, row.family_id, row.provenance.origin_group)
                for row in memberships
            }
        )
        == 6512
    )
    for membership in memberships:
        provenance = membership.provenance
        source = sources[Path(provenance.origin_group).name]
        record = source.records[int(provenance.source_row) - 1]
        assert source.sha256 == provenance.source_hash
        assert membership.family_id in {
            value.strip() for value in record.fields["family_id"].split("|")
        }
        assert membership.target_id in {
            value.strip() for value in record.fields["target_id"].split("|")
        }
        assert membership.taxon is None
        assert provenance.decision_ref.startswith("unreviewed:")


def test_scoped_candidate_applies_candidate_limit_per_projection():
    root = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/extended-v1"
    path = root / "candidate-profile.json"
    candidate = load_isolated_extended_candidate(
        path,
        _digest(path.read_bytes()),
        usage="isolated_qualification",
        limits=Limits(max_records=100, max_candidates=1),
        target_ids=("1", "10"),
    )
    assert candidate.target_ids == ("1", "10")
    assert {item.target_id for item in candidate.reference.catalog.memberships} == {
        "1",
        "10",
    }
    for target in candidate.target_ids:
        projection = resolve_reference_annotations(
            (target,), candidate.reference, taxon=None, entity="target"
        )
        assert projection.iuphar_family_id == "0001"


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
                    "family_name": "Family",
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
        path,
        _digest(path.read_bytes()),
        usage=usage,
        limits=Limits(max_records=100, max_candidates=10),
    )


def test_candidate_verifies_and_cannot_be_loaded_as_production(candidate):
    path, _ = candidate
    loaded = _load(path)
    assert loaded.snapshot_bytes == (path.parent / "snapshot.json").read_bytes()
    with pytest.raises(ValueError, match="unsupported IUPHAR artifact schema"):
        load_profile(path, _digest(path.read_bytes()))
    with pytest.raises(ValueError, match="isolated_qualification"):
        _load(path, usage="production")


def test_candidate_rejects_blank_source_record_that_shifts_reviewed_rows(candidate):
    path, source = candidate
    target = source / "_IUPHAR_target.csv"
    target.write_bytes(target.read_bytes().replace(b"\r\n", b"\r\n\r\n", 1))
    snapshot, profile = build(source)
    (path.parent / "snapshot.json").write_bytes(encoded(snapshot))
    path.write_bytes(encoded(profile))

    with pytest.raises(ValueError, match="invalid supplemental CSV width"):
        _load(path)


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
    assert tuple(row.target_id for row in result.snapshot.catalog) == ("3",)
    assert result.snapshot.catalog[0].species is None
    assert catalog.type_assertions == catalog.identity_edges == catalog.coverage == ()
    assert catalog.memberships and all(row.taxon is None for row in catalog.memberships)
    assert all(
        row.provenance.decision_ref.startswith("unreviewed:")
        for row in catalog.memberships
    )
    assert all(row.provenance.source_row == "1" for row in catalog.memberships)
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


def test_bundle_roundtrip_and_rehashed_tampering(candidate, tmp_path):
    path, _ = candidate
    limits = Limits(100, 10)
    destination = tmp_path / "candidate.bundle.json"
    bundle_hash = write_isolated_candidate_bundle(
        path, _digest(path.read_bytes()), destination, limits=limits
    )
    result = load_isolated_candidate_bundle(
        destination, bundle_hash, usage="isolated_qualification", limits=limits
    )
    assert result.snapshot_bytes == (path.parent / "snapshot.json").read_bytes()
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_isolated_candidate_bundle(
            destination, bundle_hash, usage="production", limits=limits
        )
    original = json.loads(destination.read_bytes())
    for field in ("profile_sha256", "snapshot_sha256", "reference_sha256"):
        tampered = dict(original)
        tampered[field] = "0" * 64
        destination.write_bytes(encoded(tampered))
        with pytest.raises(ValueError, match="digest mismatch"):
            load_isolated_candidate_bundle(
                destination,
                _digest(destination.read_bytes()),
                usage="isolated_qualification",
                limits=limits,
            )
    original["sources"][next(iter(original["sources"]))] = "dGFtcGVyZWQ="
    destination.write_bytes(encoded(original))
    with pytest.raises(ValueError, match="source digest mismatch"):
        load_isolated_candidate_bundle(
            destination,
            _digest(destination.read_bytes()),
            usage="isolated_qualification",
            limits=limits,
        )


@pytest.mark.parametrize("parent", ["01", "missing"])
def test_invalid_source_graph_rejected_after_rebuild(candidate, parent):
    path, source = candidate
    family_path = source / "_IUPHAR_family.csv"
    with family_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["parent_family_id"] = parent
    with family_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADERS[family_path.name])
        writer.writeheader()
        writer.writerows(rows)
    snapshot, profile = build(source)
    (path.parent / "snapshot.json").write_bytes(encoded(snapshot))
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError, match="invalid_graph"):
        _load(path)
    with pytest.raises(ValueError, match="invalid_graph"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=100, max_candidates=10),
            target_ids=("3",),
        )


def test_resource_limit_fails_closed(candidate):
    path, _ = candidate
    with pytest.raises(ValueError, match="resource_limit"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=1, max_candidates=1),
        )


@pytest.mark.parametrize("targets", [(), ("3", "3"), (" 3",), ("missing",)])
def test_scoped_candidate_rejects_invalid_or_missing_target(candidate, targets):
    path, _ = candidate
    with pytest.raises(ValueError, match="target scope"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=100, max_candidates=5),
            target_ids=targets,
        )


def test_scoped_candidate_keeps_record_limit(candidate):
    path, _ = candidate
    with pytest.raises(ValueError, match="resource_limit"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=1, max_candidates=1),
            target_ids=("3",),
        )
    with pytest.raises(ValueError, match="resource_limit"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=1, max_candidates=1),
            target_ids=("3", "4"),
        )


def test_projection_validator_runs_and_failure_propagates(candidate, monkeypatch):
    path, _ = candidate

    def reject(projection, reference):
        assert projection.candidate_ids == ("3",)
        assert projection.taxon is None and projection.entity == "target"
        assert projection.iuphar_type_name is None
        raise ValueError("projection rejected")

    monkeypatch.setattr(_extended_candidate, "validate_reference_projection", reject)
    with pytest.raises(ValueError, match="projection rejected"):
        _load(path)


def test_source_tampering_rejected(candidate):
    path, source = candidate
    (source / "_IUPHAR_target.csv").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="digest mismatch"):
        _load(path)
    with pytest.raises(ValueError, match="digest mismatch"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=100, max_candidates=10),
            target_ids=("3",),
        )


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
