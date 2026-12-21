"""Exercise all changed paths for RF-207 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14828/profile.json",
        "reports/evidence/14828/anchors.json",
        "reports/evidence/14828/controls.json",
        "reports/evidence/14828/receipt.json",
        "reports/evidence/14828/README.md",
        "src/iuphar_target_class/enzyme_activity_profile.py",
    ],
)
def test_issue_14828_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/integration/composite/test_enzyme_activity_readback.py",
        "tests/unit/iuphar_target_class/test_enzyme_activity_profile.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize("name", ["readback.csv", "passport.json", "README.md"])
def test_issue_14829_runs_the_readback(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14829/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        "tests/integration/composite/test_enzyme_activity_readback.py"
    ]
    assert report["covers_full_suite"] is False
