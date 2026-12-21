"""CI ownership of the TC-RF-210 technical decision."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["README.md", "qualification.json"])
def test_rf210_route(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14840/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == ["tests/contract/test_l3a_qualification.py"]
    assert report["covers_full_suite"] is False
