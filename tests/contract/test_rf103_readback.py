"""RF-103 complete historical replay, cross-table checks and release boundaries."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from collections import Counter
from hashlib import sha256
from itertools import batched
from pathlib import Path

import pytest

from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from iuphar_target_class.addressed_profile import GOLD_FIELDS, load_addressed_profile
from tests.contract._rf103_delta import exercise, restore
from tests.unit.infrastructure.adapters.iuphar import test_v37_l2a, test_v37_l2b

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
bundle = test_v37_l2b.bundle
_ROOT = Path(__file__).resolve().parents[2]
_DATA = _ROOT / "reports/evidence"
_OUT = _DATA / "14814"
_INPUTS = (
    "14791/input-manifest.json",
    "14812/summary.json",
    "14813/readback.csv",
    "14813/historical.json",
    "14813/controls.json",
    "14830/manifest.json",
    "14861/regression.json",
)


def _json(name):
    return json.loads((_DATA / name).read_bytes())


def _lines_digest(ids):
    return sha256("".join(k + "\n" for k in sorted(ids)).encode()).hexdigest()


def _stages():
    manifest = _json("14830/manifest.json")
    stages = {}
    for packet in manifest["packets"]:
        raw = (_DATA / "14830" / packet["file"]).read_bytes()
        assert sha256(raw).hexdigest() == packet["sha256"]
        records = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        assert len(records) == packet["rows"]
        for row in records:
            assert stages.setdefault(row["target_id"], row["stage"]) == row["stage"]
    assert Counter(stages.values()) == {"bronze": 341, "silver": 1572, "gold": 9142}
    for layer, selected in (("silver", {"gold", "silver"}), ("gold", {"gold"})):
        ids = [k for k, v in stages.items() if v in selected]
        assert _lines_digest(ids) == manifest["inputs"][layer]["sorted_ids_lf"]
    return stages


def ledger(result):
    """Derive each disposition from the source packets and the measured rejects."""
    stages = _stages()
    with (_DATA / "14813/readback.csv").open(encoding="utf-8", newline="") as stream:
        decisions = {r["target_id"]: r for r in csv.DictReader(stream)}
    profile = load_addressed_profile(_ROOT)
    assert decisions.keys() == profile.entries.keys()
    rejects = result["rejected"]
    drift = {k for k, r in decisions.items() if r["drift"] == "1"}
    assert sorted(drift) == rejects["subclass"] and len(drift) == 25
    channels = set(rejects["channel_priority"])
    assert len(channels) == 4 and channels.isdisjoint(decisions)
    assert all(stages[k] == "gold" for k in channels | decisions.keys())
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("target_id", "target_stage", "composite_result", "rf103_reason"))
    accepted = []
    for target, stage in sorted(stages.items()):
        reason = "OUTSIDE_RF101"
        if target in decisions:
            row = decisions[target]
            reason = profile.entries[target].reason
            assert (
                row["reason"] == reason
                and row["l2d_admission"] == "DENIED"
                and row["writes"] == "0"
            )
        if stage != "gold":
            status = "SILVER_ONLY" if stage == "silver" else "NO_TARGET_SILVER"
        elif target in channels:
            status = "CHANNEL_PRIORITY"
        elif target in drift:
            status = "SUBCLASS_DRIFT"
        else:
            status = "GOLD_READ"
            accepted.append(target)
        writer.writerow((target, stage, status, reason))
    assert _lines_digest(accepted) == result["read_ids_sha256"]
    assert len(decisions.keys() & set(accepted)) == result["addressed_gold"] == 954
    assert len(accepted) == result["composite_gold"] == 9113
    return output.getvalue().encode()


def test_complete_ledger_and_isolated_readback(tmp_path, bundle):
    passport = _json("14814/passport.json")
    assert passport["inputs"] == {
        n: sha256((_DATA / n).read_bytes()).hexdigest() for n in _INPUTS
    }
    assert passport["parent"]["status"] == "BLOCKED"
    result = passport["readback"]
    assert result["source_silver"] == result["composite_silver"] == 10714
    assert result["source_gold"] == 9142
    expected = ledger(result)
    assert expected == (_OUT / "readback.csv").read_bytes()
    assert sha256(expected).hexdigest() == passport["ledger_sha256"]
    if directory := os.environ.get("RF103_TABLES"):
        actual = asyncio.run(
            exercise(
                tmp_path,
                Path(directory),
                load_addressed_profile(_ROOT),
                _json("14830/manifest.json")["inputs"],
            )
        )
        assert actual == result
        check_history(Path(directory), bundle, passport)


def test_reject_changed_fields_and_transfers():
    controls = _json("14813/controls.json")
    profile = load_addressed_profile(_ROOT)
    for row, other in (controls, controls[::-1]):
        silver = {"chembl.target." + k: v for k, v in row.items()}
        rebuilt = restore(row, silver, row)
        assert (
            rebuilt == row
            and profile.project(row["target_id"], rebuilt).l2d_admission == "DENIED"
        )
        with pytest.raises(ValueError, match="Composite Gold mismatch"):
            restore(row, silver, other)
        for field in set(GOLD_FIELDS) - {"_is_current"}:
            name = "chembl.target." + field
            with pytest.raises(ValueError, match="Silver source mismatch"):
                restore(row, {k: v for k, v in silver.items() if k != name}, row)
            with pytest.raises(ValueError, match="Silver source mismatch"):
                restore(row, {**silver, name: "invalid"}, row)
        for name in (
            "target_id",
            "target_subclass_evidence",
            "effective_subclasses",
            "taxonomy_id",
            "target_class_profile_sha256",
        ):
            with pytest.raises(ValueError, match="Composite Gold mismatch"):
                restore(row, silver, {k: v for k, v in row.items() if k != name})
            with pytest.raises(ValueError, match="Composite Gold mismatch"):
                restore(row, silver, {**row, name: "invalid"})


def test_all_profile_transitions_and_replay(bundle):
    approved = _json("14812/summary.json")["l2c_replay"]["positive"]
    profile = load_addressed_profile(_ROOT)
    baseline = {}
    history = {}
    for version in ("base", "l2a", "l2b", "l2c", "base"):
        digest = _json("14861/regression.json")["profiles"][version]
        snapshot = load_profile(
            bundle / (version + ".json"), digest, require_acceptance=False
        )
        adapter = IupharTargetClassificationAdapter(snapshot, table_contract="3.7.0")
        for target, label in sorted(
            approved.items(), reverse=bool(baseline) and version == "base"
        ):
            enzyme = target == "CHEMBL4105913"
            source = test_v37_l2a._input() if enzyme else test_v37_l2b._input(target)[0]
            projection = dict(
                adapter.classify_record(
                    source.copy(),
                    input_row_id=target,
                    run_id="rf103",
                    run_started_at="2026-12-20T00:00:00Z",
                ).projection
            )
            assert projection["target_class_profile_sha256"] == digest
            if version == "base":
                assert baseline.setdefault(target, projection) == projection
            previous = baseline[target]
            enabled = version in (("l2a", "l2c") if enzyme else ("l2b", "l2c"))
            expected = label if enabled else previous["effective_subclasses"]
            assert projection["effective_subclasses"] == expected
            assert previous["effective_subclasses"] != label
            assert projection.keys() == previous.keys()
            assert {k for k in previous if projection[k] != previous[k]} <= {
                "effective_subclasses",
                "target_subclass_evidence",
                "target_class_profile_sha256",
            }
            history.setdefault(target, {})[version] = json.loads(expected)
            if version == "l2c":
                original = {**source, **projection}
                assert (
                    profile.historical_subclasses(target, original, accepted=projection)
                    == label
                )
                assert profile.project(target, original).l2d_admission == "DENIED"
    assert history == _json("14814/passport.json")["historical"]


def check_history(source, bundle, passport):
    """Replay all business inputs, keeping each layer's column set independent."""
    from deltalake import DeltaTable
    from bioetl.infrastructure.adapters.iuphar.adapter import TargetClassificationInput
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )
    from bioetl.domain.normalization.target_composite_gold_validation import (
        valid_projected_effective_subclasses,
    )
    from bioetl.domain.contracts.gold.composite_target_v170 import (
        CompositeTargetGoldSchemaV170,
    )
    from iuphar_target_class.addressed_profile import fingerprint

    fields = set(CompositeTargetGoldSchemaV170.to_schema().columns)
    controls = {
        r["target_id"]
        for r in _json("14791/input-manifest.json")["cases"]
        if r["stratum"] in ("GENE_AMBIGUOUS", "EC_STRICT")
    }
    assert len(controls) == 26
    drift = set(passport["readback"]["rejected"]["subclass"])
    for layer, pin in _json("14830/manifest.json")["inputs"].items():
        if layer not in ("silver", "gold"):
            continue
        table = DeltaTable(
            str(source / layer / "chembl/target"), version=pin["version"]
        )
        columns = [c.name for c in table.schema().fields]
        inputs = [
            k
            for k in columns[: columns.index("iuphar_target_id")]
            if not k.startswith("_") and k not in ("entity_id", "content_hash")
        ]
        raw = table.to_pyarrow_dataset().to_table(
            columns=[*inputs, "effective_class", "effective_subclasses"]
        )
        rows = {row["target_id"]: row for row in raw.to_pylist()}
        assert len(rows) == raw.num_rows == pin["rows"]
        assert _lines_digest(rows) == pin["sorted_ids_lf"]
        for version in ("base", "l2c"):
            expected = passport["regression"][layer][version]
            digest = _json("14861/regression.json")["profiles"][version]
            snapshot = load_profile(
                bundle / (version + ".json"), digest, require_acceptance=False
            )
            adapter = IupharTargetClassificationAdapter(
                snapshot, table_contract="3.7.0"
            )
            args = {
                "run_id": "historical-rf103",
                "run_started_at": "2026-12-21T00:00:00Z",
            }
            projections = {}
            historic = set(passport["historical"]) if version == "l2c" else set()
            for batch in batched(sorted(rows), 250):
                items = tuple(
                    TargetClassificationInput(k, {f: rows[k][f] for f in inputs})
                    for k in batch
                )
                results = adapter.classify_batch(items, **args).results
                for item, result in zip(items, results, strict=True):
                    target = item.input_row_id
                    assert target == result.input_row_id
                    values = dict(result.projection)
                    row = {**{k: rows[target][k] for k in inputs}, **values}
                    assert valid_effective_subclasses(row), target
                    compact = {k: v for k, v in row.items() if k in fields}
                    assert valid_projected_effective_subclasses(compact) == (
                        target not in historic
                    ), target
                    assert values["effective_class"] == rows[target]["effective_class"]
                    changed = (
                        values["effective_subclasses"]
                        != rows[target]["effective_subclasses"]
                    )
                    assert changed == (target in drift or target in historic), target
                    if target in controls:
                        if target in expected["refused"]:
                            with pytest.raises(
                                ValueError, match="invalid candidate target decision"
                            ):
                                adapter.verify_candidate_decision(item, result, **args)
                        else:
                            adapter.verify_candidate_decision(item, result, **args)
                    projections[target] = fingerprint(values)
            assert set(expected["refused"]) <= controls & rows.keys()
            assert len(projections) == pin["rows"]
            assert fingerprint(projections) == expected["projections_sha256"], (
                layer,
                version,
            )
