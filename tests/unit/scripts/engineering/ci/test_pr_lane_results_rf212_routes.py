"""Changes to any part of the RF-212 dictionary must select the contract checks."""

from pathlib import Path

import pytest

from scripts.engineering.ci.pr_lane_results import build_shadow_compare

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["dictionary.csv", "manifest.json", "README.md"])
def test_rf212_dictionary_selects_context_checks(name: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/14846/{name}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert sorted(report["selected"]) == [
        "tests/contract/test_subclass_dictionary_migration.py",
        "tests/contract/test_subclass_dictionary_v1.py",
    ]
    assert report["covers_full_suite"] is False


@pytest.mark.parametrize("packet", ["14847/aliases.json", "14848/migration.json"])
def test_rf212_aliases_and_passport_select_replay(packet: str) -> None:
    report = build_shadow_compare(
        [f"reports/evidence/{packet}"],
        repo_root=Path(__file__).resolve().parents[5],
    )
    assert report["selected"] == [
        "tests/contract/test_subclass_dictionary_migration.py"
    ]
    assert report["covers_full_suite"] is False
