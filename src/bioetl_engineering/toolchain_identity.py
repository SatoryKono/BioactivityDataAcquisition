"""Compare the pilot installation with the reviewed package content manifest."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib import import_module
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import spec_from_loader
from pathlib import Path
from threading import RLock
from types import ModuleType

_RELEASE_SET = (
    Path(__file__).resolve().parents[2] / "configs/quality/engineering_release_set.json"
)
_VERIFIER_MODULE = "research_devkit.evidence.verify"
_PACKAGE_NAME = "research_devkit"
_INIT_MODULE = "__init__.py"
_IMPORT_LOCK = RLock()
find_spec = PathFinder.find_spec
_REVISION_HEX = 40
_HEX_DIGITS = frozenset("0123456789abcdef")


def evidence_toolchain_error(manifest: Path = _RELEASE_SET) -> str | None:
    """Return a stable finding when the installed verifier cannot be identified."""
    root, _files, error = _verified_toolchain_root(manifest)
    if error is not None:
        return error
    assert root is not None
    return None


def load_verified_evidence_verifier(
    manifest: Path = _RELEASE_SET,
) -> tuple[str | None, ModuleType | None]:
    """Load the RF-003 verifier by executing verified source bytes only.

    Matching SHA-256 digests of ``.py`` files does not prove that CPython would
    execute those bytes: ``SourceLoader.get_code`` may still prefer a valid
    ``__pycache__`` ``.pyc``. Compile and ``exec`` the verified bytes, and load
    in-package dependencies through the same verified loader.
    """
    root, files, error = _verified_toolchain_root(manifest)
    if error is not None or root is None or files is None:
        return error or "toolchain_unavailable", None
    try:
        with _IMPORT_LOCK:
            module = _load_verified_package_graph(root, files, _VERIFIER_MODULE)
    except (OSError, ImportError, ValueError, TypeError, SyntaxError, UnicodeError):
        return "toolchain_unavailable", None
    return None, module


def _verified_toolchain_root(
    manifest: Path,
) -> tuple[Path | None, dict[str, str] | None, str | None]:
    try:
        release = json.loads(manifest.read_bytes())
        if not isinstance(release, dict):
            return None, None, "toolchain_unavailable"
        dist = distribution("toolkit")
        bound = _bind_release_identity(release, dist)
        if isinstance(bound, str):
            return None, None, bound
        namespace, expected = bound
        located = _locate_import_root(dist, namespace)
        if isinstance(located, str):
            return None, None, located
        matched = _match_release_files(located, expected)
        if isinstance(matched, str):
            return None, None, matched
    except (
        OSError,
        PackageNotFoundError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
        json.JSONDecodeError,
    ):
        return None, None, "toolchain_unavailable"
    return located, matched, None


def _bind_release_identity(
    release: dict[str, object], dist: object
) -> tuple[str, dict[str, object]] | str:
    version = getattr(dist, "version", None)
    if release.get("distribution") != "toolkit" or version != release.get("version"):
        return "toolchain_version_mismatch"
    namespace = release.get("namespace")
    revision = release.get("revision")
    expected = release.get("files")
    if not isinstance(namespace, str) or not namespace:
        return "toolchain_unavailable"
    if namespace != _PACKAGE_NAME:
        return "toolchain_namespace_mismatch"
    if not isinstance(revision, str) or len(revision) != _REVISION_HEX:
        return "toolchain_unavailable"
    if not all(ch in _HEX_DIGITS for ch in revision):
        return "toolchain_unavailable"
    if not isinstance(expected, dict) or not expected:
        return "toolchain_unavailable"
    if _installed_revision(dist) != revision:
        return "toolchain_revision_mismatch"
    return namespace, expected


def _locate_import_root(dist: object, namespace: str) -> Path | str:
    locate_file = getattr(dist, "locate_file", None)
    if not callable(locate_file):
        raise TypeError("locate_file")
    root = Path(locate_file(namespace)).resolve(strict=True)
    if root.name != namespace:
        return "toolchain_namespace_mismatch"
    spec = find_spec(namespace)
    if (
        spec is None
        or not spec.origin
        or Path(spec.origin).resolve() != root / _INIT_MODULE
    ):
        return "toolchain_import_location_mismatch"
    return root


def _match_release_files(
    root: Path, expected: dict[str, object]
) -> dict[str, str] | str:
    actual = {
        path.relative_to(root).as_posix(): _digest(path.read_bytes())
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.relative_to(root).parts
    }
    canonical = {str(key): str(value) for key, value in expected.items()}
    if actual != canonical:
        return "toolchain_content_mismatch"
    return canonical


def _purge_package_modules() -> None:
    for key in tuple(sys.modules):
        if key == _PACKAGE_NAME or key.startswith(f"{_PACKAGE_NAME}."):
            del sys.modules[key]


def _installed_revision(dist: object) -> str:
    """Return the VCS commit recorded for the installed toolkit distribution."""
    read_text = getattr(dist, "read_text", None)
    if not callable(read_text):
        raise KeyError("revision")
    raw = read_text("direct_url.json")
    if not raw:
        raise KeyError("revision")
    payload = json.loads(raw)
    vcs = payload.get("vcs_info") if isinstance(payload, dict) else None
    if not isinstance(vcs, dict) or vcs.get("vcs") != "git":
        raise KeyError("revision")
    commit = vcs.get("commit_id")
    if not isinstance(commit, str) or not commit:
        raise KeyError("revision")
    return commit


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload.replace(b"\r\n", b"\n")).hexdigest()


class _VerifiedImports(MetaPathFinder, Loader):
    """Resolve toolkit imports exclusively against the checked manifest."""

    def __init__(self, root: Path, files: dict[str, str]) -> None:
        self.root = root
        self.files = files

    def find_spec(
        self, fullname: str, _path: object = None, _target: ModuleType | None = None
    ) -> ModuleSpec | None:
        if fullname.split(".", 1)[0] != _PACKAGE_NAME:
            return None
        parts = fullname.split(".")[1:]
        package = "/".join([*parts, _INIT_MODULE])
        source = "/".join(parts) + ".py"
        is_package = package in self.files
        relative = package if is_package else source
        if relative not in self.files:
            raise ModuleNotFoundError(fullname)
        spec = spec_from_loader(fullname, self, is_package=is_package)
        if spec is None:
            raise ImportError(fullname)
        spec.origin = str(self.root / relative)
        spec.loader_state = relative
        return spec

    def exec_module(self, module: ModuleType) -> None:
        spec = module.__spec__
        if spec is None:
            raise ImportError(module.__name__)
        relative = spec.loader_state
        path = self.root / relative
        raw = path.read_bytes()
        if _digest(raw) != self.files[relative]:
            raise ValueError("toolchain_content_mismatch")
        module.__file__ = str(path)
        exec(compile(raw, str(path), "exec", dont_inherit=True), module.__dict__)


def _load_verified_package_graph(
    root: Path, files: dict[str, str], target: str
) -> ModuleType:
    finder = _VerifiedImports(root, files)
    previous = {
        name: module
        for name, module in sys.modules.copy().items()
        if name == _PACKAGE_NAME or name.startswith(f"{_PACKAGE_NAME}.")
    }
    _purge_package_modules()
    sys.meta_path.insert(0, finder)
    try:
        verifier = import_module(target)
        for relative in sorted(files):
            if relative.endswith(".py"):
                parts = relative.removesuffix(".py").split("/")
                if parts[-1] == "__init__":
                    parts.pop()
                import_module(".".join([_PACKAGE_NAME, *parts]))
        return verifier
    except BaseException:
        _purge_package_modules()
        sys.modules.update(previous)
        raise
    finally:
        sys.meta_path.remove(finder)
