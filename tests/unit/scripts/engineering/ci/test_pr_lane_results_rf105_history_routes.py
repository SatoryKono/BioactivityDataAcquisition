"""Exercise all changed paths for #14835 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path", ["reports/evidence/14835/README.md", "reports/evidence/14835/passport.json"]
)
def test_issue_14835_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/integration/composite/test_gpcr_history.py"
    ]
    assert report["covers_full_suite"] is False
