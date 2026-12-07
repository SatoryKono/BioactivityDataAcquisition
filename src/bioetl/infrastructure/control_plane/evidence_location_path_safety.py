"""Filesystem containment checks for evidence-location data roots (RF-003).

Rejects absolute escapes and symlink/junction walks that leave a trusted alias
base. Used when opening a resolved data root — never as a READY verdict source.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationInvalidError,
)

__all__ = [
    "EVIDENCE_LOCATION_CATALOG_PATH_FIELD",
    "IUPHAR_PROFILE_REFERENCE",
    "IUPHAR_SNAPSHOT_NAME",
    "assert_path_within_trusted_base",
    "matches_iuphar_reference",
    "portable_iuphar_dependency_uri",
    "portable_iuphar_references",
    "reject_symlink_or_junction",
    "safe_iuphar_release_relative",
]

# Shared Sonar-safe field label for catalog containment checks.
EVIDENCE_LOCATION_CATALOG_PATH_FIELD = "evidence location catalog path"


def _normalize_resolved_path(path: Path) -> Path:
    """Normalize Win32 extended-length paths before containment comparison."""
    if os.name != "nt":
        return path
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + text[8:])
    if text.startswith("\\\\?\\"):
        return Path(text[4:])
    return path


def reject_symlink_or_junction(path: Path, *, field_name: str = "path") -> None:
    """Raise when ``path`` itself is a symlink or Windows junction."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise EvidenceLocationInvalidError(
            f"{field_name} is not readable for containment checks"
        ) from exc
    if stat.S_ISLNK(metadata.st_mode) or path.is_junction():
        raise EvidenceLocationInvalidError(
            f"{field_name} rejects symlink or junction escape"
        )


def _require_absolute_pair(
    candidate: Path,
    trusted_base: Path,
    *,
    field_name: str,
) -> tuple[Path, Path]:
    base = Path(trusted_base)
    target = Path(candidate)
    if not base.is_absolute():
        raise EvidenceLocationInvalidError("trusted evidence base must be absolute")
    if not target.is_absolute():
        raise EvidenceLocationInvalidError(
            f"{field_name} must be absolute after alias resolution"
        )
    return base, target


def _resolve_trusted_base(base: Path) -> Path:
    try:
        return _normalize_resolved_path(base.resolve(strict=False))
    except OSError as exc:
        raise EvidenceLocationInvalidError(
            "trusted evidence base is not resolvable"
        ) from exc


def _relative_under_base(
    target: Path,
    base_resolved: Path,
    *,
    field_name: str,
) -> tuple[Path, Path]:
    """Return ``(relative, normalized_target)`` under ``base_resolved``."""
    try:
        return target.relative_to(base_resolved), target
    except ValueError:
        pass
    try:
        target_resolved = _normalize_resolved_path(target.resolve(strict=False))
    except OSError as exc:
        raise EvidenceLocationInvalidError(
            f"{field_name} is not resolvable within the trusted base"
        ) from exc
    if not target_resolved.is_relative_to(base_resolved):
        raise EvidenceLocationInvalidError(
            f"{field_name} escapes the trusted evidence alias base"
        )
    return target_resolved.relative_to(base_resolved), target_resolved


def _reject_link_chain(
    base_resolved: Path,
    relative: Path,
    *,
    field_name: str,
) -> None:
    cursor = base_resolved
    for part in relative.parts:
        cursor = cursor / part
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise EvidenceLocationInvalidError(
                f"{field_name} containment check failed"
            ) from exc
        if stat.S_ISLNK(metadata.st_mode) or cursor.is_junction():
            raise EvidenceLocationInvalidError(
                f"{field_name} rejects symlink or junction escape"
            )


def _finalize_within_base(
    target: Path,
    base_resolved: Path,
    *,
    field_name: str,
) -> Path:
    try:
        final = _normalize_resolved_path(target.resolve(strict=False))
    except OSError as exc:
        raise EvidenceLocationInvalidError(
            f"{field_name} is not resolvable within the trusted base"
        ) from exc
    if not final.is_relative_to(base_resolved):
        raise EvidenceLocationInvalidError(
            f"{field_name} escapes the trusted evidence alias base"
        )
    return final


