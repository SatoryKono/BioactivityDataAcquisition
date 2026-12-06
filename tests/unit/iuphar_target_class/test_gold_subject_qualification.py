"""Replay every published subject decision against the frozen observations."""

from pathlib import Path

import pytest

from iuphar_target_class.gold_subject_qualification import main


ROOT = (
    Path(__file__).resolve().parents[3] / "data/iuphar_target_class/gold-qualification"
)
SUBJECTS = sorted(
    path.name for path in ROOT.iterdir() if path.is_dir() and path.name.isdecimal()
)


@pytest.mark.parametrize("issue", SUBJECTS)
def test_published_subject_replays_exactly(issue):
    assert main(["--issue", issue]) == 0
