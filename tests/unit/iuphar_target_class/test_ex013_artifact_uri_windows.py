"""Work-dir receipt file URIs must preserve Windows drive letters."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import pytest

from scripts.engineering.qa.iuphar_ex013_self_qualify import _artifact_source_path

pytestmark = pytest.mark.unit


def test_artifact_source_path_matches_url2pathname_for_windows_drive() -> None:
    uri = "file:///D:/github/BioactivityDataAcquisition/work/manifest.json"
    assert _artifact_source_path(uri) == Path(
        url2pathname(unquote(urlparse(uri).path))
    )
