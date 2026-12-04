"""Isolation and source verification for unreviewed EX-007 candidates."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import (
    _extended_candidate,
    _raw_candidate_qualification,
)
from bioetl.infrastructure.adapters.iuphar import (
    load_isolated_candidate_bundle,
    load_isolated_extended_qualification,
    load_profile,
    write_isolated_candidate_bundle,
)
from bioetl.infrastructure.adapters.iuphar._extended_candidate import (
    load_isolated_extended_candidate,
)
from bioetl.infrastructure.adapters.iuphar._extended_candidate_rebuild import (
    _rebuild_extended_candidate,
)
from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    load_raw_candidate_companion,
    render_raw_candidate,
)
from iuphar_target_class.reference_annotations import resolve_reference_annotations
from iuphar_target_class.reference_catalog import Limits, Scope
from scripts.ops.generate_iuphar_extended_candidate import HEADERS, build, encoded

pytestmark = pytest.mark.unit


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


def test_pinned_v2_profile_loads_with_byte_exact_rebuild():
    root = Path(__file__).resolve().parents[5] / "configs/reference/iuphar/extended-v1"
    path = root / "candidate-profile.json"
    profile = json.loads(path.read_bytes())
    assert profile["schema_version"] == 2
    loaded = load_isolated_extended_candidate(
        path,
        _digest(path.read_bytes()),
        usage="isolated_qualification",
        limits=Limits(max_records=100000, max_candidates=10000),
    )
    assert loaded.snapshot_bytes == (root / "snapshot.json").read_bytes()
    assert "source_identity_facts" not in json.loads(loaded.snapshot_bytes)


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
    assert tuple(row.target_id for row in result.snapshot.catalog) == ("3",)
    assert result.snapshot.catalog[0].species is None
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


@pytest.mark.parametrize("version", [2, 3])
def test_bundle_roundtrip_and_rehashed_tampering(candidate, tmp_path, version):
    path, source = candidate
    if version == 2:
        profile = json.loads(path.read_bytes())
        profile.update(schema_version=2, rule_version="ex-007-csv-literal-v2")
        raw_sources = {name: (source / name).read_bytes() for name in HEADERS}
        snapshot = _rebuild_extended_candidate(
            raw_sources, profile["sources"], version=2
        )
        (path.parent / "snapshot.json").write_bytes(snapshot)
        profile["snapshot"]["sha256"] = _digest(snapshot)
        path.write_bytes(encoded(profile))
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


@pytest.mark.parametrize("tamper", ["remove_facts", "value", "downgrade"])
def test_v3_bundle_rejects_rehashed_tampering(candidate, tmp_path, tamper):
    path, _ = candidate
    destination = tmp_path / "candidate.bundle.json"
    limits = Limits(100, 10)
    write_isolated_candidate_bundle(
        path, _digest(path.read_bytes()), destination, limits=limits
    )
    document = json.loads(destination.read_bytes())
    profile = json.loads(base64.b64decode(document["profile"]))
    snapshot = json.loads(base64.b64decode(document["snapshot"]))
    if tamper == "remove_facts":
        del snapshot["source_identity_facts"]
    elif tamper == "value":
        snapshot["source_identity_facts"][0]["values"]["HGNC_ID"] = "invented"
    else:
        raw = {
            name: base64.b64decode(value) for name, value in document["sources"].items()
        }
        snapshot = json.loads(
            _rebuild_extended_candidate(raw, profile["sources"], version=2)
        )
    snapshot_raw = encoded(snapshot)
    profile["snapshot"]["sha256"] = _digest(snapshot_raw)
    profile_raw = encoded(profile)
    document.update(
        snapshot=base64.b64encode(snapshot_raw).decode(),
        snapshot_sha256=_digest(snapshot_raw),
        profile=base64.b64encode(profile_raw).decode(),
        profile_sha256=_digest(profile_raw),
    )
    destination.write_bytes(encoded(document))
    with pytest.raises(ValueError, match="candidate digest mismatch"):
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


def test_resource_limit_fails_closed(candidate):
    path, _ = candidate
    with pytest.raises(ValueError, match="resource_limit"):
        load_isolated_extended_candidate(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records=1, max_candidates=1),
        )


@pytest.fixture
def combined_candidate(candidate, tmp_path, monkeypatch):
    path, source = candidate
    target = source / "_IUPHAR_target.csv"
    with target.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["type"] = "receptor"
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADERS[target.name])
        writer.writeheader()
        writer.writerows(rows)
    family = source / "_IUPHAR_family.csv"
    with family.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["parent_family_id"] = "00"
    rows.append({"family_id": "00", "family_name": "Parent"})
    with family.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADERS[family.name])
        writer.writeheader()
        writer.writerows(rows)
    snapshot, profile = build(source)
    (path.parent / "snapshot.json").write_bytes(encoded(snapshot))
    path.write_bytes(encoded(profile))

    raw_source = tmp_path / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    raw_source.parent.mkdir(parents=True)
    headers = (
        "Target id",
        "Family id",
        "Subunit id",
        "Subunit name",
        "HGNC id",
        "HGNC symbol",
        "Human SwissProt",
        "Human Entrez Gene",
        "Human Ensembl Gene",
        "Rat SwissProt",
        "Rat Entrez Gene",
        "Rat Ensembl Gene",
        "Mouse SwissProt",
        "Mouse Entrez Gene",
        "Mouse Ensembl Gene",
    )
    with raw_source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        csv.writer(stream).writerow(
            ["# GtoPdb Version: 2026.3.1 - published: 2026-10-12"]
        )
        writer.writeheader()
        # Repeated target facts have distinct raw origins but share the CSV
        # membership and type origin. The merged catalog must deduplicate them.
        for _ in range(2):
            writer.writerow(
                {"Target id": "3", "Family id": "1", "Human SwissProt": "P00533"}
            )
    monkeypatch.setattr(
        _raw_candidate_qualification, "RAW_SHA256", _digest(raw_source.read_bytes())
    )
    raw_profile, raw_snapshot = render_raw_candidate(raw_source, limits=Limits(100, 10))
    raw_dir = tmp_path / "raw-species-v1"
    raw_dir.mkdir()
    (raw_dir / "snapshot.json").write_bytes(raw_snapshot)
    raw_path = raw_dir / "candidate-profile.json"
    raw_path.write_bytes(raw_profile)
    return path, raw_path


def test_qualification_combined_resource_limit_fails_closed(combined_candidate):
    path, raw_path = combined_candidate
    limits = Limits(12, 10)
    usage = "isolated_qualification"
    extended = load_isolated_extended_candidate(
        path, _digest(path.read_bytes()), usage=usage, limits=limits
    )
    raw = load_raw_candidate_companion(
        raw_path, _digest(raw_path.read_bytes()), usage=usage, limits=limits
    )
    assert (
        len(extended.reference.catalog.memberships)
        + len(extended.reference.catalog.family_graph)
        + len(extended.reference.families)
        == 5
    )
    assert len(raw.candidate.snapshot.reference_catalog.identity_edges) == 2
    with pytest.raises(ValueError, match="resource_limit"):
        load_isolated_extended_qualification(
            path,
            _digest(path.read_bytes()),
            usage=usage,
            limits=limits,
            raw_profile=raw_path,
            raw_profile_sha256=_digest(raw_path.read_bytes()),
        )


def test_qualification_combined_exact_limit_preserves_projection(combined_candidate):
    path, raw_path = combined_candidate

    def qualify(max_records):
        return load_isolated_extended_qualification(
            path,
            _digest(path.read_bytes()),
            usage="isolated_qualification",
            limits=Limits(max_records, 10),
            raw_profile=raw_path,
            raw_profile_sha256=_digest(raw_path.read_bytes()),
        )

    boundary, above = qualify(13), qualify(14)
    catalog = boundary.reference.catalog
    assert len(catalog.memberships) == 7
    assert len(catalog.type_assertions) == 3
    assert len(catalog.family_graph) == 1
    assert len(boundary.reference.families) == 2
    # Identity records are bounded per search, not counted as annotation facts.
    assert len(catalog.identity_edges) == 2
    assert (
        catalog.search(
            Scope("uniprot", "accession", "9606", "target"), "P00533", stable_id=True
        ).status
        == "matched"
    )
    projection = resolve_reference_annotations(
        ("3",), boundary.reference, taxon="9606", entity="target"
    )
    assert projection.status == "resolved"
    assert (projection.iuphar_family_id, projection.iuphar_family_name) == (
        "01",
        "Family",
    )
    assert (projection.iuphar_type_name, projection.iuphar_type_index) == ("Type", "x")
    assert projection == resolve_reference_annotations(
        ("3",), above.reference, taxon="9606", entity="target"
    )
    assert boundary.snapshot.snapshot_id == above.snapshot.snapshot_id
    assert boundary.snapshot.catalog == above.snapshot.catalog
    assert catalog.identity_edges == above.reference.catalog.identity_edges
    assert catalog.memberships == above.reference.catalog.memberships
    assert catalog.family_graph == above.reference.catalog.family_graph
    assert catalog.type_assertions == above.reference.catalog.type_assertions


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


def test_literal_identity_multivalue_provenance_and_unresolved(candidate):
    path, source = candidate
    target = source / "_IUPHAR_target.csv"
    with target.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0].update(
        target_id="3|4", ensembl_gene=" ENS1|ENS2 ", swissprot="P1|P2", HGNC_ID="HGNC:1"
    )
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADERS[target.name])
        writer.writeheader()
        writer.writerows(rows)
    snapshot, profile = build(source)
    (path.parent / "snapshot.json").write_bytes(encoded(snapshot))
    path.write_bytes(encoded(profile))
    fact = snapshot["source_identity_facts"][0]
    assert fact["values"]["target_id"] == "3|4"
    assert fact["values"]["ensembl_gene"] == " ENS1|ENS2 "
    assert fact["values"]["swissprot"] == "P1|P2"
    assert fact["values"]["HGNC_ID"] == "HGNC:1"
    assert fact["status"] == "unresolved"
    assert fact["provenance"]["source_records"] == [2]
    assert fact["provenance"]["source_sha256"] == _digest(target.read_bytes())
    assert fact["provenance"]["source"].endswith(target.name)
    assert snapshot["identity_edges"] == []
    result = _load(path)
    assert result.reference.catalog.identity_edges == ()
    assert (
        result.reference.catalog.search(
            Scope("gene", "symbol", "9606", "target"), "HGNC:1"
        ).status
        == "unknown"
    )


@pytest.mark.parametrize("tamper", ["value", "remove_fact", "remove_field", "schema"])
def test_rehashed_identity_tampering_rejected(candidate, tamper):
    path, _ = candidate
    snapshot_path = path.parent / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    if tamper == "value":
        snapshot["source_identity_facts"][0]["values"]["HGNC_ID"] = "invented"
    elif tamper == "remove_fact":
        snapshot["source_identity_facts"].clear()
    elif tamper == "remove_field":
        del snapshot["source_identity_facts"]
    else:
        snapshot["schema_version"] = 2
    snapshot_path.write_bytes(encoded(snapshot))
    profile = json.loads(path.read_bytes())
    profile["snapshot"]["sha256"] = _digest(snapshot_path.read_bytes())
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError, match="deterministic CSV rebuild"):
        _load(path)


def test_v3_profile_rejects_valid_v2_snapshot(candidate):
    path, source = candidate
    profile = json.loads(path.read_bytes())
    raw_sources = {name: (source / name).read_bytes() for name in HEADERS}
    v2_snapshot = _rebuild_extended_candidate(
        raw_sources, profile["sources"], version=2
    )
    (path.parent / "snapshot.json").write_bytes(v2_snapshot)
    profile["snapshot"]["sha256"] = _digest(v2_snapshot)
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError, match="deterministic CSV rebuild"):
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
    [
        ("acceptance", {}),
        ("curator_reviewed", True),
        ("schema_version", 4),
        ("schema_version", 2),
        ("rule_version", "ex-007-csv-literal-v2"),
    ],
)
def test_invalid_profile_rejected(candidate, field, value):
    path, _ = candidate
    profile = json.loads(path.read_bytes())
    profile[field] = value
    path.write_bytes(encoded(profile))
    with pytest.raises(ValueError):
        _load(path)
