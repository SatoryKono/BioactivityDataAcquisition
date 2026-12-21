"""Offline RF-210 gate for the withheld cohort. No approval path or outbound data."""

from __future__ import annotations

import csv
import io
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from iuphar_target_class.addressed_profile import GOLD_FIELDS
from tests.contract._rf103_delta import snapshot

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2] / "reports/evidence"
REPORT = ROOT / "14840/qualification.json"
ARCHIVE = ("RF210_COORDINATOR", "RF210_SILVER", "RF210_GOLD")
ROUTES = {"activity_annotation": 11, "review_required": 18}
INPUTS = (
    "14814/passport.json",
    "14827/manifest.json",
    "14829/passport.json",
    "14830/manifest.json",
    "target-gold-v13/rf115-inputs.json",
)
FIELDS = tuple(f for f in GOLD_FIELDS if f != "_is_current")


def _require(condition, reason):
    # Never interpolate coordinator records or key material into diagnostics.
    if not condition:
        raise ValueError(reason)


def _digest(data):
    return sha256(data).hexdigest()


def _canonical(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def _verified(path, digest, *, lf=False):
    data = path.read_bytes()
    if lf:
        data = data.replace(b"\r\n", b"\n")
    _require(_digest(data) == digest, "source checksum")
    return data


def _index(data):
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    indexed = {row["target_id"]: row for row in rows}
    _require(len(rows) == len(indexed) and all(indexed), "ambiguous identity")
    return indexed


def _cohort():
    activity = json.loads((ROOT / "14827/manifest.json").read_bytes())
    _require(
        activity["write_allowed"] is False
        and activity["independent_review"] == "NOT_RUN"
        and activity["appendix_A"]["allow_qualification"] is False,
        "review boundary changed",
    )
    members = {}
    for name, digest in activity["files_sha256_lf"].items():
        if not name.startswith("batch-"):
            continue
        rows = _index(_verified(ROOT / "14827" / name, digest, lf=True))
        _require(members.keys().isdisjoint(rows), "overlapping packets")
        members.update(rows)
    _require(len(members) == 977, "activity coverage")
    appendix = {k: v for k, v in members.items() if v["operation"]}
    _require(
        Counter(row["operation"] for row in appendix.values())
        == {**ROUTES, "parent": 67, "subclass": 158},
        "appendix scope",
    )
    _require(
        len({r["a_row"] for r in appendix.values()}) == len(appendix) == 254,
        "appendix position",
    )
    selected = {k: v for k, v in appendix.items() if v["operation"] in ROUTES}
    return appendix, selected


def _check_case(private, source, packet):
    _require(
        private["target_id"] == source["target_id"] == packet["target_id"]
        and private["record"] == source["source_row"] == packet["a_row"]
        and private["route"] == source["route"] == packet["operation"]
        and private["parent"] == source["parent"] == packet["gold_class"]
        and private["subclass"] == source["original_subclass"],
        "case binding",
    )
    _require(
        private["proposed_parent"] == source["proposed_parent"] == private["parent"]
        and private["proposed_subclass"]
        == source["proposed_subclass"]
        == private["subclass"],
        "unexpected relabelling",
    )
    _require(
        private["status"] == "HOLD"
        and private["recipient_issue"] == "14657"
        and private["dispatch"] == "NOT_RELEASED"
        and private["write_allowed"] == "False"
        and bool(private["subject_check"].strip()),
        "unapproved operation",
    )


def _verify_coordinator(folder, pins, appendix, selected):
    manifest = json.loads((ROOT / "14827/manifest.json").read_bytes())
    name = "A-transcription-normalized.csv"
    source = _index(
        _verified(
            folder / "source-check" / name, manifest["appendix_A"]["sha256"][name]
        )
    )
    _require(source.keys() == appendix.keys(), "appendix composition")
    for key, row in source.items():
        _require(
            row["source_row"] == appendix[key]["a_row"]
            and row["route"] == appendix[key]["operation"],
            "appendix route",
        )
    for route in ROUTES:
        path = folder / "coordinator-private" / f"14657-{route}.csv"
        private = _index(_verified(path, pins[route]))
        _require(
            private.keys()
            == {k for k, v in selected.items() if v["operation"] == route},
            "cohort composition",
        )
        for key, row in private.items():
            _check_case(row, source[key], selected[key])


def _unchanged(expected, actual):
    _require(expected.keys() == actual.keys(), "changed key set")
    for key, row in expected.items():
        _require(
            all(row[f] == actual[key][f] for f in FIELDS),
            "changed classification or identity",
        )


def _identity(row, packet):
    comp = json.loads(row["target_components"])
    _require(
        row["target_id"] == packet["target_id"]
        and row["effective_class"] == packet["gold_class"]
        and row["taxonomy_id"] == int(packet["taxon"])
        and str(comp["component_id"]) == packet["component_id"]
        and comp["accession"] == packet["accession"]
        and _digest(comp["component_description"].encode())
        == packet["description_sha256"],
        "wrong component or form",
    )


def _historical(silver, gold, selected):
    _require(
        len(silver) == 10714
        and len(gold) == 9142
        and selected.keys() <= gold.keys() <= silver.keys(),
        "historical coverage",
    )
    _unchanged({k: silver[k] for k in gold}, gold)
    for key, packet in selected.items():
        _identity(gold[key], packet)
    digests = {}
    for layer, records in (("silver", silver), ("gold", gold)):
        digest = sha256()
        for k in sorted(records):
            digest.update(_canonical([records[k][f] for f in FIELDS]) + b"\n")
        digests[layer] = digest.hexdigest()
    return digests


def _trial(selected, requested, applied):
    _require(not requested and not applied, "operation on withheld cohort")
    return {
        k: (r["operation"], "HOLD", "NOT_RELEASED", "NO_INDEPENDENT_REVIEW")
        for k, r in selected.items()
    }


def _report(selected, private_pins, field_hashes):
    history = json.loads((ROOT / "14814/passport.json").read_bytes())
    rows = _index(
        _verified(ROOT / "14814/readback.csv", history["ledger_sha256"], lf=True)
    )
    _require(
        all(rows[k]["composite_result"] == "GOLD_READ" for k in selected),
        "historical readback",
    )
    approvals = json.loads((ROOT / "target-gold-v13/rf115-inputs.json").read_bytes())
    _require(
        approvals["freeze"] == "BLOCKED"
        and approvals["independent_review"] == "PENDING"
        and approvals["handoff_to_14617"] is False,
        "RF-115 status changed",
    )
    tables = json.loads((ROOT / "14830/manifest.json").read_bytes())["inputs"]
    results = _trial(selected, (), ())
    return {
        "issue": 14840,
        "parent": 14657,
        "version": "TC-RF-210-withheld-v1",
        "base": "2a8189eadcf99bc5e9d35c731858f5adb516c68f",
        "outcome": "NO-GO",
        "scope": "historical 005 technical check only",
        "committed_sha256_lf": {
            f: _digest((ROOT / f).read_bytes().replace(b"\r\n", b"\n")) for f in INPUTS
        },
        "coordinator_sha256": private_pins,
        "inputs": {k: tables[k] for k in ("silver", "gold")},
        "fields": list(FIELDS),
        "fields_sha256": field_hashes,
        "case_results_sha256": _digest(_canonical(results)),
        "routes": dict(Counter(r[0] for r in results.values())),
        "refused": len(results),
        "reason": "NOT_RELEASED / NO_INDEPENDENT_REVIEW",
        "unaccounted": sum(k not in results for k in selected),
        "rf207_dispositions": dict(
            Counter(r["disposition"] for r in selected.values())
        ),
        "operations": [],
        "scientific_review": "NOT_RUN",
        "rollback": "NOT_RUN",
        "qualification_runs": [],
        "production_admitted": False,
    }


def _replay(folder, silver, gold, pins):
    if not __debug__:
        raise RuntimeError("run with assertions enabled")
    appendix, selected = _cohort()
    _verify_coordinator(folder, pins, appendix, selected)
    tables = json.loads((ROOT / "14830/manifest.json").read_bytes())["inputs"]
    checks = _historical(
        snapshot(silver, tables["silver"], "silver"),
        snapshot(gold, tables["gold"], "gold"),
        selected,
    )
    return _report(selected, pins, checks)


def test_no_go():
    _, selected = _cohort()
    expected = json.loads(
        _verified(
            REPORT,
            "9ed38efd620ad0ea7767f215ab1aa441e463e36341d4a2075b281b0fcedbc5ee",
            lf=True,
        )
    )
    assert len(FIELDS) == 38
    assert set(expected["coordinator_sha256"]) == ROUTES.keys()
    assert set(expected["fields_sha256"]) == {"silver", "gold"}
    assert expected == _report(
        selected, expected["coordinator_sha256"], expected["fields_sha256"]
    )
    assert _trial(selected, (), ()) == _trial(
        dict(reversed(list(selected.items()))), (), ()
    )
    for key in selected:
        for operation in ("ANNOTATE_ACTIVITY", "ANNOTATE_ROLE", "supersedes"):
            with pytest.raises(ValueError, match="withheld"):
                _trial(selected, [(key, operation)], ())
            with pytest.raises(ValueError, match="withheld"):
                _trial(selected, (), [(key, operation)])


@pytest.mark.parametrize(
    "column,value",
    [
        ("dispatch", "RELEASED"),
        ("status", "SUPPORTED"),
        ("write_allowed", "True"),
        ("recipient_issue", "other"),
        ("route", "parent"),
        ("record", "2"),
        ("proposed_parent", "other"),
        ("proposed_subclass", "other"),
        ("subject_check", ""),
    ],
)
def test_unauthorized_case(column, value):
    source = {
        "target_id": "test",
        "parent": "base",
        "proposed_parent": "base",
        "original_subclass": "first",
        "proposed_subclass": "first",
        "route": "activity_annotation",
        "source_row": "1",
    }
    packet = {
        "target_id": "test",
        "a_row": "1",
        "operation": "activity_annotation",
        "gold_class": "base",
    }
    row = {
        "target_id": "test",
        "parent": "base",
        "proposed_parent": "base",
        "subclass": "first",
        "proposed_subclass": "first",
        "route": "activity_annotation",
        "record": "1",
        "status": "HOLD",
        "recipient_issue": "14657",
        "dispatch": "NOT_RELEASED",
        "write_allowed": "False",
        "subject_check": "check form",
    }
    _check_case(row, source, packet)
    with pytest.raises(ValueError):
        _check_case({**row, column: value}, source, packet)


def test_corruption():
    row = dict.fromkeys(FIELDS, "original")
    _unchanged({"a": row}, {"a": dict(row)})
    with pytest.raises(ValueError, match="changed key"):
        _unchanged({"a": row}, {"b": row})
    for field in FIELDS:
        with pytest.raises(ValueError, match="changed classification"):
            _unchanged({"a": row}, {"a": {**row, field: "replaced"}})
    with pytest.raises(ValueError, match="ambiguous"):
        _index(b"target_id\na\na\n")
    with pytest.raises(ValueError, match="checksum"):
        _verified(REPORT, "0" * 64)


@pytest.mark.parametrize(
    "mode", ["fixture"] + (["archive"] if any(os.getenv(k) for k in ARCHIVE) else [])
)
def test_coordinator_and_delta(mode):
    if mode == "fixture":
        component = {
            "component_id": 1,
            "accession": "control",
            "component_description": "complete",
        }
        record = {
            "target_id": "case",
            "effective_class": "base",
            "taxonomy_id": 9606.0,
            "target_components": json.dumps(component),
        }
        packet = {
            "target_id": "case",
            "gold_class": "base",
            "taxon": "9606",
            "component_id": "1",
            "accession": "control",
            "description_sha256": _digest(b"complete"),
        }
        _identity(record, packet)
        for field in packet:
            value = "10090" if field == "taxon" else "other"
            with pytest.raises(ValueError, match="component or form"):
                _identity(record, {**packet, field: value})
    else:
        assert all(os.getenv(k) for k in ARCHIVE), "incomplete RF210 inputs"
        expected = json.loads(REPORT.read_bytes())
        assert (
            _replay(
                *(Path(os.environ[key]) for key in ARCHIVE),
                expected["coordinator_sha256"],
            )
            == expected
        )
