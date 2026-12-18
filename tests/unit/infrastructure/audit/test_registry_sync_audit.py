"""TC-RF-202 must not invent missing source rows."""

import pytest
from bioetl.infrastructure.audit.registry_sync_audit import (
    _compare,
    _gold_id,
    _index,
    _link,
    _source,
    verify_registry,
)


def test_blocked_when_missing() -> None:
    r = verify_registry()
    assert r["A"] == r["B"] == r["A_B"] == "BLOCKED"
    assert r["residual"] is None and not r["handoff_allowed"]


def test_b_alone_is_independent() -> None:
    raw = b"target_id,name\nA,alpha\nA,beta\n"
    r = verify_registry(full=raw)
    assert r["unique_b"] == 1 and r["rows_b"] == 2
    assert r["B"] == "ROW_COUNT_MISMATCH" and r["A"] == "BLOCKED"
    links = _link([{"target_id": "A"}], _index(_source(raw, "B")))
    assert links[0]["state"] == "AMBIGUOUS" and len(links[0]["pairs"]) == 2


def test_same_id_is_not_identity() -> None:
    row = {"target_id": "A", "accession": "P00001"}
    assert _compare(row, row)["state"] == "INSUFFICIENT_EVIDENCE"
    assert _compare(row, {**row, "accession": "P00002"})["state"] == "MISMATCHED"


@pytest.mark.parametrize(
    "raw",
    [
        b"target_id\nA\n",
        b"target_id,target_id\nA,A\n",
        b"target_id,name\nA\n",
        b"target_id\n" + b"CHEMBL1\n" * 254,
    ],
)
def test_invalid_a(raw: bytes) -> None:
    with pytest.raises(ValueError):
        verify_registry(raw)


def test_nullable_gold_identity() -> None:
    assert _gold_id(18667.0) == _gold_id("18667") == _gold_id(18667) == "18667"
    assert _gold_id(None) is None
    for invalid in (18667.5, True, "18667.0", -1, float("nan")):
        with pytest.raises(ValueError, match="invalid Gold identifier"):
            _gold_id(invalid)
