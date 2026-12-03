"""Source-bound raw species candidate controls."""

import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import _raw_candidate_qualification
from bioetl.infrastructure.adapters.iuphar._raw_candidate_qualification import (
    RAW_SHA256,
    load_raw_candidate_companion,
    load_raw_candidate_qualification,
    render_raw_candidate,
)
from iuphar_target_class.matching import MatchQuery, collect_candidates
from iuphar_target_class.pipeline import _shortlist
from iuphar_target_class.reference_catalog import Limits, Scope

RAW = (
    Path(__file__).resolve().parents[5]
    / "configs/reference/iuphar/2026.3.1/sources/acquisition/raw/targets_and_families.csv"
)


@pytest.fixture(scope="module")
def qualified():
    return load_raw_candidate_qualification(
        RAW, usage="isolated_qualification", limits=Limits(100000, 10000)
    )


def test_species_and_calm_controls(qualified):
    catalog = qualified.snapshot.reference_catalog
    human = Scope("uniprot", "accession", "9606", "target")
    mouse = Scope("uniprot", "accession", "10090", "target")
    assert "1797" in catalog.search(human, "P00533", stable_id=True).candidates
    assert "1797" in catalog.search(mouse, "Q01279", stable_id=True).candidates
    assert "1797" not in catalog.search(mouse, "P00533", stable_id=True).candidates
    assert "1797" not in catalog.search(human, "Q01279", stable_id=True).candidates
    symbol = Scope("hgnc", "name", "9606", "target")
    assert "2351" in catalog.search(symbol, "CTSL").candidates
    assert "2351" not in catalog.search(symbol, "CALM").candidates
    assert not catalog.coverage
    assert qualified.snapshot.complete is False
    assert qualified.snapshot.admission_complete is False
    assert qualified.snapshot.accepted_reference is None
    assert all(
        e.provenance.source_hash == RAW_SHA256 and "#" in e.provenance.origin_group
        for e in catalog.identity_edges
    )


def test_every_edge_has_source_record_and_column_witness(qualified):
    with RAW.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        next(reader)
        headers = next(reader)
        rows = {
            number: dict(zip(headers, row, strict=True))
            for number, row in enumerate(reader, 3)
        }
    for edge in qualified.snapshot.reference_catalog.identity_edges:
        row = rows[int(edge.provenance.source_row)]
        column = edge.provenance.origin_group.rsplit("#", 1)[1]
        source_value = row[column].strip()
        assert row["Target id"] == edge.target_id
        assert edge.value == (
            "HGNC:" + source_value if column == "HGNC id" else source_value.upper()
        )


def test_reference_index_exactly_matches_exhaustive_buckets(qualified):
    catalog = qualified.snapshot.reference_catalog
    # Compare the complete index to an independent full traversal, including
    # duplicate source provenance and all colliding candidate targets.
    buckets = {}
    for edge in catalog.identity_edges:
        buckets.setdefault((edge.scope, edge.value), []).append(edge)
    assert {key: tuple(value) for key, value in buckets.items()} == dict(
        catalog._edge_index
    )
    for scope, value in list(buckets)[::997]:
        assert catalog.search(scope, value, stable_id=True) == catalog.search(
            scope, value, stable_id=True, indexed=False
        )


def test_matcher_shortlist_parity_for_each_indexed_channel(qualified):
    snapshot = qualified.snapshot
    # Each index key is checked against the exhaustive catalog representation.
    from iuphar_target_class.pipeline import _channels

    expected = {}
    for i, target in enumerate(snapshot.catalog):
        for key in set(_channels(target)):
            expected.setdefault(key, []).append(i)
    assert {key: tuple(value) for key, value in expected.items()} == dict(
        snapshot.lookup
    )
    for value, species in (
        ("P00533", "9606"),
        ("P00533", "10090"),
        ("Q01279", "10090"),
    ):
        query = MatchQuery(None, (value,), None, None, species, None, ())
        assert collect_candidates(
            query, _shortlist(query, snapshot)
        ) == collect_candidates(query, snapshot.catalog)


