"""Read-only owner replay requires actual pre-owner fields and separate authority."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import write_deltalake

from scripts.ops.target_qualification_tooling import _owner_snapshot, _read_owner_trace

pytestmark = pytest.mark.unit

_BEFORE = {
    "target_id": "CHEMBL1",
    "target_type": "SINGLE PROTEIN",
    "effective_class": "Enzyme",
    "effective_subclasses": "[]",
    "target_working_subclass": None,
    "target_subclass_status": "unassigned",
    "target_subclass_evidence": "{}",
    "decision_status": "unresolved",
    "iuphar_class": None,
}


def _trace(root: Path, *rows: dict[str, object]) -> Path:
    path = root / "trace.jsonl"
    events = [
        {"composite": False, "method": "project_owner", "before": {}},
        {"composite": True, "method": "project", "before": {}},
        *(
            {"composite": True, "method": "project_owner", "before": row}
            for row in rows
        ),
    ]
    path.write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
    )
    return path


@pytest.mark.parametrize("count", [0, 1, 3, 5])
def test_recheck_requires_all_four_observations(tmp_path: Path, count: int) -> None:
    trace = _trace(tmp_path, *([_BEFORE] * count))
    with pytest.raises(ValueError, match="four pre-owner"):
        _read_owner_trace(trace, {"CHEMBL1"})


def test_recheck_rejects_partial_or_changed_before_state(tmp_path: Path) -> None:
    incomplete = dict(_BEFORE)
    del incomplete["target_working_subclass"]
    for changed in [incomplete, {**_BEFORE, "effective_subclasses": '["Hydrolase"]'}]:
        trace = _trace(tmp_path, _BEFORE, _BEFORE, _BEFORE, changed)
        with pytest.raises(ValueError, match="conflicting pre-owner"):
            _read_owner_trace(trace, {"CHEMBL1"})


def test_recheck_uses_silver_identity_and_trace_classification(tmp_path: Path) -> None:
    trace = _trace(tmp_path, *([_BEFORE] * 4))
    source = {
        "target_id": "CHEMBL1",
        "target_type": "SINGLE PROTEIN",
        "entity_id": "chembl:CHEMBL1",
        "effective_subclasses": '["Hydrolase"]',
        "target_working_subclass": "Hydrolase",
    }
    write_deltalake(
        tmp_path / "data/output/silver/composite/target", pa.Table.from_pylist([source])
    )
    rows = _owner_snapshot(tmp_path, trace, {"CHEMBL1"})
    assert rows == {"CHEMBL1": {**_BEFORE, "entity_id": "chembl:CHEMBL1"}}
