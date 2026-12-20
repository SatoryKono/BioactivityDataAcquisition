"""Reproduce the RF-220 cohort disposition independently of release qualification."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from iuphar_target_class.component_role_profile import load_component_role_profile
from iuphar_target_class.taxonomy_profile import load_historical_profile

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]
R = ROOT / "reports/evidence"
OUT = R / "14821"
COLUMNS = (
    "target_id",
    "entity_id",
    "taxonomy_id",
    "target_components",
    "effective_class",
    "effective_subclasses",
    "primary_component_id",
    "iuphar_class",
    "iuphar_subclasses",
    "target_class_profile_sha256",
)
PIN = "1ef0b426a4d5ab2944bbdddc53ab347cbeacdfe3dd67862efe528ba0e8b5a619"
RECEIPT = "23cd0b10b9b81e15f823a20a9f4930c9e724f084dd18b64d62f0686fdb45cf98"
GOLD = "GOLD"
QUARANTINE = "quarantine:INVALID_DATA"
type Record = dict[str, Any]
type Row = dict[str, str]


def _json(path: Path) -> Record:
    data = json.loads(path.read_bytes())
    assert isinstance(data, dict)
    return data


def _csv(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _keys(ids: list[str]) -> str:
    assert len(ids) == len(set(ids))
    return sha256(("\n".join(sorted(ids)) + "\n").encode()).hexdigest()


def _selection() -> Record:
    assert _digest(OUT / "selection.json") == PIN
    spec = _json(OUT / "selection.json")
    for name, digest in spec["input_sha256"].items():
        assert _digest(R / name) == digest, name
    return spec


def _routes() -> Row:
    routes = _json(R / "14806/input-manifest.json")["historical_routes"]
    result: Row = {}
    for name, group in routes.items():
        keys = group["target_ids"]
        assert _keys(keys) == group["sha256"] and len(keys) == group["count"]
        assert not result.keys() & set(keys)
        result.update(dict.fromkeys(keys, name))
    return result


def _reviewed(gold: set[str]) -> dict[str, Row]:
    decisions = _csv(R / "14812/eligibility.csv")
    indexed = {r["target_id"]: r for r in decisions}
    assert len(indexed) == len(decisions) == 979 and set(indexed) <= gold
    cases = _json(R / "14861/regression.json")["cases"]
    assert {k for k, v in indexed.items() if v["scope"] == "L2C_REPLAY"} == set(cases)
    profile = load_historical_profile(ROOT)
    assert len(profile.entries) == len(cases) == 6
    for raw in profile.entries.values():
        decision = json.loads(raw)
        key = decision["key"]["target_id"]
        row = indexed[key]
        assert (
            row["decision_id"] == decision["decision_id"] == cases[key]["decision_id"]
        )
        assert row["bound_decision_sha256"] == decision["decision_sha256"]
        assert row["reason"] == decision["reason"] == cases[key]["reason"]
    assert all(
        d["l2d_admission"] == "DENIED" and d["credited_gain"] == "0" for d in decisions
    )
    return indexed


def _axes(gold: set[str]) -> Row:
    axes = _json(R / "14855/passport.json")
    result: Row = {}
    for axis, count in (("membership", 38), ("function", 2), ("activity", 138)):
        group = axes[axis]
        assert (
            len(group) == count
            and set(group) <= gold
            and not result.keys() & group.keys()
        )
        for key, entry in group.items():
            if axis == "membership":
                assert entry["decision"] == "KEEP_MEMBERSHIP_ONLY"
                reason = entry["decision"]
            elif axis == "function":
                assert entry["decision"] == "HOLD"
                reason = "|".join(entry["hold"])
            else:
                assert entry["decision"] == "HOLD" and entry["status"] == "unknown"
                reason = entry["reason"]
            result[key] = axis + "/" + reason
    return result


def _disposition(route: str, review: Row) -> str:
    if route == QUARANTINE:
        return "KEEP_QUARANTINE"
    if route != GOLD:
        return "SILVER_ONLY"
    if review:
        return "DENY_L2D"
    return "PRESERVE_BASELINE"


def _expected() -> dict[str, Row]:
    routes = _routes()
    profile = load_component_role_profile(ROOT)
    assert profile.decisions.keys() == routes.keys()
    gold = {t for t, v in routes.items() if v == GOLD}
    reviews = _reviewed(gold)
    axes = _axes(gold)
    channels = _json(R / "14857/mapping.json")["decisions"]
    observations = {c["target_id"]: c["result"] for c in channels}
    assert len(observations) == len(channels) == 83 and set(observations) <= gold
    result = {}
    for key, role in profile.decisions.items():
        route = routes[key]
        expected_stage = (
            "gold" if route == GOLD else "bronze" if route == QUARANTINE else "silver"
        )
        assert role.stage == expected_stage and not role.reviews
        review = reviews.get(key, {})
        result[key] = {
            "target_id": key,
            "component_record": role.source,
            "route": route,
            "role_hold": role.reason,
            "registry_scope": review.get("scope", ""),
            "registry_reason": review.get("reason", ""),
            "rf214": axes.get(key, ""),
            "rf216_disabled": observations.get(key, ""),
            "decision": _disposition(route, review),
            "release": "NO_GO",
        }
    return result


def _reconcile(rows: list[Row], expected: dict[str, Row]) -> None:
    assert len(rows) == len(expected)
    remaining = set(expected)
    for row in rows:
        key = row["target_id"]
        assert key in remaining, key
        remaining.remove(key)
        actual = row.copy()
        digest = actual.pop("projection_sha256")
        assert len(digest) == (0 if row["route"] == QUARANTINE else 64)
        assert actual == expected[key], key
    assert not remaining


def _dictionary() -> dict[tuple[str, str], Row]:
    rows = _csv(R / "14846/dictionary.csv")
    index = {(x["parent"], x["label"]): x for x in rows}
    assert len(index) == len(rows) == 144
    assert Counter(r["decision"] for r in rows) == {"KEEP_EXACT": 67, "HOLD": 77}
    return index


def _projection(row: Record, dictionary: dict[tuple[str, str], Row]) -> str:
    for field in ("effective", "iuphar"):
        labels = json.loads(row[field + "_subclasses"] or "[]")
        assert isinstance(labels, list) and len(labels) == len(set(labels))
        for label in labels:
            lookup = dictionary[(row[field + "_class"], label)]
            assert lookup["decision"] == "KEEP_EXACT"
            assert int(lookup["effective" if field == "effective" else "official"]) > 0
    taxon = row.get("taxonomy_id")
    if isinstance(taxon, float):
        assert taxon.is_integer()
        row = {**row, "taxonomy_id": int(taxon)}
    content = json.dumps(
        row, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return sha256(content.encode()).hexdigest()


def _physical(root: Path) -> dict[str, str]:
    from deltalake import DeltaTable

    spec = _selection()
    routes = _routes()
    components = load_component_role_profile(ROOT)
    dictionary = _dictionary()
    result: Row = {}
    for layer in ("silver", "gold"):
        table_spec = spec["physical"][layer]
        directory = root / layer / "chembl/target"
        table = DeltaTable(str(directory), version=table_spec["version"])
        assert table.metadata().id == table_spec["delta_id"]
        assert [Path(f).name for f in table.file_uris()] == [table_spec["file"]]
        (part,) = directory.rglob(table_spec["file"])
        assert _digest(part) == table_spec["file_sha256"]
        names = list(COLUMNS)
        if layer == "gold":
            names.append("_is_current")
        rows = table.to_pyarrow_table(columns=names).to_pylist()
        keys = [r["target_id"] for r in rows]
        assert (
            len(keys) == table_spec["rows"]
            and _keys(keys) == table_spec["sorted_ids_lf"]
        )
        assert set(keys) == {
            k
            for k, v in routes.items()
            if (v == GOLD if layer == "gold" else v != QUARANTINE)
        }
        for row in rows:
            key = row["target_id"]
            assert row["target_class_profile_sha256"] == table_spec["profile_sha256"]
            if layer == "gold":
                assert row.pop("_is_current") is True
                checked = components.project(row)
                assert not checked.component_role_refs and checked.row == row
                assert result[key] == _projection(row, dictionary), key
            else:
                result[key] = _projection(row, dictionary)
    return result


def test_cohort_replays_without_assuming_a_qualified_candidate() -> None:
    spec = _selection()
    assert _digest(OUT / "receipt.json") == RECEIPT
    receipt = _json(OUT / "receipt.json")
    assert receipt["selection_sha256"] == PIN and receipt["columns"] == list(COLUMNS)
    assert receipt["decision"] == "NO_GO" and receipt["evaluation"] == "NOT_RUN"
    assert spec["candidate"] is None and spec["release_sha256"] is None
    assert (
        not spec["release_authorized"]
        and not spec["admitted_axes"]
        and not spec["l3a_operations"]
    )
    binding = _json(R / "14859/profile-binding.json")
    assert binding["research_sha256"] == spec["research_sha256"]
    assert spec["legacy"] == binding["binding"]["legacy"]
    assert (
        binding["binding"]["catalog_application"]
        == spec["catalog_application"]
        == "DISABLED"
    )
    assert (
        binding["binding"]["gating"]["enabled"] is spec["activation_enabled"] is False
    )
    assert _json(R / "14858/passport.json")["axis_enabled"] is False
    assert (
        _json(R / "14861/regression.json")["research_sha256"] == spec["research_sha256"]
    )
    assert (
        _json(R / "14861/regression.json")["snapshot_sha256"]
        == spec["legacy"]["snapshot"]["sha256"]
    )
    assert not binding["release_authorized"] and binding["acceptance"] is None
    rows = []
    for name, digest in receipt["packets"].items():
        packet = _csv(OUT / name)
        assert all(row["component_record"].startswith(name + "#") for row in packet)
        assert _digest(OUT / name) == digest
        rows.extend(packet)
    assert not receipt["unexamined_ids"]
    assert set(receipt["exclusions"]) == {
        "NO_CANDIDATE",
        "NO_INDEPENDENT_REFERENCE",
        "NO_COMPLETE_COMPOSITE_REPLAY",
        "NO_RECOVERY_RECEIPT",
    }
    assert len(receipt["packets"]) == 12 and len(rows) == 11055
    _reconcile(rows, _expected())
    assert Counter(row["decision"] for row in rows) == {
        "KEEP_QUARANTINE": 341,
        "SILVER_ONLY": 1572,
        "DENY_L2D": 979,
        "PRESERVE_BASELINE": 8163,
    }
    assert (
        _keys([x["target_id"] for x in rows])
        == spec["physical"]["bronze"]["sorted_ids_lf"]
    )
    assert len(_dictionary()) == 144


def test_read_actual_silver_and_gold() -> None:
    location = os.environ.get("BIOETL_RF220_TABLES")
    if not location:
        pytest.skip("archived Silver v24 and Gold v13 are external")
    recorded = {
        row["target_id"]: row["projection_sha256"]
        for name in _json(OUT / "receipt.json")["packets"]
        for row in _csv(OUT / name)
        if row["projection_sha256"]
    }
    assert _physical(Path(location)) == recorded


@pytest.mark.parametrize(
    "change",
    [
        {"route": GOLD},
        {"decision": "APPROVE"},
        {"release": "GO"},
        {"role_hold": "CATALYSIS"},
        {"registry_reason": "ACCEPT"},
        {"rf214": "function/positive"},
        {"rf216_disabled": "enabled"},
        {"component_record": "wrong#2"},
        {"projection_sha256": "f" * 64},
    ],
)
def test_reject_transfer_or_readmission(change: Row) -> None:
    row = {
        "target_id": "test",
        "route": QUARANTINE,
        "decision": "KEEP_QUARANTINE",
        "role_hold": "BRONZE_ONLY",
        "component_record": "packet#1",
        "registry_reason": "",
        "rf214": "",
        "rf216_disabled": "",
        "release": "NO_GO",
    }
    with pytest.raises(AssertionError):
        _reconcile([{**row, "projection_sha256": "", **change}], {"test": row})


def test_silent_loss_and_equal_count_substitution_fail() -> None:
    expected = {k: {"target_id": k, "route": GOLD} for k in ("a", "b")}
    row = {**expected["a"], "projection_sha256": "f" * 64}
    for actual in ([row], [row, row]):
        with pytest.raises(AssertionError):
            _reconcile(actual, expected)


def test_changed_projection_or_held_alias_cannot_match() -> None:
    row = {
        "effective_class": "A",
        "effective_subclasses": '["T"]',
        "iuphar_subclasses": None,
    }
    dictionary = {("A", "T"): {"decision": "KEEP_EXACT", "effective": "1"}}
    assert _projection(row, dictionary) != _projection(
        {**row, "effective_subclasses": "[]"}, dictionary
    )
    assert _projection({**row, "taxonomy_id": 10116.0}, dictionary) == _projection(
        {**row, "taxonomy_id": 10116}, dictionary
    )
    with pytest.raises(AssertionError):
        _projection({**row, "taxonomy_id": 10116.5}, dictionary)
    dictionary[("A", "T")]["decision"] = "HOLD"
    with pytest.raises(AssertionError):
        _projection(row, dictionary)
