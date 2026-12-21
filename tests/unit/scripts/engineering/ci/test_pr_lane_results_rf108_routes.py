"""Regression routes for RF-108 and its archived peer evidence."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
TECHNICAL = "tests/unit/iuphar_target_class/test_rf108_technical_14792.py"


def test_rf108_run_keeps_its_own_route_and_neighbors():
    evidence = ROOT / "reports/evidence/14792"
    paths = [p.relative_to(ROOT).as_posix() for p in evidence.iterdir() if p.is_file()]
    assert len(paths) == 8
    for path in paths:
        result = build_shadow_compare([path], repo_root=ROOT)
        assert result["selected"] == [TECHNICAL], path
        assert result["covers_full_suite"] is False
    for path in ("reports/evidence/14801/run.json", "reports/evidence/14850/README.md"):
        peer = build_shadow_compare([path], repo_root=ROOT)["selected"]
        assert peer and TECHNICAL not in peer
        assert sorted(
            build_shadow_compare([path, *paths], repo_root=ROOT)["selected"]
        ) == sorted([*peer, TECHNICAL])
