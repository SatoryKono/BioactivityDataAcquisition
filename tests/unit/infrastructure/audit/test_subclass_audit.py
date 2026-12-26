"""Test subclass."""

from bioetl.infrastructure.audit.subclass_audit import (
    candidate_coverage,
    verify_subclass,
)

import pytest

pytestmark = pytest.mark.unit


def test_subclass() -> None:
    assert verify_subclass()["subclass"] == 158


def test_candidate_coverage_keeps_unresolved_targets_in_denominator() -> None:
    rows = [
        {
            "target_id": target,
            "effective_class": "Receptor",
            "target_working_subclass": "GPCR",
            "target_subclass_status": status,
        }
        for target, status in (
            ("one", "conflicting"),
            ("two", "out_of_scope"),
            ("three", "pending"),
        )
    ]
    assert candidate_coverage(rows) == {
        "total": 3,
        "filled": 0,
        "heuristic": 0,
        "confirmed_specific": 0,
        "unresolved": {
            "one": "conflicting",
            "two": "out_of_scope",
            "three": "unassigned",
        },
    }
