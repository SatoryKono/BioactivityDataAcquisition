"""Exercise all changed paths for #14855 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14855/README.md",
        "reports/evidence/14855/passport.json",
        "src/iuphar_target_class/protein_axes.py",
    ],
)
def test_issue_14855_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == ["tests/contract/test_protein_axes.py"]
    assert report["covers_full_suite"] is False