def test_rejects_production_and_unpinned_source(tmp_path):
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_raw_candidate_qualification(
            RAW, usage="production", limits=Limits(100000, 100)
        )
    changed = tmp_path / "targets_and_families.csv"
    changed.write_bytes(RAW.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_raw_candidate_qualification(
            changed, usage="isolated_qualification", limits=Limits(100000, 100)
        )


def test_ambiguous_cells_and_any_subunit_row_fail_closed(tmp_path, monkeypatch):
    with RAW.open(encoding="utf-8", newline="") as stream:
        source = csv.reader(stream)
        version, headers = next(source), next(source)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers)
    csv.writer(output).writerow(version)
    writer.writeheader()
    writer.writerow({"Target id": "1797", "Human SwissProt": "P00533|P08908"})
    writer.writerow({"Target id": "2351", "Human SwissProt": "P07711"})
    writer.writerow(
        {"Target id": "2351", "Subunit id": "3", "Human SwissProt": "P07711"}
    )
    path = tmp_path / "raw.csv"
    path.write_text(output.getvalue(), encoding="utf-8")
    monkeypatch.setattr(
        _raw_candidate_qualification,
        "RAW_SHA256",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    result = load_raw_candidate_qualification(
        path, usage="isolated_qualification", limits=Limits(100, 10)
    )
    assert not result.snapshot.reference_catalog.identity_edges
    assert result.excluded_cells == 1
    assert result.excluded_subunit_rows == 2


def test_resource_limit_is_enforced():
    with pytest.raises(ValueError, match="resource_limit"):
        load_raw_candidate_qualification(
            RAW, usage="isolated_qualification", limits=Limits(1, 1)
        )


@pytest.fixture
def companion_files(tmp_path):
    source = tmp_path / "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
    source.parent.mkdir(parents=True)
    source.write_bytes(RAW.read_bytes())
    output = tmp_path / "raw-species-v1"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.ops.generate_iuphar_raw_species_candidate",
            "--output",
            str(output),
        ],
        check=True,
    )
    return output / "candidate-profile.json", source


def test_companion_roundtrip_and_determinism(companion_files):
    path, source = companion_files
    limits = Limits(100000, 10000)
    profile_bytes, snapshot_bytes = render_raw_candidate(source, limits=limits)
    assert path.read_bytes() == profile_bytes
    assert (path.parent / "snapshot.json").read_bytes() == snapshot_bytes
    result = load_raw_candidate_companion(
        path,
        hashlib.sha256(profile_bytes).hexdigest(),
        usage="isolated_qualification",
        limits=limits,
    )
    assert result.snapshot_bytes == snapshot_bytes
    assert result.candidate.snapshot.complete is False
    assert result.candidate.snapshot.admission_complete is False
    assert result.candidate.snapshot.accepted_reference is None
    assert len(json.loads(snapshot_bytes)["identity_edges"]) == len(
        result.candidate.snapshot.reference_catalog.identity_edges
    )
    with pytest.raises(ValueError, match="isolated_qualification"):
        load_raw_candidate_companion(
            path,
            hashlib.sha256(profile_bytes).hexdigest(),
            usage="production",
            limits=limits,
        )


@pytest.mark.parametrize(
    "tamper", ["edge", "record", "column", "drop", "source_path", "source_hash", "raw"]
)
def test_companion_rejects_rehashed_tampering(companion_files, tamper):
    path, source = companion_files
    profile = json.loads(path.read_bytes())
    snapshot_path = path.parent / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    if tamper == "edge":
        snapshot["identity_edges"][0]["value"] = "invented"
    elif tamper == "record":
        snapshot["identity_edges"][0]["provenance"]["source_row"] = "999999"
    elif tamper == "column":
        snapshot["identity_edges"][0]["provenance"]["origin_group"] += "-invented"
    elif tamper == "drop":
        snapshot["identity_edges"].pop()
    elif tamper == "source_path":
        profile["source"]["path"] = "../other.csv"
    elif tamper == "source_hash":
        profile["source"]["sha256"] = "0" * 64
    else:
        source.write_bytes(source.read_bytes() + b"\n")
    snapshot_bytes = (
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    snapshot_path.write_bytes(snapshot_bytes)
    profile["snapshot"]["sha256"] = hashlib.sha256(snapshot_bytes).hexdigest()
    profile_bytes = (
        json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    path.write_bytes(profile_bytes)
    with pytest.raises(ValueError):
        load_raw_candidate_companion(
            path,
            hashlib.sha256(profile_bytes).hexdigest(),
            usage="isolated_qualification",
            limits=Limits(100000, 10000),
        )
