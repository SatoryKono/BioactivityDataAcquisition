"""Exercise the RF-209 readback for changes to the passport and its guide."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("file", ["passport.json", "README.md"])
def test_receptor_passport_route(file: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14820/{file}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        "tests/integration/composite/test_receptor_gold_readback.py",
        "tests/unit/iuphar_target_class/test_receptor_decision_profile.py",
    ]
    assert report["covers_full_suite"] is False
