"""CI ownership for the #14901 final count and regression passport."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "name",
    [
        "README.md",
        "count.json",
        "regression.csv",
    ],
)
def test_issue_14901_runs_final_count_and_regression(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14901/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_final_count_14901.py",
    ]
    assert report["covers_full_suite"] is False
