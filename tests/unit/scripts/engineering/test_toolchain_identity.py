"""Offline checks for the pilot toolchain identity contract."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioetl_engineering import toolchain_identity as identity


def _write_release(root: Path, files: dict[str, Path]) -> Path:
    release = {
        "distribution": "toolkit",
        "version": "0.1.0",
        "files": {
            path.relative_to(root).as_posix(): hashlib.sha256(
                path.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for path in files.values()
        },
    }
    manifest = root.parent / "release.json"
    manifest.write_text(json.dumps(release), encoding="utf-8")
    return manifest


def _install_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, shadow: bool = False
) -> tuple[Path, Path]:
    root = tmp_path / "research_devkit"
    evidence = root / "evidence"
    evidence.mkdir(parents=True)
    init = root / "__init__.py"
    evidence_init = evidence / "__init__.py"
    verify = evidence / "verify.py"
    init.write_bytes(b"# package\n")
    evidence_init.write_bytes(b"# evidence\n")
    verify.write_bytes(b'LOADED_FROM = "source"\nMARKER = "verified-source"\n')
    # Poisoned bytecode cache must not affect SourceFileLoader.
    cache = evidence / "__pycache__"
    cache.mkdir()
    (cache / "verify.cpython-312.pyc").write_bytes(b"not-a-real-pyc-but-present")
    manifest = _write_release(
        root, {"init": init, "evidence_init": evidence_init, "verify": verify}
    )
    pkg = SimpleNamespace(version="0.1.0", locate_file=lambda name: tmp_path / name)
    monkeypatch.setattr(identity, "distribution", lambda _name: pkg)
    origin = tmp_path / "shadow.py" if shadow else init
    if shadow:
        origin.write_bytes(b"# shadow\n")
    monkeypatch.setattr(
        identity, "find_spec", lambda _name: SimpleNamespace(origin=str(origin))
    )
    return root, manifest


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
    root, manifest = _install_fixture(tmp_path, monkeypatch, shadow=change == "shadow")
    if change == "version":
        monkeypatch.setattr(
            identity,
            "distribution",
            lambda _name: SimpleNamespace(
                version="0.2.0", locate_file=lambda name: tmp_path / name
            ),
        )
    if change == "content":
        (root / "__init__.py").write_bytes(b"# changed\n")
    if change == "missing":
        manifest.unlink()
    assert identity.evidence_toolchain_error(manifest) == expected


def test_load_verified_evidence_verifier_uses_source_not_pycache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, manifest = _install_fixture(tmp_path, monkeypatch)
    # Seed a stale package graph that would otherwise be reused.
    sys.modules["research_devkit"] = SimpleNamespace(stale=True)  # type: ignore[assignment]
    error, module = identity.load_verified_evidence_verifier(manifest)
    assert error is None
    assert module is not None
    assert module.LOADED_FROM == "source"
    assert module.MARKER == "verified-source"
