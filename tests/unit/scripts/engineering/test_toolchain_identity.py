"""Offline checks for the pilot toolchain identity contract."""

from __future__ import annotations

import hashlib
import json
import py_compile
import sys
from collections.abc import Iterator
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import CodeType, SimpleNamespace

import pytest

from bioetl_engineering import toolchain_identity as identity

pytestmark = pytest.mark.unit

_REVISION = "26eff27fe159f5fdbeba387f50fef007c032992b"
_NAMESPACE = "research_devkit"


@pytest.fixture(autouse=True)
def restore_toolkit_modules() -> Iterator[None]:
    """Do not expose the synthetic wheel to tests of the actual installation."""
    prefix = f"{_NAMESPACE}."
    previous = {
        name: module
        for name, module in sys.modules.copy().items()
        if name == _NAMESPACE or name.startswith(prefix)
    }
    try:
        yield
    finally:
        for name in tuple(sys.modules):
            if name == _NAMESPACE or name.startswith(prefix):
                del sys.modules[name]
        sys.modules.update(previous)



def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _write_release(
    root: Path,
    files: dict[str, Path],
    *,
    revision: str = _REVISION,
    namespace: str = _NAMESPACE,
    version: str = "0.1.0",
) -> Path:
    release = {
        "distribution": "toolkit",
        "version": version,
        "revision": revision,
        "namespace": namespace,
        "files": {
            path.relative_to(root).as_posix(): _digest(path) for path in files.values()
        },
    }
    manifest = root.parent / "release.json"
    manifest.write_text(json.dumps(release), encoding="utf-8")
    return manifest


def _direct_url(revision: str = _REVISION) -> str:
    return json.dumps(
        {
            "url": "https://github.com/SatoryKono/engineering.git",
            "vcs_info": {"vcs": "git", "commit_id": revision},
        }
    )


def _bind_distribution(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    version: str = "0.1.0",
    revision: str = _REVISION,
    shadow: bool = False,
    origin: Path | None = None,
) -> None:
    texts = {"direct_url.json": _direct_url(revision)}

    def read_text(name: str) -> str | None:
        return texts.get(name)

    pkg = SimpleNamespace(
        version=version,
        locate_file=lambda name: tmp_path / name,
        read_text=read_text,
    )
    monkeypatch.setattr(identity, "distribution", lambda _name: pkg)
    init = tmp_path / _NAMESPACE / "__init__.py"
    resolved_origin = origin
    if shadow:
        resolved_origin = tmp_path / "shadow.py"
        resolved_origin.write_bytes(b"# shadow\n")
    if resolved_origin is None:
        resolved_origin = init
    monkeypatch.setattr(
        identity,
        "find_spec",
        lambda _name: SimpleNamespace(origin=str(resolved_origin)),
    )


