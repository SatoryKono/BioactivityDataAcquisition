"""Shadow-compare routes for the RF-003 pilot toolchain identity surfaces."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[5]
IDENTITY_TEST = "tests/unit/scripts/engineering/test_toolchain_identity.py"


@pytest.mark.parametrize(
    "path",
    (
        "src/bioetl_engineering/toolchain_identity.py",
        "configs/quality/engineering_release_set.json",
        IDENTITY_TEST,
    ),
)
def test_shadow_compare_routes_toolchain_identity_surfaces(path: str) -> None:
    report = build_shadow_compare([path], repo_root=ROOT)
    assert report["covers_full_suite"] is False
    assert IDENTITY_TEST in report["selected"]


def test_shadow_compare_routes_pilot_identity_bundle() -> None:
    report = build_shadow_compare(
        [
            "configs/quality/engineering_release_set.json",
            "src/bioetl_engineering/toolchain_identity.py",
            "src/memory/proof.py",
            IDENTITY_TEST,
        ],
        repo_root=ROOT,
    )
    assert report["covers_full_suite"] is False
    assert IDENTITY_TEST in report["selected"]
    assert (
        "tests/unit/scripts/engineering/qa/test_proof_or_stop.py" in report["selected"]
    )
