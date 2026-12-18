"""Shadow-compare routes for RF-113 evidence under reports/evidence/14628."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]


@pytest.mark.parametrize(
    "name",
    [
        "qualification.md",
        "admission-matrix.json",
        "recovery-interrupt-switching_config.json",
    ],
)
def test_shadow_compare_routes_rf113_14628_evidence(name: str) -> None:
    report = build_shadow_compare([f"reports/evidence/14628/{name}"], repo_root=ROOT)
    assert report["selected"] == [
        "tests/unit/infrastructure/storage/test_target_rf113_admission_rehearsal.py",
        "tests/unit/infrastructure/storage/test_target_v37_fresh_root.py",
    ]
