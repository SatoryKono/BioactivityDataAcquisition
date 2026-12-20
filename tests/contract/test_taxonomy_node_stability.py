"""Verify the historical RF-213 snapshot independently of row order or labels."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from iuphar_target_class.gtopdb_2026_3_1 import FAMILY_ROWS, RELEASE

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "reports/evidence"
REGISTRY = EVIDENCE / "14850"
PASSPORT = json.loads((EVIDENCE / "14851/passport.json").read_bytes())
NAMESPACE = "gtopdb.family:"
Row = dict[str, str]


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read_rows() -> list[Row]:
    raw = (REGISTRY / "manifest.json").read_bytes()
    assert _hash(raw) == PASSPORT["assignment_manifest_sha256"]
    index = json.loads(raw)
    assert index["release"] == PASSPORT["version"] == RELEASE
    assert index["schema"] == "urn:bioetl:taxonomy:node-id:1"
    assert index["axis"] == "family" and index["relationship"] == "child_of"
    assert index["version_window"] == {
        "from_release_inclusive": RELEASE,
        "through_release_inclusive": RELEASE,
    }
    rows = []
    for number, info in enumerate(index["packets"], 1):
        name = f"nodes-{number:02}.csv"
        assert info["file"] == name
        raw = (REGISTRY / name).read_bytes()
        assert _hash(raw) == info["sha256"]
        packet = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
        assert 0 < len(packet) == info["rows"] <= 150
        assert packet[0]["stable_id"] == info["start"]
        assert packet[-1]["stable_id"] == info["end"]
        rows.extend(packet)
    assert len(rows) == index["assigned"] == 881
    assert [r["source_key"] for r in index["rejected"]] == ["0115", "0706", "0856"]
    assert not index["unresolved_input_keys"]
    return rows


def _canonical_hash(rows: list[Row]) -> str:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: row["stable_id"]))
    return _hash(stream.getvalue().encode())


def _graph(rows: list[Row]) -> dict[str, tuple[str, ...]]:
    """Read real edges before checking against the independent closure."""
    nodes: dict[str, tuple[str, ...]] = {}
    for row in rows:
        key = row["stable_id"]
        if key in nodes or row["release"] != RELEASE:
            raise ValueError("identity")
        parents = tuple(filter(None, row["parent_ids"].split("|")))
        if not key.startswith(NAMESPACE) and (parents or row["kind"]):
            raise ValueError("supplemental graph membership")
        if len(set(parents)) != len(parents):
            raise ValueError("repeated edge")
        nodes[key] = parents
    for parents in nodes.values():
        if any(p not in nodes or not p.startswith(NAMESPACE) for p in parents):
            raise ValueError("foreign parent")
    order = tuple(TopologicalSorter(nodes).static_order())
    expected = {NAMESPACE + str(fid) for fid, _, _ in FAMILY_ROWS}
    if expected != {key for key in nodes if key.startswith(NAMESPACE)}:
        raise ValueError("official membership")
    return {k: nodes[k] for k in order if k.startswith(NAMESPACE)}


def _paths(graph: dict[str, tuple[str, ...]]) -> set[tuple[str, str]]:
    complete: dict[str, set[str]] = {}
    for key, parents in graph.items():
        raw = key.removeprefix(NAMESPACE)
        complete[key] = (
            {f"{path}->{raw}" for parent in parents for path in complete[parent]}
            if parents
            else {raw}
        )
    return {
        (k.removeprefix(NAMESPACE), p) for k, paths in complete.items() for p in paths
    }


def _compare_paths(
    actual: set[tuple[str, str]], expected: set[tuple[str, str]]
) -> None:
    if actual != expected:
        raise ValueError(f"path mismatch: {sorted(actual ^ expected)}")


def test_snapshot_round_trip_and_reversed_order() -> None:
    rows = _read_rows()
    schema = json.loads((EVIDENCE / "14849/node-id.schema.json").read_bytes())
    validator = Draft202012Validator(schema)
    for row in rows:
        validator.validate(row["stable_id"])
    assert (
        _canonical_hash(rows)
        == _canonical_hash(rows[::-1])
        == PASSPORT["canonical_csv_sha256"]
    )
    index = json.loads((REGISTRY / "manifest.json").read_bytes())
    assert index["canonical_csv_sha256"] == PASSPORT["canonical_csv_sha256"]
    kinds = {NAMESPACE + str(k): t for k, t, _ in FAMILY_ROWS}
    assert {r["stable_id"]: r["kind"] for r in rows if r["kind"]} == kinds
    graph = _graph(rows)
    expected = {
        NAMESPACE + str(fid): tuple(NAMESPACE + str(key) for key in sorted(parents))
        for fid, _, parents in FAMILY_ROWS
    }
    assert graph == _graph(rows[::-1]) == expected
    assert sum(len(ps) > 1 for ps in graph.values()) == 11
    with (ROOT / "reports/quality/taxonomy_family_exposure.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        references = {(r["family_id"], r["full_path"]) for r in csv.DictReader(stream)}
    paths = _paths(graph)
    assert len(paths) == 969
    _compare_paths(paths, references)
    counts = Counter(key for key, _ in paths)
    assert sum(n > 1 for n in counts.values()) == 96
    assert counts["953"] == counts["592"] == 2
    missing = next(pair for pair in references if pair[0] == "592")
    with pytest.raises(ValueError, match="592"):
        _compare_paths(paths - {missing}, references)


def test_catalog_disagreements_stay_visible() -> None:
    rows = _read_rows()
    by_id = {r["stable_id"]: r for r in rows}
    with (ROOT / "reports/quality/taxonomy_family_audit.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        audit = {r["family_id"]: r for r in csv.DictReader(stream)}
    assert len(audit) == 626
    for key, source in audit.items():
        prefix = "iuphar.family.aux:" if source["status"] == "AUX_ONLY" else NAMESPACE
        actual = by_id[prefix + key]
        for field in ("catalog_label", "decision", "owner", "reason"):
            assert actual[field] == source[field]
        assert actual["link_status"] == source["status"]
    assert sum(bool(r["catalog_label"]) for r in rows) == 626
    paths = _paths(_graph(rows))
    assert sum(k in audit for k, _ in paths) == 696
    slc = {k for k, path in paths if "863" in path.split("->")}
    assert len(slc) == 109 and slc - audit.keys() == {"1118", "1119"}
    conflicts = {k for k in slc & audit.keys() if audit[k]["catalog_label"] != "SLC"}
    controls = {k for k in audit if audit[k]["owner"] == "#14678"}
    assert (len(conflicts), len(controls), len(conflicts & controls)) == (44, 33, 24)
    assert {r["stable_id"] for r in rows if r["slc_path_review"]} == {
        NAMESPACE + k for k in conflicts | controls
    }
    assert all(
        by_id[NAMESPACE + k]["slc_path_review"] == "HOLD_PATH_LABEL_CONFLICT"
        for k in conflicts
    )
    for key in ("1132", "1134"):
        assert not by_id[NAMESPACE + key]["catalog_label"]


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("stable_id", "gtopdb.family:10", "identity"),
        ("release", "2026.3.2", "identity"),
        ("parent_ids", "gtopdb.family:999999", "foreign parent"),
        ("parent_ids", "iuphar.family.aux:971", "foreign parent"),
        ("parent_ids", "gtopdb.family:694|gtopdb.family:694", "repeated edge"),
    ],
)
def test_invalid_snapshot_rows_are_detected(field: str, value: str, error: str) -> None:
    rows = _read_rows()
    rows[0][field] = value
    assert _canonical_hash(rows) != PASSPORT["canonical_csv_sha256"]
    with pytest.raises(ValueError, match=error):
        _graph(rows)


def test_cycle_and_auxiliary_promotion_are_detected() -> None:
    rows = _read_rows()
    rows[0]["parent_ids"] = rows[0]["stable_id"]
    with pytest.raises(CycleError):
        _graph(rows)
    rows = _read_rows()
    aux = next(r for r in rows if r["stable_id"] == "iuphar.family.aux:971")
    aux["kind"] = "enzyme"
    with pytest.raises(ValueError, match="supplemental"):
        _graph(rows)


def test_required_leaf_cannot_disappear_or_move_to_auxiliary() -> None:
    rows = _read_rows()
    leaf = next(r for r in rows if r["stable_id"] == NAMESPACE + "1132")
    rows.remove(leaf)
    with pytest.raises(ValueError, match=r"official membership|foreign parent"):
        _graph(rows)
    rows.append(
        {**leaf, "stable_id": "iuphar.family.aux:1132", "parent_ids": "", "kind": ""}
    )
    with pytest.raises(ValueError, match=r"official membership|foreign parent"):
        _graph(rows)


def _history(journal: list[Row]) -> dict[tuple[str, str], str]:
    """Replay the versioned local test fixture, retaining past display names."""
    history: dict[tuple[str, str], str] = {}
    prior: dict[str, str] = {}
    retired: set[str] = set()
    for version in sorted({row["version"] for row in journal}):
        current = {}
        actions = [row for row in journal if row["version"] == version]
        for row in actions:
            key = row["key"]
            if key in retired or key in current:
                raise ValueError("reused key")
            if key in prior and row["axis"] != prior[key]:
                raise ValueError("changed axis")
            current[key] = row["axis"]
            history[version, key] = row["name"]
        retired.update(prior.keys() - current.keys())
        prior = current
    return history


def test_local_rename_and_retirement_use_stored_keys() -> None:
    journal = PASSPORT["synthetic_history"]
    validator = Draft202012Validator(
        json.loads((EVIDENCE / "14849/node-id.schema.json").read_bytes())
    )
    for entry in journal:
        validator.validate(entry["key"])
    history = _history(journal)
    key, other = journal[0]["key"], journal[1]["key"]
    assert key != other and history["v1", key] == history["v1", other]
    assert history["v1", key] != history["v2", key]
    assert history == _history(journal[::-1])
    with pytest.raises(ValueError, match="reused key"):
        _history([*journal, {**journal[1], "version": "v3"}])
    with pytest.raises(ValueError, match="changed axis"):
        _history(
            [
                {**row, "axis": "role"}
                if row["key"] == key and row["version"] == "v3"
                else row
                for row in journal
            ]
        )


def _verify_migrations(transitions: list[dict[str, Any]]) -> None:
    history = _history(PASSPORT["synthetic_history"])
    assert {t["kind"] for t in transitions} == {"rename", "merge", "split", "retire"}
    for item in transitions:
        old = set(item["from"])
        new = set(item["to"])
        assert all((item["before"], key) in history for key in old)
        assert all((item["after"], key) in history for key in new)
        if item["kind"] == "rename":
            assert old == new and len(old) == 1
            assert item["disposition"] == "retain"
        else:
            assert (len(old), len(new)) == {
                "merge": (2, 1),
                "split": (1, 2),
                "retire": (1, 0),
            }[item["kind"]]
            assert old.isdisjoint(new)
            assert item["disposition"] == "review"
            if item["selected_successor"] is not None:
                raise ValueError("automatic transfer")
            assert all((item["after"], key) not in history for key in old)
            assert all((item["before"], key) not in history for key in new)


def test_versioned_migrations_require_an_explicit_decision() -> None:
    transitions = PASSPORT["transitions"]
    _verify_migrations(transitions)
    forced = [
        {**t, "selected_successor": t["to"][0]} if t["kind"] == "split" else t
        for t in transitions
    ]
    with pytest.raises(ValueError, match="automatic transfer"):
        _verify_migrations(forced)
