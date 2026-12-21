"""Verify focused CI routing for the RF-115 input manifest builder."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


def test_rf115_builder_selects_only_its_input_checks() -> None:
    report = build_shadow_compare(
        ["src/iuphar_target_class/rf115_inputs.py"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == ["tests/unit/iuphar_target_class/test_rf115_inputs.py"]
    assert report["covers_full_suite"] is False


ROOT = Path(__file__).resolve().parents[5]
TECHNICAL = "tests/unit/iuphar_target_class/test_rf115_technical_14810.py"


@pytest.mark.parametrize("name", ["run.json", "README.md", "eligibility.csv"])
def test_rf115_technical_route(name: str) -> None:
    path = f"reports/evidence/14810/{name}"
    assert (ROOT / path).is_file()
    assert build_shadow_compare([path], repo_root=ROOT)["selected"] == [TECHNICAL]


def test_rf115_reconciliation_keeps_technical_checks_separate() -> None:
    audit = "tests/unit/iuphar_target_class/test_rf115_reconciliation_14811.py"
    for filename in ("passport.json", "README.md"):
        path = f"reports/evidence/14811/{filename}"
        assert (ROOT / path).is_file()
        assert build_shadow_compare([path], repo_root=ROOT)["selected"] == [audit]
        both = build_shadow_compare(
            [path, "reports/evidence/14810/run.json"], repo_root=ROOT
        )
        assert set(both["selected"]) == {TECHNICAL, audit}
