"""TC-RF-202 must not invent missing source rows."""

import pytest
from bioetl.infrastructure.audit.registry_sync_audit import (
    _apply_pair,
    _compare,
    _gold_id,
    _index,
    _link,
    _source,
    verify_registry,
)

pytestmark = pytest.mark.unit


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


def _proposal(key: str) -> dict[str, str]:
    return {
        "target_id": key,
        "entity_id": "chembl:" + key,
        "target_type": "SINGLE PROTEIN",
        "taxonomy_id": "9606",
        "organism": "Homo sapiens",
        "component_id": "123",
        "accession": "P00001",
        "form": "full",
        "source_ref": "B:" + key,
        "parent": "Receptor",
        "original_subclass": "Other receptors",
        "proposed_parent": "Receptor",
        "proposed_subclass": "Scavenger receptors",
        "route": "subclass",
    }


@pytest.mark.parametrize(
    ("field", "value", "state"),
    [
        ("proposed_subclass", "Other receptors", "MISMATCHED"),
        ("proposed_parent", "Enzyme", "MISMATCHED"),
        ("original_subclass", "Other", "MISMATCHED"),
        ("taxonomy_id", "10116", "MISMATCHED"),
        ("accession", "P00002", "MISMATCHED"),
        ("form", "   ", "INSUFFICIENT_EVIDENCE"),
        ("proposed_subclass", "", "INSUFFICIENT_EVIDENCE"),
        ("route", "review_required", "MISMATCHED"),
    ],
)
def test_same_key_does_not_confirm_a_changed_proposal(field, value, state):
    rows = [_proposal(str(i)) for i in range(1857)]
    appendix = [{**rows[0], "source_ref": "A:1"}]
    rows[0][field] = value
    report = {"residual": None}
    _apply_pair(report, appendix, rows, False)
    assert report["a_b"][0]["state"] == state
    assert report["residual"] is None


def test_activity_annotation_requires_the_same_activity():
    a = {**_proposal("A"), "route": "activity_annotation", "activity": "auxiliary"}
    b = {**a, "activity": "catalytic"}
    report = {}
    _apply_pair(report, [a], [b], False)
    assert report["a_b"][0]["pairs"][0]["mismatched"] == ["activity"]


def test_residual_requires_gold_and_distinct_addresses():
    rows = [_proposal(str(i)) for i in range(1857)]
    a = [{**r, "source_ref": "A:" + r["target_id"]} for r in rows[:254]]
    report = {"residual": None}
    _apply_pair(report, a, rows, False)
    assert report["residual"] is None
    report.update(a_gold=_link(a, _index(rows)), b_gold=_link(rows, _index(rows)))
    _apply_pair(report, a, list(reversed(rows)), True)
    assert report["status"] == "PENDING_SIGNATURE"
    assert len(report["residual"]) == 1603
    assert len(report["residual_refs"]) == 1603
    rows[1]["source_ref"] = rows[0]["source_ref"]
    blocked = {"residual": None}
    _apply_pair(blocked, a, rows, True)
    assert blocked["A_B"] == "REVIEW_REQUIRED" and blocked["residual"] is None


def test_gold_mismatch_does_not_confirm_residual():
    rows = [_proposal(str(i)) for i in range(1857)]
    a = [{**r, "source_ref": "A:" + r["target_id"]} for r in rows[:254]]
    gold = _index(rows)
    report = {"residual": None, "a_gold": _link(a, gold), "b_gold": _link(rows, gold)}
    report["b_gold"][-1]["state"] = "MISMATCHED"
    _apply_pair(report, a, rows, True)
    assert report["residual"] is None
    assert "status" not in report
