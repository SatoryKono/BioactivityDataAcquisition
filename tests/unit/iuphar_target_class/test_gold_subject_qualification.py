"""Replay every published subject decision against the frozen observations."""

from pathlib import Path

import pytest

from iuphar_target_class.gold_subject_qualification import (
    _review_sources,
    _snapshot_file,
    main,
)

pytestmark = pytest.mark.unit


ROOT = (
    Path(__file__).resolve().parents[3] / "data/iuphar_target_class/gold-qualification"
)
SUBJECTS = sorted(
    path.name for path in ROOT.iterdir() if path.is_dir() and path.name.isdecimal()
)


@pytest.mark.parametrize("issue", SUBJECTS)
def test_published_subject_replays_exactly(issue):
    assert main(["--issue", issue]) == 0


def test_snapshot_reads_a_regular_file_in_a_selected_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    archive = tmp_path / "external-snapshot"
    archive.mkdir()
    selected = archive / "blind-review.json"
    selected.write_bytes(b"[]")
    assert _snapshot_file(archive.resolve(), selected.name) == selected.resolve()
    with pytest.raises(ValueError, match="unexpected source SHA-256"):
        _review_sources(selected)
    with pytest.raises(ValueError, match="named blind-review"):
        _review_sources(archive / "other.json")


def test_snapshot_rejects_a_file_outside_its_archive(tmp_path):
    archive = tmp_path / "selected"
    archive.mkdir()
    sibling = tmp_path / "other.json"
    sibling.write_bytes(b"[]")
    with pytest.raises(ValueError, match="within the frozen source directory"):
        _snapshot_file(archive.resolve(), str(sibling))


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
