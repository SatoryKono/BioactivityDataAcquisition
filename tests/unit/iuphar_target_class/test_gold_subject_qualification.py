"""Replay every published subject decision against the frozen observations."""

from pathlib import Path

import pytest

from iuphar_target_class.gold_subject_qualification import _review_sources, main


ROOT = (
    Path(__file__).resolve().parents[3] / "data/iuphar_target_class/gold-qualification"
)
SUBJECTS = sorted(
    path.name for path in ROOT.iterdir() if path.is_dir() and path.name.isdecimal()
)


@pytest.mark.parametrize("issue", SUBJECTS)
def test_published_subject_replays_exactly(issue):
    assert main(["--issue", issue]) == 0


def test_blind_review_rejects_a_path_outside_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "review.json"
    outside.write_text("[]", encoding="utf-8")
    monkeypatch.chdir(workspace)

    with pytest.raises(ValueError, match="inside the working directory"):
        _review_sources(outside)
