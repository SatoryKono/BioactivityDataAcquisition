"""Route RF-104 and RF-105 packets to their shared RF-103 readback tests."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14825/README.md",
        "reports/evidence/14825/connection.json",
        *(f"reports/evidence/{14901 + i}/packet{i}-review.csv" for i in range(1, 5)),
        "reports/evidence/14834/README.md",
        "reports/evidence/14834/connection.json",
        "src/iuphar_target_class/reviewed_profile.py",
    ],
)
def test_reviewed_profile_routes(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/unit/iuphar_target_class/test_reviewed_profile.py"
    ]
    assert report["covers_full_suite"] is False
