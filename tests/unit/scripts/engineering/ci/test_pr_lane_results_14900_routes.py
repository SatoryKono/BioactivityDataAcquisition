"""CI ownership for the #14900 classification and readback passport."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "name",
    [
        "README.md",
        "classification.json",
        "readback.csv",
        "target-slice.jsonl",
        "chembl-37-targets.json",
    ],
)
def test_issue_14900_runs_classification_and_composite_readback(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14900/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        "tests/integration/composite/test_target_composite_readback_14900.py",
        "tests/unit/iuphar_target_class/test_classification_readback_14900.py",
    ]
    assert report["covers_full_suite"] is False