def _install_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    shadow: bool = False,
    with_valid_bytecode: bool = False,
) -> tuple[Path, Path]:
    root = tmp_path / _NAMESPACE
    evidence = root / "evidence"
    evidence.mkdir(parents=True)
    init = root / "__init__.py"
    evidence_init = evidence / "__init__.py"
    dep = evidence / "markers.py"
    verify = evidence / "verify.py"
    init.write_bytes(b"# package\n")
    evidence_init.write_bytes(b"# evidence\n")
    if with_valid_bytecode:
        # Compile bytecode from distinguishable markers, then replace sources.
        dep.write_bytes(b'DEP_MARKER = "bytecode-dep"\n')
        verify.write_bytes(
            b"from .markers import DEP_MARKER\n"
            b'VERIFIER_MARKER = "bytecode-verifier"\n'
            b"LOADED_DEP = DEP_MARKER\n"
        )
        py_compile.compile(str(dep), doraise=True)
        py_compile.compile(str(verify), doraise=True)
        dep.write_bytes(b'DEP_MARKER = "source-dep"\n')
        verify.write_bytes(
            b"from .markers import DEP_MARKER\n"
            b'VERIFIER_MARKER = "source-verifier"\n'
            b"LOADED_DEP = DEP_MARKER\n"
        )
    else:
        dep.write_bytes(b'DEP_MARKER = "source-dep"\n')
        verify.write_bytes(
            b"from .markers import DEP_MARKER\n"
            b'VERIFIER_MARKER = "source-verifier"\n'
            b"LOADED_DEP = DEP_MARKER\n"
        )
        cache = evidence / "__pycache__"
        cache.mkdir(exist_ok=True)
        (cache / "verify.cpython-312.pyc").write_bytes(b"not-a-real-pyc-but-present")
    manifest = _write_release(
        root,
        {
            "init": init,
            "evidence_init": evidence_init,
            "dep": dep,
            "verify": verify,
        },
    )
    _bind_distribution(monkeypatch, tmp_path, shadow=shadow)
    return root, manifest


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("none", None),
        ("content", "toolchain_content_mismatch"),
        ("version", "toolchain_version_mismatch"),
        ("missing", "toolchain_unavailable"),
        ("shadow", "toolchain_import_location_mismatch"),
        ("revision", "toolchain_revision_mismatch"),
        ("namespace", "toolchain_namespace_mismatch"),
        ("revision_meta", "toolchain_unavailable"),
        ("namespace_meta", "toolchain_unavailable"),
    ],
)
def test_pilot_package_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, expected: str | None
) -> None:
    root, manifest = _install_fixture(tmp_path, monkeypatch, shadow=change == "shadow")
    if change == "version":
        _bind_distribution(monkeypatch, tmp_path, version="0.2.0")
    if change == "content":
        (root / "__init__.py").write_bytes(b"# changed\n")
    if change == "missing":
        manifest.unlink()
    if change == "revision":
        _bind_distribution(
            monkeypatch, tmp_path, revision="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        )
    if change == "namespace":
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["namespace"] = "other_namespace"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
    if change == "revision_meta":
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["revision"] = "not-a-git-sha"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
    if change == "namespace_meta":
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["namespace"] = ""
        manifest.write_text(json.dumps(payload), encoding="utf-8")
    assert identity.evidence_toolchain_error(manifest) == expected


def test_load_verified_evidence_verifier_executes_source_over_valid_pyc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, manifest = _install_fixture(tmp_path, monkeypatch, with_valid_bytecode=True)
    sys.modules["research_devkit"] = SimpleNamespace(stale=True)  # type: ignore[assignment]
    error, module = identity.load_verified_evidence_verifier(manifest)
    assert error is None
    assert module is not None
    assert module.VERIFIER_MARKER == "source-verifier"
    assert module.LOADED_DEP == "source-dep"
    markers = sys.modules["research_devkit.evidence.markers"]
    assert markers.DEP_MARKER == "source-dep"


def test_load_verified_evidence_verifier_is_reentrant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeated verification must reload successfully in the same process."""
    _root, manifest = _install_fixture(tmp_path, monkeypatch)
    first_error, first = identity.load_verified_evidence_verifier(manifest)
    assert first_error is None and first is not None
    second_error, second = identity.load_verified_evidence_verifier(manifest)
    assert second_error is None and second is not None
    assert second.VERIFIER_MARKER == "source-verifier"
    assert second is not first


def test_init_imports_use_verified_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Imports made by package initializers must use the verified source loader."""
    root, manifest = _install_fixture(tmp_path, monkeypatch)
    monkeypatch.syspath_prepend(str(tmp_path))
    init = root / "__init__.py"
    init.write_text("from .evidence.markers import DEP_MARKER\n", encoding="utf-8")
    release = json.loads(manifest.read_text(encoding="utf-8"))
    release["files"]["__init__.py"] = _digest(init)
    manifest.write_text(json.dumps(release), encoding="utf-8")
    original = SourceFileLoader.get_code

    def check_loader(loader: SourceFileLoader, fullname: str) -> CodeType | None:
        if fullname.startswith(f"{_NAMESPACE}."):
            pytest.fail(f"default filesystem loader used for {fullname}")
        return original(loader, fullname)

    monkeypatch.setattr(SourceFileLoader, "get_code", check_loader)
    error, module = identity.load_verified_evidence_verifier(manifest)
    assert error is None and module is not None
    assert module.LOADED_DEP == "source-dep"


@pytest.mark.parametrize("payload", ["[]", '{"vcs_info": null}', '{"vcs_info": []}'])
def test_malformed_install_metadata_returns_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    _, manifest = _install_fixture(tmp_path, monkeypatch)
    dist = identity.distribution("toolkit")
    monkeypatch.setattr(dist, "read_text", lambda _name: payload)
    assert identity.evidence_toolchain_error(manifest) == "toolchain_unavailable"
