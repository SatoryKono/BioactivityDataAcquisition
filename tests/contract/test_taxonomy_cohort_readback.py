"""TC-RF-220 historical readback for #14823, without qualification of a release."""

from __future__ import annotations

import asyncio
import csv
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from iuphar_target_class.taxonomy_cohort_profile import load_cohort_profile
from tests.contract._rf103_delta import (
    restore,
    roundtrip_gold,
    roundtrip_silver,
    snapshot,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "reports/evidence"
LEDGER = REPORT / "14814/readback.csv"
PREFIX = "chembl.target."


def _json(name):
    return json.loads((REPORT / name).read_bytes())


def _projection(profile, layer, row, prefix=""):
    return {k: row[prefix + k] for k in profile.fields(layer)}


def _gold(profile, source, silver, actual):
    row = restore(source, silver, actual)
    selection = _projection(profile, "gold", row)
    projected, decision = profile.project("gold", selection)
    assert decision.release == "NO_GO"
    assert projected == _projection(profile, "gold", source)
    return decision


async def _exercise(profile, archive, tmp_path):
    pins = _json("14830/manifest.json")["inputs"]
    expected = _json("14822/receipt.json")["target"]
    layers = {}
    for layer in ("silver", "gold"):
        source = archive / layer / "chembl/target"
        rows = snapshot(source, pins[layer], layer)
        projections = [_projection(profile, layer, row) for row in rows.values()]
        assert profile.replay(layer, projections) == expected[layer]
        assert profile.replay(layer, reversed(projections)) == expected[layer]
        layers[layer] = rows
    joined = await roundtrip_silver(tmp_path / "silver", layers["silver"])
    observed = [_projection(profile, "silver", r, PREFIX) for r in joined.values()]
    assert profile.replay("silver", observed) == expected["silver"]
    targets = layers["gold"]
    actual, rejected = await roundtrip_gold(tmp_path / "gold", targets)
    assert rejected == _json("14814/passport.json")["readback"]["rejected"]
    assert actual.keys() == targets.keys() - {
        key for group in rejected.values() for key in group
    }
    traces = Counter()
    digest = sha256()
    for key in sorted(actual):
        row = actual[key]
        decision = _gold(profile, targets[key], joined[key], row)
        traces[decision.decision] += 1
        digest.update(bytes.fromhex(decision.projection_sha256))
        with pytest.raises(ValueError, match="Composite Gold mismatch"):
            _gold(profile, targets[key], joined[key], dict(row, iuphar_class="invalid"))
        with pytest.raises(ValueError, match="unexpected projection"):
            profile.project(
                "gold",
                dict(_projection(profile, "gold", targets[key]), activation=None),
            )
    return {
        "silver": len(joined),
        "gold": len(actual),
        "rejected": rejected,
        "decisions": dict(traces),
        "projection_sha256": digest.hexdigest(),
    }


def _check_route(item, row):
    if not item.includes("silver"):
        assert row["target_stage"] == "bronze"
        assert row["composite_result"] == "NO_TARGET_SILVER"
    elif not item.includes("gold"):
        assert row["target_stage"] == "silver"
        assert row["composite_result"] == "SILVER_ONLY"
    else:
        assert row["target_stage"] == "gold"
        return row["composite_result"]
    return None


def _partitions(profile):
    passport = _json("14814/passport.json")
    assert sha256(LEDGER.read_bytes()).hexdigest() == passport["ledger_sha256"]
    with LEDGER.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    index = {row["target_id"]: row for row in rows}
    assert len(index) == len(rows) == len(profile.decisions) == 11055
    assert index.keys() == profile.decisions.keys()
    digest = sha256()
    decisions = Counter()
    rejected = {"channel_priority": [], "subclass": []}
    for key, item in sorted(profile.decisions.items()):
        row = index[key]
        assert item.release == "NO_GO"
        assert row["rf103_reason"] == (item.registry_reason or "OUTSIDE_RF101")
        status = _check_route(item, row)
        if status == "GOLD_READ":
            digest.update(bytes.fromhex(item.projection_sha256))
            decisions[item.decision] += 1
        elif status == "SUBCLASS_DRIFT":
            assert item.decision == "DENY_L2D"
            rejected["subclass"].append(key)
        elif status is not None:
            assert status == "CHANNEL_PRIORITY"
            assert item.decision == "PRESERVE_BASELINE"
            rejected["channel_priority"].append(key)
    assert rejected == passport["readback"]["rejected"]
    assert decisions == {"PRESERVE_BASELINE": 8159, "DENY_L2D": 954}
    return {
        "silver": sum(d.includes("silver") for d in profile.decisions.values()),
        "gold": sum(decisions.values()),
        "rejected": rejected,
        "decisions": dict(decisions),
        "projection_sha256": digest.hexdigest(),
    }


def test_complete_taxonomy_readback(tmp_path):
    profile = load_cohort_profile(ROOT)
    packet = _json("14823/passport.json")
    assert packet["inputs"] == {
        name: sha256((REPORT / name).read_bytes()).hexdigest()
        for name in (
            "14814/passport.json",
            "14814/readback.csv",
            "14821/receipt.json",
            "14822/profile.json",
            "14822/receipt.json",
            "14822/controls.json",
            "14830/manifest.json",
        )
    }
    assert packet["profile"] == profile.version
    assert packet["research_sha256"] == profile.research_sha256
    assert packet["technical"] == _partitions(profile)
    assert packet["release"] == "NO_GO"
    assert packet["unaccounted"] == []
    assert packet["providers"] == ["chembl"] and packet["enrichment"] == "partial"
    assert packet["gold_contract"] == _json("14814/passport.json")["composite_contract"]
    assert packet["blockers"] == _json("14821/receipt.json")["exclusions"]
    if folder := os.environ.get("BIOETL_RF220_TABLES"):
        observed = asyncio.run(_exercise(profile, Path(folder), tmp_path))
        assert observed == packet["technical"]


def test_taxonomy_readback_rejects_incomplete_and_unreviewed_rows():
    profile = load_cohort_profile(ROOT)
    controls = _json("14822/controls.json")
    for layer, rows in controls.items():
        with pytest.raises(ValueError, match="missing subjects"):
            profile.replay(layer, rows)
        with pytest.raises(ValueError, match="repeated subject"):
            profile.replay(layer, [rows[0], rows[0]])
        for row in rows:
            assert profile.project(layer, row)[0] == row
            for key in (
                "effective_subclasses",
                "iuphar_subclasses",
                "target_components",
                "target_class_profile_sha256",
            ):
                with pytest.raises(ValueError, match="unreviewed projection"):
                    profile.project(layer, {**row, key: "substituted"})
            with pytest.raises(ValueError, match="unexpected projection"):
                profile.project(layer, dict(row, activation=None))
