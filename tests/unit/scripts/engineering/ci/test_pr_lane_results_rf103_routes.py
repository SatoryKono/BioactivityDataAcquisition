"""CI ownership for the RF-103 eligibility ledger and replay cases."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "name", ["README.md", "eligibility.csv", "l2c-probes.csv", "summary.json"]
)
def test_rf103_evidence_runs_the_eligibility_checks(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14812/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_rf103_eligibility.py"
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/addressed_profile.py",
        "reports/evidence/14813/readback.csv",
        "reports/evidence/14813/controls.json",
        "reports/evidence/14813/historical.json",
        "reports/evidence/14813/README.md",
    ],
)
def test_rf103_profile_runs_the_readback_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_addressed_profile.py"
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "tests/contract/_rf103_delta.py",
        "reports/evidence/14814/README.md",
        "reports/evidence/14814/passport.json",
        "reports/evidence/14814/readback.csv",
    ],
)
def test_rf103_cross_table_regression_is_selected(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert "tests/contract/test_rf103_readback.py" in report["selected"]
    assert report["covers_full_suite"] is False
