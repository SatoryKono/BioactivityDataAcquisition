"""CI ownership of the TC-RF-210 technical decision."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("issue", "artifact", "contract"),
    [
        (14840, "qualification.json", "qualification"),
        (14841, "rollback.json", "rollback"),
        (14842, "passport.json", "passport"),
    ],
)
@pytest.mark.parametrize("readme", [True, False])
def test_rf210_route(issue: int, artifact: str, contract: str, readme: bool) -> None:
    name = "README.md" if readme else artifact
    report = build_shadow_compare(
        [f"reports/evidence/{issue}/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    contracts = (
        ("passport", "qualification", "rollback") if issue == 14842 else (contract,)
    )
    assert sorted(report["selected"]) == [
        f"tests/contract/test_l3a_{name}.py" for name in contracts
    ]
    assert report["covers_full_suite"] is False
