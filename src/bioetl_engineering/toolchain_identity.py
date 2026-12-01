"""Compare the pilot installation with the reviewed package content manifest."""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from pathlib import Path

_RELEASE_SET = (
    Path(__file__).resolve().parents[2] / "configs/quality/engineering_release_set.json"
)


def evidence_toolchain_error(manifest: Path = _RELEASE_SET) -> str | None:
    """Return a stable finding when the installed verifier cannot be identified."""
    try:
        release = json.loads(manifest.read_bytes())
        dist = distribution("toolkit")
        if release["distribution"] != "toolkit" or dist.version != release["version"]:
            return "toolchain_version_mismatch"
        root = Path(dist.locate_file("research_devkit")).resolve(strict=True)
        spec = find_spec("research_devkit")
        if (
            spec is None
            or not spec.origin
            or Path(spec.origin).resolve() != root / "__init__.py"
        ):
            return "toolchain_import_location_mismatch"
        expected = release["files"]
        actual = {
            p.relative_to(root).as_posix(): hashlib.sha256(
                p.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.relative_to(root).parts
        }
        if actual != expected:
            return "toolchain_content_mismatch"
    except (
        OSError,
        PackageNotFoundError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
    ):
        return "toolchain_unavailable"
    return None
