"""Load an explicitly located, caller-pinned parent-fragment reference bundle."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from bioetl.domain.normalization.parent_fragments import (
    FragmentCategory,
    ParentFragmentCatalog,
)
from bioetl.infrastructure.schemas.parent_fragments import (
    FragmentDictionaryConfig,
    ParentFragmentManifest,
)

_REQUIRED_FILES = frozenset(
    [f"{category.value}.json" for category in FragmentCategory]
    + ["upstream/LICENSE", "upstream/salts.smi", "upstream/solvents.smi"]
)


def _verified_bytes(path: Path, expected_sha256: str) -> bytes:
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError(f"Parent-fragment SHA-256 mismatch: {path.name}")
    return payload


def _bundle_path(directory: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name:
        raise ValueError("Unsafe parent-fragment bundle path")
    path = (directory / name).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("Parent-fragment bundle path escapes its directory")
    return path


def load_parent_fragment_catalog(
    directory: Path, *, expected_sha256: str
) -> ParentFragmentCatalog:
    """Verify the manifest and all data/license bytes before classification.

    The caller must pin the manifest digest independently; reading a digest from
    the same mutable directory is not an authenticity check. No global config,
    filesystem discovery, toolkit, or pipeline mutation is involved.
    """
    manifest = ParentFragmentManifest.model_validate_json(
        _verified_bytes(directory / "manifest.json", expected_sha256)
    )
    if set(manifest.files) != _REQUIRED_FILES:
        raise ValueError("Unexpected or missing parent-fragment bundle files")
    payloads = {
        name: _verified_bytes(_bundle_path(directory, name), digest)
        for name, digest in manifest.files.items()
    }
    dictionaries = tuple(
        FragmentDictionaryConfig.model_validate_json(payloads[f"{category.value}.json"])
        for category in FragmentCategory
    )
    for category, dictionary in zip(FragmentCategory, dictionaries, strict=True):
        if dictionary.category != category or dictionary.version != manifest.version:
            raise ValueError("Manifest category/version mismatch")
    return ParentFragmentCatalog(
        version=manifest.version,
        sha256=expected_sha256,
        entries=tuple(e.to_domain() for d in dictionaries for e in d.entries),
    )
