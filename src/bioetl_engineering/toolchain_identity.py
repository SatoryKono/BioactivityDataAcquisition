"""Compare the pilot installation with the reviewed package content manifest."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType

_RELEASE_SET = (
    Path(__file__).resolve().parents[2] / "configs/quality/engineering_release_set.json"
)
_VERIFIER_MODULE = "research_devkit.evidence.verify"
_PACKAGE_NAME = "research_devkit"
_INIT_MODULE = "__init__.py"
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
    ``__pycache__`` ``.pyc``. Compile and ``exec`` the verified bytes, and preload
    every in-package ``.py`` from the release set before returning the verifier.
    """
    root, files, error = _verified_toolchain_root(manifest)
    if error is not None or root is None or files is None:
        return error or "toolchain_unavailable", None
    try:
        module = _load_verified_package_graph(root, files, _VERIFIER_MODULE)
    except (OSError, ImportError, ValueError, TypeError, SyntaxError, UnicodeError):
        return "toolchain_unavailable", None
    return None, module


def _verified_toolchain_root(
    manifest: Path,
) -> tuple[Path | None, dict[str, str] | None, str | None]:
    try:
        release = json.loads(manifest.read_bytes())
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
    # Drop any previously exec'd package graph so find_spec resolves the
    # installed distribution instead of a ModuleType with __spec__ is None.
    _purge_package_modules()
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
    commit = payload.get("vcs_info", {}).get("commit_id")
    if not isinstance(commit, str) or not commit:
        raise KeyError("revision")
    return commit


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload.replace(b"\r\n", b"\n")).hexdigest()


def _load_verified_package_graph(
    root: Path, files: dict[str, str], target: str
) -> ModuleType:
    """Exec every verified ``.py`` under ``root``, then return ``target``."""
    if target != _PACKAGE_NAME and not target.startswith(f"{_PACKAGE_NAME}."):
        raise ValueError(f"refusing to load unscoped module: {target}")
    _purge_package_modules()
    py_files = sorted(
        (
            relative
            for relative in files
            if relative.endswith(".py") and "__pycache__" not in relative.split("/")
        ),
        key=_module_load_order,
    )
    loaded: dict[str, ModuleType] = {}
    for relative in py_files:
        module_name = _module_name_for(relative)
        if module_name is None:
            continue
        path = root.joinpath(*relative.split("/"))
        loaded[module_name] = _exec_verified_source(module_name, path, files[relative])
    if target not in loaded:
        raise ImportError(f"verified source missing for {target}")
    return loaded[target]


def _module_load_order(relative: str) -> tuple[int, int, str]:
    parts = relative.split("/")
    init_rank = 0 if parts[-1] == _INIT_MODULE else 1
    return (len(parts), init_rank, relative)


def _module_name_for(relative: str) -> str | None:
    if not relative.endswith(".py"):
        return None
    parts = Path(relative).parts
    mid = parts[:-1] if parts[-1] == _INIT_MODULE else (*parts[:-1], parts[-1][:-3])
    if not mid:
        return _PACKAGE_NAME
    return ".".join((_PACKAGE_NAME, *mid))


def _exec_verified_source(name: str, path: Path, expected_digest: str) -> ModuleType:
    """Compile and exec the exact verified source bytes; never read ``.pyc``."""
    resolved = path.resolve(strict=True)
    raw = resolved.read_bytes()
    normalized = raw.replace(b"\r\n", b"\n")
    if _digest(raw) != expected_digest:
        raise ValueError("toolchain_content_mismatch")
    code = compile(
        normalized.decode("utf-8"),
        str(resolved),
        "exec",
        dont_inherit=True,
    )
    module = ModuleType(name)
    module.__file__ = str(resolved)
    if path.name == _INIT_MODULE:
        module.__path__ = [str(resolved.parent)]
        module.__package__ = name
    else:
        module.__package__ = name.rpartition(".")[0]
    module.__loader__ = None
    module.__spec__ = None
    sys.modules[name] = module
    exec(code, module.__dict__)
    return module
