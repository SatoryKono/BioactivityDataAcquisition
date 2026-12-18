"""Taxonomy audit paths keep the #14686 contract as their owner."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

TAXONOMY_AUDIT_OWNER = "tests/contract/test_taxonomy_family_audit.py"


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/taxonomy_audit.py",
        "scripts/iuphar/generate_taxonomy_audit.py",
        "reports/quality/taxonomy_family_audit.csv",
        "reports/quality/taxonomy_family_audit_summary.json",
        "reports/quality/taxonomy_family_exposure.csv",
    ],
)
def test_taxonomy_audit_paths_select_contract_owner(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["selected"] == [TAXONOMY_AUDIT_OWNER]
    assert report["covers_full_suite"] is False
