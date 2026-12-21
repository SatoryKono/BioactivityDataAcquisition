"""RF-104 regression on unchanged Target v13 and isolated Composite Gold v1.7."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest
from deltalake import DeltaTable

from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from iuphar_target_class.addressed_profile import GOLD_FIELDS, fingerprint
from iuphar_target_class.reviewed_profile import load_other_protein_profile
from tests.integration.composite.test_receptor_gold_readback import _project

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "reports/evidence"
PASSPORT = DATA / "14826/passport.json"
OFFICIAL = '["Other protein targets"]'


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _check_sources(packet, profile):
    for name, digest in packet["inputs"].items():
        assert sha256((DATA / name).read_bytes()).hexdigest() == digest
    bound = {r["target_id"]: r for r in _csv(DATA / "14813/readback.csv")}
    registry = {
        r["target_id"]: r
        for r in _csv(DATA / "14782/decisions-979.csv")
        if r["parent"] == "Other Protein Target"
    }
    assert {i for i, r in registry.items() if r["in_l2c"] == "1"} == set(
        packet["historical"]
    )
    assert len(registry) == 501 and len(packet["historical"]) == 5
    assert len({r["approved_label"] for r in registry.values()}) == 37
    assert len({a.record["approved_label"] for a in profile.reviews.values()}) == 36
    assert len(profile.reviews) == 496
    assert packet["decisions"] == {
        key: [bound[key]["prior_sha256"], bound[key]["reason"]]
        for key in profile.reviews
    }
    assert Counter(item[1] for item in packet["decisions"].values()) == {
        "RF115_NOT_FROZEN": 402,
        "RF102_PARENT_HOLD": 84,
        "RF102_FLAGS": 10,
    }
    assert Counter(a.record["reason"] for a in profile.reviews.values()) == {
        "source_unavailable": 474,
        "direct_provider_family_type": 21,
        "parent_class_unconfirmed": 1,
    }
    for key in profile.reviews:
        assert bound[key]["l2d_admission"] == "DENIED"
        assert bound[key]["writes"] == "0"
    return registry


def _check_controls(packet, registry):
    controls = packet["controls"]
    probes = packet["probes"]
    assert len(controls) == len({r[0] for r in controls}) == 74
    assert len(probes) == len({r[0] for r in probes}) == 37
    assert set(registry).isdisjoint(r[0] for r in controls)
    assert Counter(r[2] for r in controls) == {r[2]: 2 for r in probes}
    assert {k for k, anchor, _ in controls if anchor == "CHEMBL4680035"} == {
        "CHEMBL4523435",
        "CHEMBL3334416",
    }
    for _, key, family in controls + probes:
        assert registry[key]["approved_label"] == family


def _verify_control_inputs(folder, packet):
    samples = folder / "outside-controls-v2.csv"
    scenarios = folder / "synthetic-spec-v2.csv"
    assert sha256(samples.read_bytes()).hexdigest() == packet["controls_sha256"]
    assert sha256(scenarios.read_bytes()).hexdigest() == packet["scenarios_sha256"]
    assert packet["controls"] == [
        [r["target_id"], r["anchor_id"], r["anchor_label"]]
        for r in _csv(samples)
        if r["anchor_parent"] == "Other Protein Target"
    ]
    assert packet["probes"] == [
        [r["scenario_id"], r["anchor_id"], r["family"]]
        for r in _csv(scenarios)
        if r["mutation"] == "domain_only"
    ]


def _physical_tables(root, ids, packet):
    pins = json.loads((DATA / "14830/manifest.json").read_bytes())["inputs"]
    tables = {}
    for layer in ("silver", "gold"):
        pin = pins[layer]
        path = root / layer / "chembl/target"
        table = DeltaTable(path, version=pin["version"])
        assert table.metadata().id == pin["delta_id"]
        (uri,) = table.file_uris()
        part = Path(uri).resolve()
        assert part.is_relative_to(path.resolve()) and part.name == pin["file"]
        assert sha256(part.read_bytes()).hexdigest() == pin["file_sha256"]
        fields = [k for k in GOLD_FIELDS if layer == "gold" or k != "_is_current"]
        batch = table.to_pyarrow_dataset().to_table(columns=fields)
        keys = batch.column("target_id").to_pylist()
        assert len(keys) == len(set(keys)) == pin["rows"]
        assert (
            sha256("".join(k + "\n" for k in sorted(keys)).encode()).hexdigest()
            == pin["sorted_ids_lf"]
        )
        tables[layer] = {
            r["target_id"]: r for r in batch.to_pylist() if r["target_id"] in ids
        }
    assert packet["snapshot"] == {
        "part_sha256": pins["gold"]["file_sha256"],
        **{k: pins["gold"][k] for k in ("version", "delta_id", "profile_sha256")},
    }
    assert tables["silver"].keys() == tables["gold"].keys() == ids
    for key, original in tables["silver"].items():
        assert all(tables["gold"][key][k] == v for k, v in original.items())
    return tables["gold"]


async def _read_back(rows, tmp_path):
    schema = resolve_composite_target_gold_schema("1.7.0").to_schema()
    public = set(GOLD_FIELDS) & schema.columns.keys()
    writer = GoldWriter(base_path=tmp_path, logger=NoOpLogger())
    projected = _project(reversed(list(rows.values())), schema)
    await writer.write_gold_merged("composite/target", projected, schema=schema)
    table = DeltaTable(tmp_path / "composite/target", version=0)
    batch = table.to_pyarrow_dataset().to_table().to_pylist()
    observed = {r["target_id"]: r for r in batch}
    assert len(batch) == len(rows) and observed.keys() == rows.keys()
    restored = {}
    for key, row in rows.items():
        assert all(observed[key][k] == row[k] for k in public)
        restored[key] = {
            k: observed[key][k] if k in public else row[k] for k in GOLD_FIELDS
        }
    return restored


def _challenge(profile, key, row, packet):
    result = profile.project(key, row)
    assert [fingerprint(row), result.readback.reason] == packet["decisions"][key]
    assert result.readback.l2d_admission == "DENIED"
    assert row["effective_subclasses"] == row["iuphar_subclasses"]
    proposed = result.assessment.record["approved_label"]
    changes = [
        {"effective_subclasses": json.dumps([proposed])},
        {"iuphar_subclasses": '["incorrect"]'},
        {"target_subclass_evidence": '{"basis":"domain_only"}'},
    ]
    if row["effective_subclasses"] == OFFICIAL:
        changes.append(
            {"effective_subclasses": json.dumps(["Other protein targets", proposed])}
        )
    for change in changes:
        with pytest.raises(ValueError, match="unverified"):
            profile.project(key, {**row, **change})


def _no_transfer(profile, rows, packet):
    for key, anchor, _ in packet["controls"]:
        assert profile.addressed.project(anchor, rows[key]).identity == "MISMATCHED"
        with pytest.raises(KeyError):
            profile.project(key, rows[key])
    for _, key, _ in packet["probes"]:
        altered = {**rows[key], "target_subclass_evidence": '{"basis":"domain_only"}'}
        assert profile.addressed.project(key, altered).identity == "MISMATCHED"
    for key in packet["historical"]:
        with pytest.raises(KeyError):
            profile.project(key, rows[key])


@pytest.mark.asyncio
async def test_reviewed_other_protein_readback(tmp_path: Path) -> None:
    packet = json.loads(PASSPORT.read_bytes())
    profile = load_other_protein_profile(ROOT)
    registry = _check_sources(packet, profile)
    _check_controls(packet, registry)
    if controls := os.environ.get("RF104_CONTROLS"):
        _verify_control_inputs(Path(controls), packet)
    connected = json.loads((DATA / "14825/connection.json").read_bytes())
    source = connected["examples"]
    assert len(source) == 5 and "CHEMBL1075127" in source
    if archive := os.environ.get("RF104_OUTPUT"):
        ids = registry.keys() | {r[0] for r in packet["controls"]}
        source = _physical_tables(Path(archive), ids, packet)
    restored = await _read_back(source, tmp_path)
    for key in restored.keys() & profile.reviews.keys():
        _challenge(profile, key, restored[key], packet)
    if archive:
        assert len(restored) == 575
        reviewed = [restored[k] for k in profile.reviews]
        assert profile.replay(reviewed) == profile.replay(reversed(reviewed))
        assert Counter(r["effective_subclasses"] for r in reviewed) == {
            "[]": 475,
            OFFICIAL: 21,
        }
        _no_transfer(profile, restored, packet)
