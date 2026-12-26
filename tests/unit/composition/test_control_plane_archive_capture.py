"""Evidence must be retained before creating an archive."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from bioetl.composition import control_plane_archive

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("failure", [OSError, ValueError])
def test_failed_reference_capture_stops_archive_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    retain = Mock(side_effect=failure("input unavailable"))
    monkeypatch.setattr(control_plane_archive, "retain_iuphar_inputs", retain)
    manifest = Mock()
    archive = tmp_path / "archive"
    control = tmp_path / "control"
    result = control_plane_archive._create_or_verify_pack(
        manifest=manifest,
        data_root=tmp_path,
        archive_root=archive,
        report_root=None,
        control_root=control,
    )
    retain.assert_called_once_with(control, manifest)
    assert result == (False, "archive_reference_capture_failed")
    assert not archive.exists()
