"""Keep RF-104 packets, readback and evidence in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14825/README.md",
        "reports/evidence/14825/connection.json",
        "src/iuphar_target_class/reviewed_profile.py",
        *(f"reports/evidence/{14901 + i}/packet{i}-review.csv" for i in range(1, 5)),
    ],
)
def test_rf104_connection_routes(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert (
        "tests/unit/iuphar_target_class/test_reviewed_profile.py" in report["selected"]
    )
    assert report["covers_full_suite"] is False
