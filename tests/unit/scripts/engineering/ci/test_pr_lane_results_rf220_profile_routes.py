"""Exercise all changed paths for #14822 and #14823 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14823/README.md",
        "reports/evidence/14823/passport.json",
        "reports/evidence/14822/README.md",
        "reports/evidence/14822/profile.json",
        "reports/evidence/14822/controls.json",
        "reports/evidence/14822/receipt.json",
        "src/iuphar_target_class/taxonomy_cohort_profile.py",
    ],
)
def test_rf220_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/contract/test_taxonomy_cohort_readback.py",
        "tests/unit/iuphar_target_class/test_taxonomy_cohort_profile.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path", ["reports/evidence/14814/readback.csv", "tests/contract/_rf103_delta.py"]
)
def test_shared_readback_runs_both_contracts(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert {
        "tests/contract/test_rf103_readback.py",
        "tests/contract/test_taxonomy_cohort_readback.py",
    } <= set(report["selected"])
    assert report["covers_full_suite"] is False
