"""CI ownership of the RF-110 technical run and adjacent evidence routes."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5]
_RF110 = "tests/unit/iuphar_target_class/test_rf110_technical_run_14801.py"


def test_every_rf110_artifact_selects_the_technical_run() -> None:
    evidence = _ROOT / "reports/evidence/14801"
    artifacts = sorted(path for path in evidence.rglob("*") if path.is_file())
    assert artifacts
    for path in artifacts:
        changed = path.relative_to(_ROOT).as_posix()
        report = build_shadow_compare([changed], repo_root=_ROOT)
        assert report["selected"] == [_RF110], changed
        assert report["covers_full_suite"] is False, changed


@pytest.mark.parametrize(
    "neighbor",
    ["reports/evidence/14812/summary.json", "reports/evidence/14664/connection.json"],
)
def test_rf110_keeps_other_evidence_routes(neighbor: str) -> None:
    existing = build_shadow_compare([neighbor], repo_root=_ROOT)
    assert _RF110 not in existing["selected"]
    combined = build_shadow_compare(
        [neighbor, "reports/evidence/14801/README.md"], repo_root=_ROOT
    )
    assert sorted(combined["selected"]) == sorted([*existing["selected"], _RF110])
    assert combined["covers_full_suite"] is False


def test_independent_rf110_route_preserves_the_original_run() -> None:
    audit = "tests/unit/iuphar_target_class/test_rf110_independent_14802.py"
    root = "reports/evidence/14802"
    files = [
        f.relative_to(_ROOT).as_posix() for f in (_ROOT / root).glob("*") if f.is_file()
    ]
    assert len(files) >= 3
    for path in files:
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [audit]
    both = build_shadow_compare(
        [*files, "reports/evidence/14801/run.json"], repo_root=_ROOT
    )
    assert sorted(both["selected"]) == sorted([audit, _RF110])


def test_rf116_replay_keeps_each_rf110_route() -> None:
    root = _ROOT / "reports/evidence/14795"
    test = "tests/unit/iuphar_target_class/test_rf116_run_14795.py"
    files = [p.relative_to(_ROOT).as_posix() for p in root.glob("*") if p.is_file()]
    assert files
    for path in files:
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [test]
    both = build_shadow_compare(
        [*files, "reports/evidence/14801/run.json"], repo_root=_ROOT
    )
    assert sorted(both["selected"]) == sorted([test, _RF110])
