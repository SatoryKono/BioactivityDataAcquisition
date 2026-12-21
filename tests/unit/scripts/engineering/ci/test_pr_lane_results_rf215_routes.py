"""Exercise all changed paths for #14831 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14831/profile.json",
        "reports/evidence/14831/connection.json",
        "src/iuphar_target_class/component_role_profile.py",
    ],
)
def test_issue_14831_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/contract/test_taxonomy_component_role_review.py",
        "tests/unit/iuphar_target_class/test_component_role_profile.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14832/passport.json",
        "src/iuphar_target_class/component_role_readback.py",
    ],
)
def test_issue_14832_covers_logical_and_physical_readback(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/contract/test_taxonomy_component_role_review.py",
        "tests/integration/composite/test_component_role_history.py",
        "tests/integration/composite/test_component_role_readback.py",
        "tests/integration/composite/test_enzyme_activity_readback.py",
        "tests/integration/composite/test_other_protein_group_readback.py",
        "tests/unit/iuphar_target_class/test_component_role_profile.py",
    ]
    assert report["covers_full_suite"] is False
