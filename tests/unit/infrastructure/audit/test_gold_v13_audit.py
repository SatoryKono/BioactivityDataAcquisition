"""Audit for 9142 Gold v13 — #14649."""

from bioetl.infrastructure.audit.gold_v13_audit import (
    detect_swap_unchanged_count,
    verify_conflicts,
    verify_gold_baseline,
)


def test_gold_baseline_9142_and_parents():
    res = verify_gold_baseline()
    assert res["status"] == "PASS"
    assert (
        res["sha9142"]
        == "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"
    )


def test_conflicts_247_balance():
    res = verify_conflicts()
    assert res["conflicts"] == 247


def test_swap_keeps_count_but_detected():
    original = {"CHEMBL1": "A", "CHEMBL2": "B", "CHEMBL3": ""}
    swapped = {"CHEMBL1": "B", "CHEMBL2": "A", "CHEMBL3": ""}
    assert detect_swap_unchanged_count(original, swapped) is True
