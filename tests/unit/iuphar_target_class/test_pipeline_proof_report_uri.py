"""Report evidence URI shape for durable pipeline proof verification."""

from __future__ import annotations

import pytest

from iuphar_target_class.pipeline_proof import _has_nonempty_file_uri_path

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("uri", "ok"),
    [
        ("file:", False),
        ("file://", False),
        ("file:///", False),
        ("http://example/x", False),
        ("file:///tmp/proof.json", True),
        ("file:engineering-evidence/proofs/0002-pipeline_proof/manifest.json", True),
    ],
)
def test_evidence_manifest_uri_requires_nonempty_file_path(uri: str, ok: bool) -> None:
    assert _has_nonempty_file_uri_path(uri) is ok
