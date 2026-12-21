"""RF-207 technical readback. Only the optional full replay needs offline Delta."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import Counter

import pyarrow.dataset as ds
import pytest
from deltalake import DeltaTable

from bioetl.domain.types.gold_contracts_rejects import GoldContractValidationError
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from iuphar_target_class.component_role_readback import restore_links
from iuphar_target_class.enzyme_activity_profile import load_activity_profile
from tests.integration.composite.test_component_role_history import (
    PARTIAL,
    ROOT,
    _index,
    _project,
    _sha,
    _silver,
    _snapshot,
)

pytestmark = [pytest.mark.integration, pytest.mark.no_api]
EVIDENCE = ROOT / "reports/evidence"
PASSPORT = EVIDENCE / "14829/passport.json"
LEDGER = EVIDENCE / "14829/readback.csv"
ARCHIVE = ("RF215_GOLD", "RF215_SILVER")


def _read(rel):
    return json.loads((EVIDENCE / rel).read_bytes())


def _ids(keys):
    return hashlib.sha256("".join(k + "\n" for k in sorted(keys)).encode()).hexdigest()


def _activity(profile):
    meta = _read("14854/manifest.json")
    source = EVIDENCE / "14854/activity.csv"
    assert _sha(source) == meta["rows_sha256"]
    assert meta["gold"] == _read("14827/manifest.json")["gold"]
    with source.open(encoding="utf-8", newline="") as stream:
        rows = _index(list(csv.DictReader(stream)))
    assert len(rows) == 138 and rows.keys() < profile.bindings.keys()
    for k, row in rows.items():
        decision = profile.components.decisions[k]
        (component,) = decision.components
        assert (
            component.component_id,
            component.accession,
            component.description_sha256,
            decision.taxon,
        ) == (
            row["component_id"],
            row["accession"],
            row["description_sha256"],
            row["taxon"],
        )
        assert row["decision"] == "HOLD" and row["status"] == "unknown"
    return rows


def test_activity_passport():
    profile = load_activity_profile(ROOT)
    ec = _activity(profile)
    history = _read("14832/passport.json")
    group = history["gold_rejections"]
    ids = profile.bindings.keys()
    denied = set(group["channel_priority"])
    assert len(ids) == 977 and len(denied) == 4 and denied < ec.keys()
    assert ids.isdisjoint(group["projected_subclasses"])
    assert ids.isdisjoint(history["candidate_replay_rejections"])
    accepted = ids - denied
    assert len(accepted) == 973 and len(ec.keys() & accepted) == 134
    assert all(profile.bindings[k].disposition == "HOLD" for k in denied)
    with LEDGER.open(encoding="utf-8", newline="") as stream:
        records = csv.reader(stream)
        assert next(records) == [
            "target_id",
            "packet",
            "row",
            "decision",
            "reason",
            "ec_sha256",
            "ec_review",
            "ec_reason",
            "silver",
            "gold",
            "gold_refusal",
            "target_sha256",
        ]
        for k, record in zip(sorted(ids), records, strict=True):
            binding = profile.bindings[k]
            e = ec.get(k, {})
            assert record == [
                k,
                binding.packet,
                str(binding.position),
                binding.disposition,
                binding.reason,
                e.get("evidence_sha256", ""),
                e.get("decision", ""),
                e.get("reason", ""),
                "PASS",
                "REJECT" if k in denied else "PASS",
                "channel_priority" if k in denied else "",
                binding.gold_sha256,
            ]
    assert json.loads(PASSPORT.read_bytes()) == {
        "issue": 14829,
        "parent": 14654,
        "base": "5abfe9eaa5694eddd7508e5e2c9951faa80cdc3f",
        "inputs": history["inputs"],
        "version": profile.version,
        "schema": history["composite_gold_contract"],
        "scope": "isolated historical 005 ChEMBL only",
        "target": _read("14828/receipt.json"),
        "silver": len(ids),
        "gold": len(accepted),
        "rejections": sorted(denied),
        "ec": len(ec),
        "ec_restored": len(ec.keys() & accepted),
        "fields": {"target": 22, "qualified_silver": 21, "composite_gold": 16},
        "decisions_read": dict(
            Counter(profile.bindings[k].disposition for k in accepted)
        ),
        "scientific_acceptance": False,
        "production_admitted": False,
        "review": "technical only",
        "file_sha256": _sha(LEDGER),
        "verified_ids_sha256": _ids(accepted),
        "inputs_sha256": {
            f: _sha(EVIDENCE / f)
            for f in (
                "14827/manifest.json",
                "14828/profile.json",
                "14828/receipt.json",
                "14854/activity.csv",
                "14854/manifest.json",
                "14832/passport.json",
            )
        },
    }


def _controls(profile):
    controls = _read("14828/controls.json")
    case = next(row for row in controls if row["target_id"] == "CHEMBL4105969")
    assert profile.project(case)[1].reason == "complex_only"
    assert case["effective_subclasses"] == '["Ligase"]'
    other = next(row for row in controls if row["target_id"] != "CHEMBL4105969")
    for key, value in (
        ("taxonomy_id", -1),
        ("target_components", other["target_components"]),
        ("target_subgroup", "catalytic"),
        ("ec_evidence", "{}"),
        ("effective_subclasses", "[]"),
        ("target_class_profile_sha256", "0" * 64),
    ):
        assert case[key] != value
        with pytest.raises(ValueError):
            profile.project({**case, key: value})
    with pytest.raises(ValueError, match="duplicate"):
        profile.replay([case, case])
    with pytest.raises(ValueError, match="incomplete"):
        profile.replay(controls)


def _subset(table, columns, ids):
    selection = table.to_pyarrow_dataset().to_table(
        columns=sorted(columns), filter=ds.field("target_id").isin(sorted(ids))
    )
    result = _index(selection.to_pylist())
    assert result.keys() == ids
    return result


async def _strict(root, projected, schema, denied):
    for key in denied:
        assert projected[key]["effective_source"] == "channel_priority"
        writer = GoldWriter(base_path=root / key, logger=NoOpLogger())
        with pytest.raises(
            GoldContractValidationError, match="effective_source"
        ) as caught:
            await writer.write_gold_merged(
                "composite/target", [projected[key]], schema=schema
            )
        assert caught.value.original.schema.name == "effective_source"
        assert not (root / key / "composite/target/_delta_log").exists()
    writer = GoldWriter(base_path=root / "gold", logger=NoOpLogger())
    accepted = projected.keys() - denied
    await writer.write_gold_merged(
        "composite/target", [projected[k] for k in sorted(accepted)], schema=schema
    )
    table = DeltaTable(root / "gold/composite/target")
    actual = _index(table.to_pyarrow_dataset().to_table().to_pylist())
    assert actual.keys() == accepted
    return actual


async def _physical(profile, root):
    passport = json.loads(PASSPORT.read_bytes())
    ec = _activity(profile)
    ids = profile.bindings.keys()
    silver, gold = _snapshot("silver"), _snapshot("gold")
    fields = set(profile.columns)
    sf = fields - {"_is_current"}
    schema = resolve_composite_target_gold_schema(passport["schema"]).to_schema()
    gf = fields & schema.columns.keys()
    assert (len(fields), len(sf), len(gf)) == (22, 21, 16)
    common = {f.name for f in gold.schema().fields} & schema.columns.keys()
    source = _subset(
        gold, fields | common | {"component_accessions", "content_hash"}, ids
    )
    standalone = _subset(silver, sf | {"content_hash"}, ids)
    target = {k: {f: row[f] for f in fields} for k, row in source.items()}
    assert profile.replay(reversed(list(target.values()))) == passport["target"]
    for k, row in source.items():
        assert row["_is_current"] is True
        assert all(standalone[k][f] == row[f] for f in sf)
        if k in ec:
            assert (
                hashlib.sha256(row["ec_evidence"].encode()).hexdigest()
                == ec[k]["evidence_sha256"]
            )
    joined = await _silver(root, list(standalone.values()))
    assert joined.keys() == ids
    forwarded = [
        {**row, **{f: joined[k]["chembl.target." + f] for f in sf}}
        for k, row in source.items()
    ]
    projected = _index(_project(forwarded, schema))
    assert projected.keys() == ids
    actual = await _strict(root, projected, schema, set(passport["rejections"]))
    assert _ids(actual) == passport["verified_ids_sha256"]
    for k, row in actual.items():
        assert all(row[f] == x for f, x in PARTIAL.items())
        assert restore_links(profile.components, source[k], joined[k], row) == {}
        restored = {
            **{f: row[f] for f in gf},
            **{f: joined[k]["chembl.target." + f] for f in sf - gf},
            "_is_current": source[k]["_is_current"],
        }
        assert restored == target[k]
        assert profile.project(restored) == (target[k], profile.bindings[k])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode", ["controls"] + (["delta"] if any(os.getenv(key) for key in ARCHIVE) else [])
)
async def test_activity_readback(mode, tmp_path):
    profile = load_activity_profile(ROOT)
    if mode == "controls":
        _controls(profile)
    else:
        assert all(os.getenv(key) for key in ARCHIVE), (
            "both archived Target tables are required"
        )
        await _physical(profile, tmp_path)
