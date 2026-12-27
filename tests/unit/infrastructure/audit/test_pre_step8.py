"""Keep pre-step-8 credit, technical coverage and effective arrays distinct."""

import json

import pytest

from bioetl.infrastructure.audit.gold_v13_audit import tier
from bioetl.infrastructure.audit.subclass_audit import candidate_coverage
from tests.unit.infrastructure.audit.pre_step8 import compare_credit

pytestmark = pytest.mark.unit


def _row(key: str, status: str = "local", **markers: object) -> dict[str, object]:
    return {
        "target_id": key,
        "target_subclass_status": status,
        "effective_class": "Enzyme",
        "target_working_subclass": "Multifunctional",
        "effective_subclasses": '["Multifunctional"]',
        "target_subclass_evidence": json.dumps(
            {"reason": "multiple_confirmed_ec_subclasses", "source": "EC", **markers}
        ),
    }


def test_generic_fill_is_not_confirmed_specific() -> None:
    row = {
        **_row("a", "official"),
        "target_working_subclass": "Other protein targets",
        "effective_subclasses": '["Other protein targets"]',
    }
    result = compare_credit([row], expected_ids={"a"}, dispositions={})["a"]
    assert result["conservative"] is True
    assert result["array_tier"] == "generic"
    assert candidate_coverage([row])["confirmed_specific"] == 0


def test_held_operations_leave_existing_values_and_denominator_intact() -> None:
    rows = [
        _row("base"),
        _row("no-marker"),
        _row("explicit", owner_review_hold={"reason": "stale"}),
    ]
    ids = {"base", "explicit", "no-marker"}
    result = compare_credit(rows, expected_ids=ids, dispositions={"no-marker": "HOLD"})
    assert result.keys() == ids
    assert [
        sum(r[k] is True for r in result.values())
        for k in ("historical", "without_explicit_hold", "conservative")
    ] == [3, 2, 1]
    assert result["explicit"]["reason"] == "filled_hold"
    assert result["no-marker"]["reason"] == "disposition_only"
    assert result["no-marker"]["working"] == "Multifunctional"
    assert candidate_coverage(rows)["confirmed_specific"] == 3
    assert all(tier(r) == "specific" for r in rows)


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (_row("a", "fallback"), "fallback"),
        (_row("a", candidate_cascade={"step": 7}), "step7"),
        (_row("a", candidate_step8={"reason": "UNKNOWN_PARENT"}), "step8"),
        (_row("a", owner_review_hold={}), "filled_hold"),
        (
            _row("a", owner_review_disposition={"disposition": "HOLD"}),
            "disposition_only",
        ),
        (_row("a", "owner_approved"), "unverified"),
        (_row("a", "conflicting"), "unresolved"),
        ({**_row("a"), "target_working_subclass": None}, "terminal_null"),
        (
            {**_row("a", owner_review_hold=True), "target_working_subclass": None},
            "empty_hold",
        ),
        (
            {
                **_row("a", candidate_step8={"reason": "SUBCLASS_REVIEW_REQUIRED"}),
                "target_working_subclass": None,
            },
            "review",
        ),
    ],
)
def test_technical_tier_never_implies_conservative_credit(
    row: dict[str, object], reason: str
) -> None:
    result = compare_credit([row], expected_ids={"a"}, dispositions={})
    assert result["a"]["reason"] == reason
    assert result["a"]["array_tier"] == "specific"
    assert result["a"]["conservative"] is False
    assert candidate_coverage([row])["total"] == 1


@pytest.mark.parametrize("keys", [[], ["a"], ["a", "a"], ["b", "c"], ["a", "b", "c"]])
def test_exact_denominator(keys: list[str]) -> None:
    with pytest.raises(ValueError):
        compare_credit(map(_row, keys), expected_ids={"a", "b"}, dispositions={})
