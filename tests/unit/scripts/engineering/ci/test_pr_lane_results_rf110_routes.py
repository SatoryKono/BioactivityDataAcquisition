"""CI ownership of the RF-110 technical run and adjacent evidence routes."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[5]
_RF110 = "tests/unit/iuphar_target_class/test_rf110_technical_run_14801.py"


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


def test_rf108_run_keeps_its_own_route_and_neighbors() -> None:
    rf108 = "tests/unit/iuphar_target_class/test_rf108_technical_14792.py"
    evidence = _ROOT / "reports/evidence/14792"
    paths = [p.relative_to(_ROOT).as_posix() for p in evidence.iterdir() if p.is_file()]
    assert len(paths) == 8
    for path in paths:
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [rf108], path
        assert result["covers_full_suite"] is False
    for path in ("reports/evidence/14801/run.json", "reports/evidence/14850/README.md"):
        peer = build_shadow_compare([path], repo_root=_ROOT)["selected"]
        assert peer and rf108 not in peer
        assert sorted(
            build_shadow_compare([path, *paths], repo_root=_ROOT)["selected"]
        ) == sorted([*peer, rf108])


def test_rf108_reconciliation_selects_the_independent_audit() -> None:
    audit = "tests/unit/iuphar_target_class/test_rf108_reconciliation_14793.py"
    for name in ("decisions.csv", "passport.json", "README.md"):
        path = f"reports/evidence/14793/{name}"
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [audit]
        assert not result["covers_full_suite"]


def test_rf116_reconciliation_keeps_the_run_route() -> None:
    audit = "tests/unit/iuphar_target_class/test_rf116_reconciliation_14796.py"
    run = "tests/unit/iuphar_target_class/test_rf116_run_14795.py"
    for name in ("verdicts.csv", "passport.json", "README.md"):
        path = f"reports/evidence/14796/{name}"
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [audit]
        assert result["covers_full_suite"] is False
        both = build_shadow_compare(
            [path, "reports/evidence/14795/run.json"], repo_root=_ROOT
        )
        assert sorted(both["selected"]) == sorted([run, audit])


def test_rf112_14807_routes() -> None:
    root = _ROOT / "reports/evidence/14807"
    audit = "tests/unit/iuphar_target_class/test_rf112_admission_14807.py"
    files = [p.relative_to(_ROOT).as_posix() for p in root.glob("*") if p.is_file()]
    assert files
    for path in files:
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [audit]
        assert result["covers_full_suite"] is False
    both = build_shadow_compare(
        [*files, "reports/evidence/14801/run.json"], repo_root=_ROOT
    )
    assert sorted(both["selected"]) == sorted([_RF110, audit])


def test_rf112_14808_routes() -> None:
    root = _ROOT / "reports/evidence/14808"
    audit = "tests/unit/iuphar_target_class/test_rf112_reconciliation_14808.py"
    files = [p.relative_to(_ROOT).as_posix() for p in root.glob("*") if p.is_file()]
    assert files
    for path in files:
        result = build_shadow_compare([path], repo_root=_ROOT)
        assert result["selected"] == [audit]
        assert result["covers_full_suite"] is False
    both = build_shadow_compare(
        [*files, "reports/evidence/14801/run.json"], repo_root=_ROOT
    )
    assert sorted(both["selected"]) == sorted([_RF110, audit])