def assert_path_within_trusted_base(
    candidate: Path,
    *,
    trusted_base: Path,
    field_name: str = "data_root",
) -> Path:
    """Return a resolved ``candidate`` that stays under ``trusted_base``.

    Every existing component from the trusted base down to ``candidate`` is
    inspected with ``lstat`` so a symlink/junction cannot walk outside the
    alias base. Missing leaf directories are allowed (empty roots may still be
    opened for read-only lookup).
    """
    base, target = _require_absolute_pair(
        candidate, trusted_base, field_name=field_name
    )
    base_resolved = _resolve_trusted_base(base)
    relative, target = _relative_under_base(
        target, base_resolved, field_name=field_name
    )
    _reject_link_chain(base_resolved, relative, field_name=field_name)
    return _finalize_within_base(target, base_resolved, field_name=field_name)


IUPHAR_PROFILE_REFERENCE = re.compile(
    r"configs/reference/iuphar/(?:"
    r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?/profile\.json"
    r"|2026\.3\.1/profile-(?:exchanger-v2|gold-family-v3(?:\.1)?)\.json)"
)
IUPHAR_SNAPSHOT_NAME = "snapshot.json"
_INVALID_WINDOWS_SEGMENT = re.compile(r'[/\\:<>"|?*\x00-\x1f]')


_LEGACY_WINDOWS_FILE = re.compile(r"file:///[A-Za-z]:/(?P<path>[^?#\\\x00-\x20]+)")


def matches_iuphar_reference(
    uri: str | None, reference: PurePosixPath, path: Path
) -> bool:
    """Match a registered release without opening the recorded URI."""
    if uri is None:
        return False
    if uri in {reference.as_posix(), path.as_uri()}:
        return True
    legacy = _LEGACY_WINDOWS_FILE.fullmatch(uri)
    if legacy is None:
        return False
    try:
        relative = safe_iuphar_release_relative(legacy["path"], encoded=True)
    except UnicodeDecodeError:
        return False
    if relative is None:
        return False
    parts = relative.parts
    return len(parts) > len(reference.parts) and (
        tuple(part.casefold() for part in parts[-len(reference.parts) :])
        == tuple(part.casefold() for part in reference.parts)
    )


def portable_iuphar_references(
    configured_profile: str | None,
    profile_uri: str,
    snapshot_uri: str,
    *,
    configs_root: Path,
) -> tuple[str, str]:
    """Keep a repository-relative reference only for the loaded release pair."""
    original = (profile_uri, snapshot_uri)
    if (
        configured_profile is None
        or IUPHAR_PROFILE_REFERENCE.fullmatch(configured_profile) is None
    ):
        return original
    reference = PurePosixPath(configured_profile)
    local_profile = configs_root.joinpath(*reference.parts[1:])
    local_snapshot = local_profile.with_name(IUPHAR_SNAPSHOT_NAME)
    loaded_release_pair = local_profile.as_uri(), local_snapshot.as_uri()
    if original == loaded_release_pair:
        return reference.as_posix(), reference.with_name(
            IUPHAR_SNAPSHOT_NAME
        ).as_posix()
    return original


def portable_iuphar_dependency_uri(
    uri: str | None, profile_reference: str, *, configs_root: Path
) -> str | None:
    """Relativize loaded release dependencies only within the release directory."""
    if uri is None or IUPHAR_PROFILE_REFERENCE.fullmatch(profile_reference) is None:
        return uri
    release_reference = PurePosixPath(profile_reference).parent
    release = configs_root.joinpath(*release_reference.parts[1:])
    prefix = release.as_uri() + "/"
    if not uri.startswith(prefix):
        return uri
    try:
        relative = safe_iuphar_release_relative(uri.removeprefix(prefix), encoded=True)
        if relative is not None and release.joinpath(*relative.parts).as_uri() == uri:
            return release_reference.joinpath(relative).as_posix()
    except (UnicodeError, ValueError):
        pass
    return uri


def safe_iuphar_release_relative(
    value: str, *, encoded: bool = False
) -> PurePosixPath | None:
    parts = value.split("/")
    if encoded:
        parts = [unquote(part, errors="strict") for part in parts]
    if any(
        part in {"", ".", ".."} or _INVALID_WINDOWS_SEGMENT.search(part)
        for part in parts
    ):
        return None
    return PurePosixPath(*parts)
