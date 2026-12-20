"""Taxonomy node registry paths keep the #14660 contract as their owner."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

TAXONOMY_NODE_OWNER = "tests/contract/test_taxonomy_node_registry.py"


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/taxonomy_node_registry.py",
        "src/iuphar_target_class/taxonomy_node_identity.py",
        "scripts/iuphar/generate_taxonomy_node_registry.py",
        "reports/quality/taxonomy_node_registry.json",
        "reports/quality/taxonomy_node_paths.csv",
        "reports/quality/taxonomy_catalog_bindings.csv",
        "reports/quality/taxonomy_migration_journal.json",
        "reports/quality/taxonomy_collision_report.json",
    ],
)
def test_taxonomy_node_paths_select_contract_owner(path: str) -> None:
    root = Path(__file__).resolve().parents[5]
    report = build_shadow_compare([path], repo_root=root)
    assert report["selected"] == [TAXONOMY_NODE_OWNER]
    assert report["covers_full_suite"] is False
