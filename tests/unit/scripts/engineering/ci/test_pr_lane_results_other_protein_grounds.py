"""Other-protein HOLD inventory keeps an exact impact-selection route."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

_ROUTE_TEST = (
    "tests/unit/scripts/engineering/ci/test_pr_lane_results_other_protein_grounds.py"
)
_OWNERS = {
    "tests/unit/iuphar_target_class/test_other_protein_grounds.py",
    "tests/architecture/test_doc_crossref_integrity.py",
    "tests/architecture/test_documentation_cleanup_inventory.py",
    _ROUTE_TEST,
}


def test_other_protein_grounds_paths_keep_the_inventory_owner(
    tmp_path: Path,
) -> None:
    for owner in _OWNERS:
        path = tmp_path / owner
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_owner():\n    assert True\n", encoding="utf-8")
    report = build_shadow_compare(
        [
            "src/iuphar_target_class/other_protein_grounds.py",
            "docs/05-operations/runbooks/iuphar-other-protein-grounds.md",
        ],
        repo_root=tmp_path,
    )
    assert set(report["selected"]) == _OWNERS
    assert report["covers_full_suite"] is False
