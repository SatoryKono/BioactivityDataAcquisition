"""RF-115 technical intake. Never consume completed cards or the blind key."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from iuphar_target_class import rf115_inputs as intake

pytestmark = pytest.mark.unit
EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence"
INPUT = "target-gold-v13/rf115-inputs.json"
SOURCE = "14798/rf115-cases.csv"
RUN = "14798/run.json"
LEDGER = "14810/eligibility.csv"
META = "14810/run.json"
FIELDS = ("target_id", "panel", "blank_input", "reference", "reason")
DISTRIBUTION = {
    "registry_979": 751,
    "added_685": 457,
    "registry_and_added": 228,
    "outside_control": 100,
}


def _read(name: str) -> bytes:
    return (EVIDENCE / name).read_bytes().replace(b"\r\n", b"\n")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _inputs() -> tuple[dict, dict[str, str]]:
    source = json.loads(_read(INPUT))
    run = json.loads(_read(RUN))
    assert _sha(_read(INPUT)) == run["input_sha256"][f"reports/evidence/{INPUT}"]
    assert _sha(_read(SOURCE)) == run["rf115_cases_sha256"]
    assert source["issue"] == 14809 and source["delivery"] == "revision-02"
    assert not source["rejected_inputs"]
    assert source["freeze"] == "BLOCKED" and source["handoff_to_14617"] is False
    assert run["biological_accuracy_accepted"] is False
    assert run["counts"]["rf115_independent_labels"] == 0
    ids = source["accepted_as_blank_input_only"]
    assert len(ids) == 1536 and ids == sorted(set(ids))
    assert _sha(("\n".join(ids) + "\n").encode()) == source["blind_ids_sha256"]
    panels = {}
    for row in csv.DictReader(io.StringIO(_read(SOURCE).decode())):
        key = row["target_id"]
        assert key not in panels
        assert row["disposition"] == "remainder"
        assert row["reason"] == "NO_INDEPENDENT_LABEL_FREEZE_BLOCKED"
        panels[key] = row["panel"]
    assert sorted(panels) == ids
    assert Counter(panels.values()) == DISTRIBUTION
    return source, panels


def _check_ledger(raw: bytes, panels: dict[str, str]) -> None:
    reader = csv.DictReader(io.StringIO(raw.decode()))
    assert tuple(reader.fieldnames or []) == FIELDS
    pending = panels.copy()
    for row in reader:
        key = row["target_id"]
        assert key in pending
        expected_panel = pending.pop(key)
        assert row["panel"] == expected_panel
        assert None not in row and row["blank_input"] == "VERIFIED"
        assert row["reference"] == "BLOCKED"
        assert row["reason"] == "NO_APPROVED_FROZEN_REFERENCE"
    assert not pending


def test_all_blank_inputs_are_accounted_for_without_handoff():
    source, panels = _inputs()
    ledger = _read(LEDGER)
    _check_ledger(ledger, panels)
    result = json.loads(_read(META))
    assert result["issue"] == 14810 and result["parent"] == 14634
    assert result["sha256"] == {p: _sha(_read(p)) for p in (INPUT, RUN, SOURCE, LEDGER)}
    assert result["gold"] == source["gold"]
    assert result["protocol"] == source["preparation_protocol"]
    assert result["delivery"] == source["delivery"]
    assert result["packet_sha256"] == source["input_sha256"]["reviewer-v2.zip"]
    assert result["blind_ids_sha256"] == source["blind_ids_sha256"]
    assert result["counts"] == {"blank": 1536, "unfrozen": 1536, "approved": 0}
    assert result["panels"] == DISTRIBUTION
    assert result["decision"] == "NO-GO" and result["freeze"] == "BLOCKED"
    for k in ("scientific_acceptance", "handoff_to_14617", "write_authorized"):
        assert result[k] is False
    assert set(result["summary_sha256"]) == {"7908158787", "7909174177"}
    for digest in result["summary_sha256"].values():
        assert len(bytes.fromhex(digest)) == 32


@pytest.mark.parametrize(
    "fault",
    [
        "lost",
        "duplicate",
        "substitution",
        "panel",
        "column",
        "label",
        "release",
        "reason",
    ],
)
def test_reject_incomplete_misbound_or_unsealed_ledgers(fault):
    _, panels = _inputs()
    rows = _read(LEDGER).decode().splitlines()
    if fault == "lost":
        rows.pop()
    elif fault == "duplicate":
        rows[1] = rows[2]
    elif fault == "substitution":
        rows[1] = "CHEMBL999999999," + rows[1].split(",", 1)[1]
    elif fault == "panel":
        fields = rows[1].split(",")
        fields[1] = next(group for group in DISTRIBUTION if group != fields[1])
        rows[1] = ",".join(fields)
    elif fault == "column":
        rows[0] += ",expected_label"
    elif fault == "label":
        rows[1] += ",answer"
    elif fault == "release":
        rows[1] = rows[1].replace("BLOCKED", "APPROVED")
    else:
        rows[1] = rows[1].rsplit(",", 1)[0] + ","
    with pytest.raises(AssertionError):
        _check_ledger("\n".join(rows).encode(), panels)


def verify_local_dispatches(audit_runs: Path) -> None:
    """Optional offline replay. Check only issued blanks and opaque summary digests."""
    source, panels = _inputs()
    batch = audit_runs / "unblock53-20261221"
    third = audit_runs / "rf115-third-20261221"
    for folder in (batch / "review-a", batch / "review-b", third / "review-c"):
        packet = (folder / "reviewer-v2.zip").read_bytes()
        if _sha(packet) != source["input_sha256"]["reviewer-v2.zip"]:
            raise ValueError("unrecognized reviewer bundle")
        raw = intake._review_csv(packet, source["reviewer_members_sha256"])
        cards = intake._blind_cards(
            raw, source["review_fields_required_blank"], source["blind_ids_sha256"]
        )
        if cards.keys() != panels.keys():
            raise ValueError("dispatch membership changed")
    expected = json.loads(_read(META))["summary_sha256"]
    files = {
        "7908158787": batch / "coordinator/rf115/verification.json",
        "7909174177": third / "coordinator/comparison.json",
    }
    if {k: _sha(p.read_bytes()) for k, p in files.items()} != expected:
        raise ValueError("preliminary aggregate changed")


if __name__ == "__main__":
    import sys

    verify_local_dispatches(Path(sys.argv[1]))
    print("3 identical deliveries, 1536 blank cards each, 2 summary hashes verified")
