"""Check the tracked RF-003c records and reject mismatched joins."""

import csv
from pathlib import Path

import pytest

from bioetl.infrastructure.audit.missing_parents_audit import verify_missing_parents

pytestmark = pytest.mark.unit


def _rows(file: str) -> list[dict[str, str]]:
    with (Path("reports/evidence/target-gold-v13") / file).open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        return list(csv.DictReader(stream))


def test_real_43() -> None:
    remaining = _rows("rf005c-remaining.csv")
    reviews = _rows("rf003c-review.csv")
    result = verify_missing_parents(remaining, reviews)
    assert result == verify_missing_parents(reversed(remaining), reversed(reviews))
    assert result["missing"] == 43 and result["new_assignments"] == 0
    assert len(result["conflict_ids"]) == 5 and result["status"] == "BLOCKED"
    assert all(
        r["reopen_condition"] and not r["write_allowed"] for r in result["cases"]
    )
    assert not set(result["conflict_ids"]) & {
        r["target_id"] for r in reviews if r["decision"] == "CONDITIONAL_ONLY"
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "CHEMBL0"),
        ("gold_class", "Enzyme"),
        ("gold_flags", "{}"),
        ("reopen_condition", ""),
        ("decision", "CONDITIONAL_ONLY"),
    ],
)
def test_bad_review(field: str, value: str) -> None:
    reviews = _rows("rf003c-review.csv")
    reviews[0][field] = value
    with pytest.raises(ValueError):
        verify_missing_parents(_rows("rf005c-remaining.csv"), reviews)


def test_duplicate_and_absent_gold() -> None:
    reviews = _rows("rf003c-review.csv")
    with pytest.raises(ValueError, match="duplicate"):
        verify_missing_parents(_rows("rf005c-remaining.csv"), [*reviews, reviews[0]])
    with pytest.raises(ValueError, match="cohort changed"):
        verify_missing_parents(_rows("rf005c-remaining.csv"), reviews, current_gold=[])
