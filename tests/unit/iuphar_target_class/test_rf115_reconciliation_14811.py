"""Reconstruct the RF-115 technical panel from unrelated public ledgers."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
BASE = Path(__file__).resolve().parents[3] / "reports/evidence"
INTAKE = "target-gold-v13/rf115-inputs.json"
LEDGER = "14810/eligibility.csv"
RUN = "14810/run.json"
PARENTS = "target-gold-v13/rf005a-independent.csv"
REGISTRY = "14804/decisions.csv"
FRAME = "14801/targets.csv"
CONTROLS = "14798/rf008-cases.csv"
RESULT = "14811/passport.json"


def _raw(name: str) -> bytes:
    return (BASE / name).read_bytes().replace(b"\r\n", b"\n")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ids(keys: set[str]) -> str:
    return _sha("".join(f"{key}\n" for key in sorted(keys)).encode())


def _table(name: str, size: int) -> dict[str, dict[str, str]]:
    rows = list(csv.DictReader(io.StringIO(_raw(name).decode())))
    result = {row["target_id"]: row for row in rows}
    assert len(result) == len(rows) == size and "" not in result
    return result


def _panels() -> dict[str, set[str]]:
    source = json.loads(_raw(INTAKE))
    frame = _table(FRAME, 10714)
    assert {row["gold"] for row in frame.values()} == {"True", "False"}
    gold = {k for k, row in frame.items() if row["gold"] == "True"}
    assert len(gold) == 9142
    assert _ids(gold) == source["gold"]["sorted_target_id_lf_sha256"]
    registry = set(_table(REGISTRY, 979))
    parents = set(_table(PARENTS, 685))
    cards = set(source["accepted_as_blank_input_only"])
    assert len(cards) == len(source["accepted_as_blank_input_only"]) == 1536
    assert registry | parents <= cards <= gold
    assert _ids(cards) == source["blind_ids_sha256"]
    return {
        "registry_and_added": registry & parents,
        "registry_979": registry - parents,
        "added_685": parents - registry,
        "outside_control": cards - registry - parents,
    }


def _verify(rows: list[dict[str, str]], panels: dict[str, set[str]]) -> None:
    expected = {key: group for group, keys in panels.items() for key in keys}
    assert len(expected) == len(rows) == 1536
    for row in rows:
        assert set(row) == {"target_id", "panel", "blank_input", "reference", "reason"}
        assert expected.pop(row["target_id"], None) == row["panel"]
        assert row["blank_input"] == "VERIFIED"
        assert row["reference"] == "BLOCKED"
        assert row["reason"] == "NO_APPROVED_FROZEN_REFERENCE"
    assert not expected


def _check_decision(result: dict[str, object]) -> None:
    assert result["decision"] == "NO-GO"
    assert result["freeze"] == "BLOCKED"
    for field in ("scientific_acceptance", "handoff_to_14617", "write_authorized"):
        assert result[field] is False


def test_reconstruct_all_groups_and_historical_overlap() -> None:
    record = json.loads(_raw(RESULT))
    assert record["issue"] == 14811 and record["parent"] == 14634
    assert record["sha256"] == {
        path: _sha(_raw(path))
        for path in (INTAKE, LEDGER, RUN, PARENTS, REGISTRY, FRAME, CONTROLS)
    }
    source = json.loads(_raw(INTAKE))
    run = json.loads(_raw(RUN))
    assert source["issue"] == 14809 and run["issue"] == 14810
    assert record["subject_commit"] == "4990be950332adbdedaeb5d655e3b07c6271fd4d"
    assert record["protocol"] == run["protocol"] == source["preparation_protocol"]
    assert record["delivery"] == source["delivery"] == run["delivery"] == "revision-02"
    assert record["gold_version"] == source["gold"]["version"] == 13
    assert record["release"] == run["release"] == source["release"] == "ChEMBL 37"
    assert source["freeze"] == "BLOCKED" and source["handoff_to_14617"] is False
    assert source["appendix_screen"]["full_identity_verified"] is False
    assert run["sha256"][LEDGER] == _sha(_raw(LEDGER))
    assert run["sha256"][INTAKE] == _sha(_raw(INTAKE))
    assert (
        _sha(_raw(RUN))
        == "459cc89dae3480898e9b969aac490d3da9263e9053148343f99ff0d74b88a771"
    )  # pragma: allowlist secret
    assert source["gold"] == run["gold"]
    assert source["input_sha256"]["reviewer-v2.zip"] == run["packet_sha256"]
    assert source["blind_ids_sha256"] == run["blind_ids_sha256"]
    _check_decision(run)
    _check_decision(record)
    panels = _panels()
    _verify(list(_table(LEDGER, 1536).values()), panels)
    assert {key: len(group) for key, group in panels.items()} == run["panels"]
    assert record["groups"] == {
        key: {"count": len(group), "ids_lf_sha256": _ids(group)}
        for key, group in panels.items()
    }
    controls = _table(CONTROLS, 112)
    cards = set().union(*panels.values())
    overlap = Counter(controls[k]["cohort"] for k in cards & controls.keys())
    assert dict(overlap) == record["overlap"] == {"rf22": 1, "rf90": 18}
    assert len(cards | controls.keys()) == record["distinct_ids"] == 1629
    assert record["blocked"] == run["counts"]["unfrozen"] == 1536
    assert record["approved"] == run["counts"]["approved"] == 0
    assert record["parent_status"] == "OPEN"
    assert source["appendix_screen"]["write_allowed"] is False
    assert record["appendix_signature"] == "UNAVAILABLE"


@pytest.mark.parametrize(
    "field", ["target_id", "panel", "reference", "reason", "extra"]
)
def test_reject_compensated_changes(field: str) -> None:
    rows = list(_table(LEDGER, 1536).values())
    first = rows[0]
    other = next(row for row in rows if row["panel"] != first["panel"])
    if field in {"target_id", "panel"}:
        first[field], other[field] = other[field], first[field]
    elif field == "reference":
        first[field] = "APPROVED"
    elif field == "reason":
        first[field] = ""
    else:
        first["expected_label"] = ""
    panels = _panels()
    with pytest.raises(AssertionError):
        _verify(rows, panels)


@pytest.mark.parametrize(
    "key", ["scientific_acceptance", "handoff_to_14617", "write_authorized"]
)
def test_cannot_promote_a_technical_result(key: str) -> None:
    result = json.loads(_raw(RESULT))
    result[key] = True
    with pytest.raises(AssertionError):
        _check_decision(result)
