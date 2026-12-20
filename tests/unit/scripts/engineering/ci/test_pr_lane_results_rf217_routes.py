"""Exercise all changed paths for RF-217 in the affected CI lane."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14859/profile-binding.json",
        "reports/evidence/14859/README.md",
        "reports/evidence/14860/README.md",
        "reports/evidence/14860/controls.json",
        "reports/evidence/14860/receipt.json",
        "src/iuphar_target_class/taxonomy_profile.py",
    ],
)
def test_registry_profile_runs_the_evidence_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert sorted(report["selected"]) == [
        "tests/contract/test_taxonomy_profile_binding.py",
        "tests/unit/iuphar_target_class/test_taxonomy_profile.py",
    ]
    assert report["covers_full_suite"] is False
