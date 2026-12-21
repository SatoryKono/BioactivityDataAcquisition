"""Verify CI coverage for changed receptor and Other Protein Target passports."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("file", ["passport.json", "README.md"])
@pytest.mark.parametrize(
    ("issue", "integration", "unit"),
    [
        (14820, "test_receptor_gold_readback", "test_receptor_decision_profile"),
        (14826, "test_reviewed_other_protein_readback", "test_reviewed_profile"),
    ],
)
def test_passport_route(file: str, issue: int, integration: str, unit: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/{issue}/{file}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        f"tests/integration/composite/{integration}.py",
        f"tests/unit/iuphar_target_class/{unit}.py",
    ]
    assert report["covers_full_suite"] is False
