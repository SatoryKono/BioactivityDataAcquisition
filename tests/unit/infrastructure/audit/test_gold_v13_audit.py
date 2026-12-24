"""Negative controls for identity, swaps, malformed arrays and missing inputs."""

import pytest
from bioetl.infrastructure.audit.gold_v13_audit import (
    detect_swap_unchanged_count,
    _diff,
    _index,
    _projection,
    tier,
    verify_conflicts,
)

pytestmark = pytest.mark.unit


def test_swap_keeps_count_but_detected() -> None:
    original = {"A": "x", "B": "y", "C": ""}
    assert detect_swap_unchanged_count(original, {"A": "y", "B": "x", "C": ""})
    assert not detect_swap_unchanged_count(original, {"D": "y", "B": "x", "C": ""})
    assert not detect_swap_unchanged_count(original, original)


@pytest.mark.parametrize(
    "raw,result",
    [
        ("[]", "empty"),
        ('["Other protein targets"]', "generic"),
        ('["Unresolved enzyme subclass"]', "unresolved"),
        ('["Hydrolase"]', "specific"),
        ('["Uncharacterized proteins"]', "unresolved"),
    ],
)
def test_tiers(raw: str, result: str) -> None:
    assert tier({"effective_subclasses": raw}) == result


@pytest.mark.parametrize("raw", ["null", "[1]", "{}", "[", '[" "]'])
def test_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        tier({"effective_subclasses": raw})


def test_order_and_removal() -> None:
    a = {"effective_subclasses": '["A","B"]', "effective_class": "Enzyme"}
    b = {**a, "effective_subclasses": '["B","A"]'}
    assert _diff(a, b)["removed"] == []
    assert _diff(a, {**b, "effective_subclasses": '["B"]'})["removed"] == ["A"]


def test_no_constant_pass() -> None:
    row = {"target_id": "A"}
    with pytest.raises(ValueError, match="duplicate"):
        _index([row, row])
    with pytest.raises(ValueError, match="cohort"):
        _projection({"A": row}, "control")
    with pytest.raises(ValueError, match="filter"):
        verify_conflicts([], [], [])
