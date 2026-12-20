"""Exercise all changed paths for #14859 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    ["reports/evidence/14859/profile-binding.json", "reports/evidence/14859/README.md"],
)
def test_issue_14859_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/contract/test_taxonomy_profile_binding.py"
    ]
    assert report["covers_full_suite"] is False
