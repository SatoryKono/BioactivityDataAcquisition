"""Exercise all changed paths for #14821 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14821/README.md",
        "reports/evidence/14821/selection.json",
        "reports/evidence/14821/receipt.json",
        "reports/evidence/14821/batch-01.csv",
        "reports/evidence/14821/batch-02.csv",
        "reports/evidence/14821/batch-03.csv",
        "reports/evidence/14821/batch-04.csv",
        "reports/evidence/14821/batch-05.csv",
        "reports/evidence/14821/batch-06.csv",
        "reports/evidence/14821/batch-07.csv",
        "reports/evidence/14821/batch-08.csv",
        "reports/evidence/14821/batch-09.csv",
        "reports/evidence/14821/batch-10.csv",
        "reports/evidence/14821/batch-11.csv",
        "reports/evidence/14821/batch-12.csv",
    ],
)
def test_issue_14821_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/unit/iuphar_target_class/test_taxonomy_eligibility.py"
    ]
    assert report["covers_full_suite"] is False
