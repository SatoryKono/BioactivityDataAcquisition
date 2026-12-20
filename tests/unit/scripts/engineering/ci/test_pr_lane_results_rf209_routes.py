"""Exercise all changed paths for #14818 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14818/README.md",
        "reports/evidence/14818/controls.csv",
        "reports/evidence/14818/decisions.csv",
        "reports/evidence/14818/gold-slice.jsonl",
        "reports/evidence/14818/identity-history.json",
        "reports/evidence/14818/manifest.json",
        "reports/evidence/14818/uniprot-index.json",
    ],
)
def test_issue_14818_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/unit/iuphar_target_class/test_receptor_cohort_14818.py"
    ]
    assert report["covers_full_suite"] is False
