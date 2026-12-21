"""RF-210. Exercise physical rollback of historical rows, never an L3A operation."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import pyarrow as pa
import pyarrow.dataset as ds
import pytest
from deltalake import DeltaTable, write_deltalake

from bioetl.application.composite.helpers.target_classification_features import (
    project_gold_classification_frame,
)
from bioetl.domain.contracts.gold.composite_target_v170 import (
    CompositeTargetGoldSchemaV170,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.storage.gold_writer import GoldWriter
from tests.contract import test_l3a_qualification as qual
from tests.contract._rf103_delta import restore, roundtrip_silver, snapshot

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
BASE = "2a14d88d822677d4ad43f63b556c065ad47ca3bd"
INPUT = "9ed38efd620ad0ea7767f215ab1aa441e463e36341d4a2075b281b0fcedbc5ee"
OUTPUT = qual.ROOT / "14841/rollback.json"
PATHS = (
    "silver/chembl/target",
    "gold/chembl/target",
    "silver/composite/target",
    "gold/composite/target",
)
PREFIX = "chembl.target."


def _source():
    return json.loads(qual._verified(qual.REPORT, INPUT, lf=True))


def _key(name):
    return (PREFIX if name == PATHS[2] else "") + "target_id"


def _index(rows, field):
    result = {row[field]: row for row in rows}
    qual._require(len(rows) == len(result) and all(result), "invalid keys")
    return result


def _fingerprint(rows):
    # Include stored business hashes AND actual values. Compare technical fields
    # separately within this execution, without publishing temporary timestamps.
    columns = {
        name
        for name in next(iter(rows.values()))
        if name.removeprefix(PREFIX)
        in (*qual.FIELDS, "content_hash", "_is_current", "uniprot_accession")
    }
    data = [[k, {f: rows[k][f] for f in columns}] for k in sorted(rows)]
    return qual._digest(qual._canonical(data))


async def _seed_history(root):
    if not __debug__:
        raise RuntimeError("run with assertions enabled")
    source = _source()
    appendix, selected = qual._cohort()
    pins = source["coordinator_sha256"]
    qual._verify_coordinator(
        Path(os.environ[qual.ARCHIVE[0]]), pins, appendix, selected
    )
    sources = {}
    for name, layer, env in zip(
        PATHS[:2], ("silver", "gold"), qual.ARCHIVE[1:], strict=True
    ):
        path = Path(os.environ[env])
        pin = source["inputs"][layer]
        sources[layer] = snapshot(path, pin, layer)
        table = DeltaTable(path, version=pin["version"])
        rows = table.to_pyarrow_dataset().to_table(
            filter=ds.field("target_id").isin(list(selected))
        )
        write_deltalake(root / name, rows)
    checks = qual._historical(sources["silver"], sources["gold"], selected)
    qual._require(
        qual._report(selected, pins, checks) == source, "qualification changed"
    )
    silver, gold = (
        {k: records[k] for k in selected}
        for records in (sources["silver"], sources["gold"])
    )
    joined = await roundtrip_silver(root / "silver", silver)
    schema = CompositeTargetGoldSchemaV170.to_schema()
    projected = []
    for row in gold.values():
        accessions = json.loads(row["component_accessions"])
        projected.append(
            {
                **{k: v for k, v in row.items() if k in schema.columns},
                "_source_providers": '["chembl"]',
                "_enrichment_status": "partial",
                "uniprot_accession": accessions[0] if len(accessions) == 1 else None,
            }
        )
    frame = project_gold_classification_frame(
        pl.DataFrame(projected, infer_schema_length=None), schema
    )
    writer = GoldWriter(base_path=root / "gold", logger=NoOpLogger())
    await writer.write_gold_merged("composite/target", frame.to_dicts(), schema=schema)
    actual = _read(root, PATHS[3])
    for key in selected:
        restore(gold[key], joined[key], actual[key])
    return (silver, gold, joined, _index(frame.to_dicts(), "target_id"))


def _seed_fixture(root):
    expected = []
    for name in PATHS:
        rows = [
            {
                _key(name): f"sample-{i}",
                "effective_subclasses": '["a","b"]',
                "content_hash": str(i),
            }
            for i in range(29)
        ]
        write_deltalake(root / name, pa.Table.from_pylist(rows))
        expected.append(_index(rows, _key(name)))
    return expected


def _read(root, name):
    table = DeltaTable(root / name)
    return _index(table.to_pyarrow_dataset().to_table().to_pylist(), _key(name))


def _check(expected, actual):
    qual._require(expected.keys() == actual.keys(), "key coverage changed")
    for key, row in expected.items():
        qual._require(
            all(f in actual[key] and actual[key][f] == v for f, v in row.items()),
            "row changed",
        )


class _Interrupted(RuntimeError):
    """Forced failure before the next table or the final receipt."""


def _pinned(root, name, identity, version):
    table = DeltaTable(root / name)
    qual._require(
        table.metadata().id == identity and table.version() == version,
        "wrong table or version",
    )
    return table


def _interrupt(root, pins, versions, count):
    for name in PATHS[:count]:
        # Only disposable copies created by _exercise. No classification edits.
        _pinned(root, name, pins[name], versions[name]).delete()
    raise _Interrupted


def _check_restore(history, target, current):
    # DeltaTable.history returns a list or an iterator depending on delta-rs.
    (last,) = history
    qual._require(
        last["operation"] == "RESTORE"
        and last["version"] == current
        and int(last["operationParameters"]["version"]) == target,
        "wrong restore",
    )


def _exercise(mode):
    with TemporaryDirectory(prefix="rf210-") as tmp:
        root = Path(tmp)
        seeds = (
            asyncio.run(_seed_history(root))
            if mode == "archive"
            else _seed_fixture(root)
        )
        pins = {name: DeltaTable(root / name).metadata().id for name in PATHS}
        qual._require(len(set(pins.values())) == 4, "not four independent tables")
        originals = {}
        for name, rows in zip(PATHS, seeds, strict=True):
            actual = _read(root, name)
            _check(rows, actual)
            qual._require(
                len(actual) == 29 and actual.keys() == seeds[0].keys(), "wrong cohort"
            )
            originals[name] = actual
        receipt = {name: _fingerprint(rows) for name, rows in originals.items()}
        versions = dict.fromkeys(PATHS, 0)
        checkpoints = []
        for count in (1, 3, 4):
            before = versions.copy()
            with pytest.raises(_Interrupted):
                _interrupt(root, pins, before, count)
            failed = {}
            for name in PATHS:
                changed = name in PATHS[:count]
                failed[name] = before[name] + int(changed)
                _pinned(root, name, pins[name], failed[name])
                _check({} if changed else originals[name], _read(root, name))
            for name in reversed(PATHS[:count]):
                table = _pinned(root, name, pins[name], failed[name])
                table.restore(before[name])
                versions[name] += 2
            after = {}
            for name in PATHS:
                table = _pinned(root, name, pins[name], versions[name])
                if name in PATHS[:count]:
                    _check_restore(table.history(1), before[name], versions[name])
                rows = _read(root, name)
                _check(originals[name], rows)
                after[name] = _fingerprint(rows)
            qual._require(receipt == after, "business hash changed")
            checkpoints.append(
                {
                    "writes_before_fault": count,
                    "before": before,
                    "interrupted": failed,
                    "restored": versions.copy(),
                    "readback_sha256": after,
                }
            )
        return {"original_sha256": receipt, "checkpoints": checkpoints}


def _report(run):
    source = _source()
    return {
        "issue": 14841,
        "parent": 14657,
        "version": "TC-RF-210-rollback-v1",
        "base": BASE,
        "qualification_sha256_lf": INPUT,
        "inputs": source["inputs"],
        "case_results_sha256": source["case_results_sha256"],
        "routes": source["routes"],
        "refused": source["refused"],
        "reason": source["reason"],
        "unaccounted": 0,
        "source_profile": "005",
        "scope": "temporary Delta tables, ChEMBL only",
        "rehearsal": "PASS",
        "rows_per_table": 29,
        "rollback": run,
        "operations": [],
        "candidate_recovery": "NOT_RUN",
        "production_admitted": False,
    }


@pytest.mark.parametrize(
    "mode",
    ["fixture"] + (["archive"] if any(os.getenv(k) for k in qual.ARCHIVE) else []),
)
def test_rollback(mode):
    expected = json.loads(
        qual._verified(
            OUTPUT,
            "19b1e73fa05be7a1e503ebc9f133d62a5987829a42c642549fa7879aff539ebd",
            lf=True,
        )
    )
    run = _exercise(mode)
    if mode == "archive":
        assert _report(run) == expected
        return
    assert _report(expected["rollback"]) == expected
    historical = expected["rollback"]
    assert set(historical["original_sha256"]) == set(PATHS)
    assert len(run["checkpoints"]) == 3
    for actual, frozen in zip(
        run["checkpoints"], historical["checkpoints"], strict=True
    ):
        assert historical["original_sha256"] == frozen["readback_sha256"]
        assert {k: v for k, v in actual.items() if k != "readback_sha256"} == {
            k: v for k, v in frozen.items() if k != "readback_sha256"
        }


def test_wrong_table_version_or_incomplete_rollback(tmp_path):
    rows = _seed_fixture(tmp_path)[0]
    name = PATHS[0]
    other = DeltaTable(tmp_path / PATHS[1])
    with pytest.raises(ValueError, match="wrong table"):
        _pinned(tmp_path, name, other.metadata().id, 0)
    table = DeltaTable(tmp_path / name)
    table.delete()
    with pytest.raises(ValueError, match="wrong table or version"):
        _pinned(tmp_path, name, table.metadata().id, 0)
    with pytest.raises(ValueError, match="coverage changed"):
        _check(rows, _read(tmp_path, name))


@pytest.mark.parametrize(
    ("column", "value"), [("content_hash", "wrong"), ("effective_subclasses", '["a"]')]
)
def test_stale_hash_or_lost_label(column, value):
    row = {"content_hash": "original", "effective_subclasses": '["a","b"]'}
    before = {"key": row}
    after = {"key": {**row, column: value}}
    assert _fingerprint(before) != _fingerprint(after)
    with pytest.raises(ValueError, match="row changed"):
        _check(before, after)


@pytest.mark.parametrize("factory", [list, iter])
def test_restore_history(factory):
    entry = {
        "operation": "RESTORE",
        "version": 6,
        "operationParameters": {"version": "4"},
    }
    _check_restore(factory([entry]), 4, 6)
    for history in (
        [],
        [entry, entry],
        [{**entry, "version": 5}],
        [{**entry, "operation": "WRITE"}],
    ):
        with pytest.raises(ValueError):
            _check_restore(factory(history), 4, 6)
    with pytest.raises(ValueError, match="wrong restore"):
        _check_restore(factory([entry]), 0, 6)
