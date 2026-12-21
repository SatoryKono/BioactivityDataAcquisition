"""Check the bounded #15101 materialization and the physical read-back ledger."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pytest

from tests.unit.iuphar_target_class import _materialize_target_cascade_15101 as job

pytestmark = pytest.mark.unit
EVIDENCE = Path(__file__).resolve().parents[3] / "reports/evidence"


def _read_rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    indexed = {r["target_id"]: r for r in rows}
    assert len(indexed) == len(rows)
    return indexed


def test_readback_matches_the_authorized_ledgers() -> None:
    passport = json.loads(
        (EVIDENCE / "15101/passport.json").read_text(encoding="utf-8")
    )
    path = EVIDENCE / "15101/regression.csv"
    assert (
        hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        == passport["regression_sha256"]
    )
    rows = _read_rows(path)
    earlier = _read_rows(EVIDENCE / "15051/regression.csv")
    parents = _read_rows(EVIDENCE / "15061/assignments.csv")
    assert rows.keys() == earlier.keys() and len(rows) == 9142
    assert sum(r["status"] == "PRESERVED" for r in rows.values()) == 5525
    assert sum(r["status"] == "ADDED" for r in rows.values()) == 3596
    assert {k for k, r in rows.items() if r["status"] == "UNASSIGNED"} == set(
        passport["remaining_ids"]
    )
    assert set(parents) == {
        k for k, r in rows.items() if r["class_before"] != r["class_after"]
    }
    for k, row in rows.items():
        assert row["subclass_before"] == earlier[k]["before"]
        assert row["subclass_after"] == earlier[k]["after"]
        assert row["status"] == earlier[k]["status"]
        if k in parents:
            assert not row["class_before"] and row["class_after"] == parents[k]["class"]
    assert (
        sum(bool(r["class_after"] and r["subclass_after"]) for r in rows.values())
        == 9121
    )


def test_assignment_preserves_provenance_and_refuses_changed_source() -> None:
    row = {
        "target_id": "CHEMBL1250404",
        "effective_class": None,
        "effective_source": "none",
        "target_subclass_evidence": '{"reason":"source_unavailable"}',
    }
    assignment = {
        "parent": "NULL",
        "subclass": "Translocase",
        "step": "2",
        "basis": "7.1.1.9",
    }
    parent = {"class": "Enzyme", "subclass": "Translocase", "basis": "taxonomy"}
    result = job._assignment_fields(row, assignment, parent)
    assert result["effective_class"] == "Enzyme"
    assert result["effective_subclasses"] == '["Translocase"]'
    evidence = json.loads(result["target_subclass_evidence"])
    assert evidence["reason"] == "source_unavailable"
    assert evidence["owner_cascade_15101"]["parent_supplement"] == "taxonomy"
    with pytest.raises(ValueError, match="parent"):
        job._assignment_fields(row, assignment, None)
    with pytest.raises(ValueError, match="parent changed"):
        job._assignment_fields(
            {**row, "effective_class": "Ion Channel"}, assignment, parent
        )


def test_delta_write_reuses_only_identical_table(tmp_path: Path) -> None:
    path = tmp_path / "target"
    data = pa.table(
        {"target_id": ["A", "B"], "effective_subclasses": ['["SLC"]', "[]"]}
    )
    first = job._write_and_check(path, data)
    assert first == job._write_and_check(path, data)
    with pytest.raises(ValueError, match="Persisted rows differ"):
        job._write_and_check(path, data.slice(0, 1))
