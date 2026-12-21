"""CI ownership for the #14798 RF-111 protocol run ledger."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "name",
    [
        "README.md",
        "run.json",
        "rf008-cases.csv",
        "rf115-cases.csv",
        "reconciliation-14799/recount.json",
        "reconciliation-14799/README.md",
    ],
)
def test_rf111_evidence_runs_the_protocol_checks(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14798/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == [
        "tests/unit/iuphar_target_class/test_rf111_protocol_run_14798.py"
    ]
    assert report["covers_full_suite"] is False
