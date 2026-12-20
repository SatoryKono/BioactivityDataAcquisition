"""All RF-216 evidence edits must exercise the same readback contract."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    [
        "reports/evidence/14856/inventory.json",
        "reports/evidence/14857/mapping.json",
        "reports/evidence/14858/passport.json",
        "reports/evidence/14858/README.md",
    ],
)
def test_gating_evidence_selects_readback(path: str) -> None:
    report = build_shadow_compare([path], repo_root=Path(__file__).resolve().parents[5])
    assert list(report["selected"]) == [
        "tests/contract/test_channel_gating_evidence.py"
    ]
    assert report["covers_full_suite"] is False
