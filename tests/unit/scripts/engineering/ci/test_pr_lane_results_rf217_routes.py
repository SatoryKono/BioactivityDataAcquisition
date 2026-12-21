"""Exercise RF-217 and RF-218 evidence routes in the affected CI lane."""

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


@pytest.mark.parametrize("name", ["README.md", "connection.json"])
def test_connection_checks_real_write_path(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14664/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        "tests/contract/test_target_candidate_decision.py",
        "tests/contract/test_target_candidate_reference.py",
        "tests/contract/test_taxonomy_profile_binding.py",
        "tests/integration/composite/test_target_candidate_post_join.py",
        "tests/unit/iuphar_target_class/test_taxonomy_profile.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize("name", ["README.md", "retention.json"])
def test_shadow_compare_routes_rule_retention(name: str) -> None:
    repo_root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare(
        [f"reports/evidence/14864/{name}"], repo_root=repo_root
    )
    assert report["selected"] == [
        "tests/contract/test_rule_retention.py",
        "tests/unit/iuphar_target_class/test_tc_rf_218_duplicate_registry.py",
    ]
    assert report["covers_full_suite"] is False
