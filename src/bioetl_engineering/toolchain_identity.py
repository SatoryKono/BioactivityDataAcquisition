"""Compare the pilot installation with the reviewed package content manifest."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType

_RELEASE_SET = (
    Path(__file__).resolve().parents[2] / "configs/quality/engineering_release_set.json"
)
_VERIFIER_MODULE = "research_devkit.evidence.verify"
_PACKAGE_NAME = "research_devkit"


def evidence_toolchain_error(manifest: Path = _RELEASE_SET) -> str | None:
    """Return a stable finding when the installed verifier cannot be identified."""
    root, error = _verified_toolchain_root(manifest)
    if error is not None:
        return error
    assert root is not None
    return None


def load_verified_evidence_verifier(
    manifest: Path = _RELEASE_SET,
) -> tuple[str | None, ModuleType | None]:
    """Load the RF-003 verifier from verified ``.py`` sources only.

    Source hashes matching the manifest do not prove that ``import_module``
    would execute those sources: existing ``__pycache__`` ``.pyc`` files can
    still be read even when ``PYTHONDONTWRITEBYTECODE=1``. Load via
    ``SourceFileLoader`` from the checked paths instead.
    """
    root, error = _verified_toolchain_root(manifest)
    if error is not None or root is None:
        return error or "toolchain_unavailable", None
    try:
        module = _load_package_module_from_sources(root, _VERIFIER_MODULE)
    except (OSError, ImportError, ValueError, TypeError):
        return "toolchain_unavailable", None
    return None, module


def _verified_toolchain_root(
    manifest: Path,
) -> tuple[Path | None, str | None]:
    try:
        release = json.loads(manifest.read_bytes())
        dist = distribution("toolkit")
        if release["distribution"] != "toolkit" or dist.version != release["version"]:
            return None, "toolchain_version_mismatch"
        root = Path(dist.locate_file(_PACKAGE_NAME)).resolve(strict=True)
        spec = find_spec(_PACKAGE_NAME)
        if (
            spec is None
            or not spec.origin
            or Path(spec.origin).resolve() != root / "__init__.py"
        ):
            return None, "toolchain_import_location_mismatch"
        expected = release["files"]
        actual = {
            p.relative_to(root).as_posix(): hashlib.sha256(
                p.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.relative_to(root).parts
        }
        if actual != expected:
            return None, "toolchain_content_mismatch"
    except (
        OSError,
        PackageNotFoundError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
    ):
        return None, "toolchain_unavailable"
    return root, None


def _load_package_module_from_sources(root: Path, module_name: str) -> ModuleType:
    """Execute ``module_name`` and its parents from ``.py`` files under ``root``."""
    if module_name != _PACKAGE_NAME and not module_name.startswith(f"{_PACKAGE_NAME}."):
        raise ValueError(f"refusing to load unscoped module: {module_name}")
    relative = module_name.removeprefix(f"{_PACKAGE_NAME}.")
    parts = () if relative == module_name else tuple(relative.split("."))
    # Drop any previously imported package graph so we never reuse a bytecode load.
    for key in list(sys.modules):
        if key == _PACKAGE_NAME or key.startswith(f"{_PACKAGE_NAME}."):
            del sys.modules[key]
    current = root
    loaded_name = _PACKAGE_NAME
    module = _exec_source_module(loaded_name, current / "__init__.py")
    for part in parts:
        current = current / part
        loaded_name = f"{loaded_name}.{part}"
        init = current / "__init__.py"
        if init.is_file():
            module = _exec_source_module(loaded_name, init)
            continue
        source = current.with_suffix(".py")
        if not source.is_file():
            raise ImportError(f"verified source missing for {loaded_name}: {source}")
        module = _exec_source_module(loaded_name, source)
    return module


def _exec_source_module(name: str, path: Path) -> ModuleType:
    """Load one module strictly from a ``.py`` path, ignoring bytecode caches."""
    loader = SourceFileLoader(name, str(path.resolve(strict=True)))
    spec = importlib.util.spec_from_loader(name, loader)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot build source loader for {name}")
    module = importlib.util.module_from_spec(spec)
    if path.name == "__init__.py":
        module.__path__ = [str(path.parent)]
        module.__package__ = name
    else:
        module.__package__ = name.rpartition(".")[0]
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
