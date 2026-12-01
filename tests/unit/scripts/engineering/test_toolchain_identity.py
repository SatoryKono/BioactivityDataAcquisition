"""Offline checks for the pilot toolchain identity contract."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl_engineering import toolchain_identity as identity


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("none", None),
        ("content", "toolchain_content_mismatch"),
        ("version", "toolchain_version_mismatch"),
        ("missing", "toolchain_unavailable"),
        ("shadow", "toolchain_import_location_mismatch"),
    ],
)
def test_pilot_package_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, expected: str | None
) -> None:
    root = tmp_path / "research_devkit"
    root.mkdir()
    init = root / "__init__.py"
    init.write_bytes(b"# fixture\n")
    release = {
        "distribution": "toolkit",
        "version": "0.1.0",
        "files": {init.name: hashlib.sha256(init.read_bytes()).hexdigest()},
    }
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(release), encoding="utf-8")
    pkg = SimpleNamespace(
        version="0.2.0" if change == "version" else "0.1.0",
        locate_file=lambda name: tmp_path / name,
    )
    monkeypatch.setattr(identity, "distribution", lambda _name: pkg)
    origin = tmp_path / "shadow.py" if change == "shadow" else init
    monkeypatch.setattr(
        identity, "find_spec", lambda _name: SimpleNamespace(origin=str(origin))
    )
    if change == "content":
        init.write_bytes(b"# changed\n")
    if change == "missing":
        manifest.unlink()
    assert identity.evidence_toolchain_error(manifest) == expected
