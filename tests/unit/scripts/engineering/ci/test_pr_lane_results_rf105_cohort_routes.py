"""Exercise all changed paths for #14833 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14833/README.md",
        "reports/evidence/14833/manifest.json",
        "reports/evidence/14833/review.csv",
        "reports/evidence/14833/uniprot.tsv",
    ],
)
def test_issue_14833_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/unit/iuphar_target_class/test_gpcr_review_14833.py"
    ]
    assert report["covers_full_suite"] is False
