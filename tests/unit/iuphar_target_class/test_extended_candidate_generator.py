"""Verify literal source records and candidate provenance."""

from __future__ import annotations

import csv
import json
from collections import Counter

import pytest

from scripts.ops.generate_iuphar_extended_candidate import (
    HEADERS,
    OUTPUT,
    SOURCE,
    build,
    digest,
    encoded,
)

pytestmark = pytest.mark.unit


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADERS[path.name])
        writer.writeheader()
        writer.writerows(rows)


def test_checked_in_candidate_reproduces_all_source_records():
    snapshot, profile = build(SOURCE)
    assert (OUTPUT / "snapshot.json").read_bytes() == encoded(snapshot)
    assert (OUTPUT / "candidate-profile.json").read_bytes() == encoded(profile)
    # The candidate generator never writes profile.json. EX-013 may seal a
    # separate bioetl_iuphar_profile beside the candidate after qualification.
    sealed_path = OUTPUT / "profile.json"
    if sealed_path.exists():
        sealed = json.loads(sealed_path.read_bytes())
        assert sealed["artifact"] == "bioetl_iuphar_profile"
        assert sealed["acceptance"] is not None
        assert sealed["acceptance"]["path"] == "acceptance.json"
    assert profile["snapshot"]["sha256"] == digest(encoded(snapshot))
    for artifact in (profile, snapshot):
        assert artifact["acceptance"] is None
        assert artifact["deterministic"] and artifact["provenance_tracked"]
        assert artifact["curator_reviewed"] is False
    assert snapshot["identity_edges"] == snapshot["coverage"] == []
    source_rows = {}
    for filename, entry in profile["sources"].items():
        path = OUTPUT / entry["path"]
        assert entry["sha256"] == digest(path.read_bytes())
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            assert tuple(reader.fieldnames) == HEADERS[filename]
            source_rows[entry["path"]] = list(reader)
    observed = Counter()
    for item in snapshot["type_ledger"]:
        provenance = item["provenance"]
        assert item["status"] == "unresolved"
        for number in provenance["source_records"]:
            source_row = source_rows[provenance["source"]][number - 2]
            for column in ("target_id", "family_id", "type", "Type_name", "type_index"):
                assert item[column] == source_row[column]
            observed[provenance["source"], number] += 1
    assert sum(observed.values()) == sum(map(len, source_rows.values()))
    assert set(observed.values()) == {1}
    for fact in [*snapshot["relations"], *snapshot["type_ledger"]]:
        provenance = fact["provenance"]
        filename = provenance["source"].split("/")[-1]
        assert profile["sources"][filename]["sha256"] == provenance["source_sha256"]
        assert provenance["source_records"]
        assert provenance["rule_version"] == profile["rule_version"]
        assert provenance["data_version"] == profile["data_version"]
        if fact.get("kind") == "membership":
            assert fact["taxon"] is None
        if "kind" in fact:
            for number in provenance["source_records"]:
                row = source_rows[provenance["source"]][number - 2]
                if fact["kind"] == "family":
                    assert (fact["family_id"], fact["name"]) == (
                        row["family_id"].strip(),
                        row["family_name"].strip(),
                    )
                elif fact["kind"] == "family_edge":
                    assert fact["child_family_id"] == row["family_id"].strip()
                    assert fact["parent_family_id"] in [
                        x.strip() for x in row["parent_family_id"].split("|")
                    ]
                else:
                    assert fact["target_id"] in [
                        x.strip() for x in row["target_id"].split("|")
                    ]
                    assert fact["family_id"] in [
                        x.strip() for x in row["family_id"].split("|")
                    ]


def test_lists_blanks_conflicts_and_csv_record_number(tmp_path):
    family, target = HEADERS
    write_csv(
        tmp_path / family,
        [{"family_id": "01", "family_name": "line 1\nline 2", "target_id": "3|4"}],
    )
    write_csv(
        tmp_path / target,
        [
            {
                "target_id": "3",
                "family_id": "01|02",
                "type": "A",
                "Type_name": "B",
                "type_index": "",
            },
            {
                "target_id": "3",
                "family_id": "01",
                "type": "",
                "Type_name": "B",
                "type_index": "x",
            },
            {"target_id": "3|4", "family_id": "01|02", "type": "C"},
        ],
    )
    snapshot, _ = build(tmp_path)
    memberships = [r for r in snapshot["relations"] if r["kind"] == "membership"]
    assert {(r["target_id"], r["family_id"]) for r in memberships} == {
        ("3", "01"),
        ("3", "02"),
        ("4", "01"),
    }
    assert any(
        r["type"] == "A" and r["Type_name"] == "B" and r["type_index"] == ""
        for r in snapshot["type_ledger"]
    )
    assert any(
        r["type"] == "" and r["Type_name"] == "B" for r in snapshot["type_ledger"]
    )
    family_fact = next(r for r in memberships if r["target_id"] == "4")
    assert family_fact["provenance"]["source_records"] == [2]
    assert not any(
        4 in r["provenance"]["source_records"]
        and r["provenance"]["source"].endswith(target)
        for r in memberships
    )


def test_rejects_changed_headers_and_ragged_records(tmp_path):
    family, target = HEADERS
    write_csv(tmp_path / family, [])
    write_csv(tmp_path / target, [])
    (tmp_path / target).write_text("type,Type_name\nA,B\n", encoding="utf-8")
    with pytest.raises(ValueError, match="headers"):
        build(tmp_path)
    write_csv(tmp_path / target, [])
    with (tmp_path / target).open("a", encoding="utf-8") as stream:
        stream.write("short,row\n")
    with pytest.raises(ValueError, match="record"):
        build(tmp_path)
