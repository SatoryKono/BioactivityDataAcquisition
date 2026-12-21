"""CI ownership for the RF-109 L2D research run."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit
_TEST = "tests/unit/iuphar_target_class/test_l2d_candidate.py"


@pytest.mark.parametrize(
    "path",
    [
        "src/iuphar_target_class/l2d_candidate.py",
        "src/iuphar_target_class/effective_policy.py",
        "configs/reference/iuphar/v37-offline-l2d/profile-offline.template.json",
        "reports/evidence/14804/README.md",
        "reports/evidence/14804/decisions.csv",
        "reports/evidence/14804/summary.json",
        "reports/evidence/14804/rf008-input.json",
        "reports/evidence/14804/SHA256SUMS",
        "reports/evidence/14803/protocol.md",
    ],
)
def test_rf109_l2d_paths_select_the_run_checks(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert _TEST in report["selected"]
    assert report["covers_full_suite"] is False


def test_rf109_recount_is_selected_for_each_reconciliation_artifact() -> None:
    root = Path(__file__).resolve().parents[5]
    recount = "tests/unit/iuphar_target_class/test_rf109_reconciliation_14805.py"
    for artifact in ("passport.json", "reconciliation.csv"):
        report = build_shadow_compare(
            [f"reports/evidence/14805/{artifact}"], repo_root=root
        )
        assert {recount, _TEST} <= set(report["selected"])
        assert report["covers_full_suite"] is False
