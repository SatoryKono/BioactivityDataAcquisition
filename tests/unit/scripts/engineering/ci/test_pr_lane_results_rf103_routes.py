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
