"""Verify isolated, unreviewed extended candidates."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ._extended_candidate_rebuild import (
    _EXTENDED_FAMILY_CSV,
    _EXTENDED_TARGET_CSV,
    _rebuild_extended_candidate,
)
from ._manifest import checked_bytes, checked_document, header, require_sha256


@dataclass(frozen=True, slots=True)
class IsolatedExtendedCandidate:
    """Unreviewed CSV facts, not a production profile or accepted reference."""

    snapshot_bytes: bytes
    profile_sha256: str
    snapshot_sha256: str


def _validate_profile(profile: Mapping[str, object]) -> None:
    if (
        set(profile)
        != {
            "artifact",
            "schema_version",
            "data_version",
            "rule_version",
            "deterministic",
            "provenance_tracked",
            "curator_reviewed",
            "acceptance",
            "snapshot",
            "sources",
        }
        or profile.get("data_version") != "extended-v1"
        or profile.get("rule_version") != "ex-007-csv-literal-v2"
        or profile.get("deterministic") is not True
        or profile.get("provenance_tracked") is not True
        or profile.get("curator_reviewed") is not False
        or "acceptance" not in profile
        or profile["acceptance"] is not None
    ):
        raise ValueError("unsupported or accepted extended candidate")


def _load_snapshot(path: Path, profile: Mapping[str, object]) -> tuple[bytes, str]:
    reference = profile.get("snapshot")
    if (
        not isinstance(reference, dict)
        or set(reference) != {"path", "sha256"}
        or reference.get("path") != "snapshot.json"
    ):
        raise ValueError("invalid extended candidate snapshot reference")
    snapshot_hash = require_sha256(reference.get("sha256"))
    snapshot_raw = checked_bytes(path.parent / "snapshot.json", snapshot_hash)
    return snapshot_raw, snapshot_hash


def _load_sources(
    path: Path, profile: Mapping[str, object]
) -> tuple[dict[str, bytes], Mapping[str, object]]:
    sources = profile.get("sources")
    names = (_EXTENDED_FAMILY_CSV, _EXTENDED_TARGET_CSV)
    if not isinstance(sources, dict) or set(sources) != set(names):
        raise ValueError("invalid extended candidate source set")
    raw_sources = {}
    for name in names:
        source = sources[name]
        expected_path = f"../2026.3.1/sources/reviewed/{name}"
        if (
            not isinstance(source, dict)
            or set(source) != {"path", "sha256"}
            or source.get("path") != expected_path
        ):
            raise ValueError("invalid extended candidate source path")
        source_path = (path.parent / expected_path).resolve()
        expected_root = (path.parent.parent / "2026.3.1/sources/reviewed").resolve()
        if source_path.parent != expected_root:
            raise ValueError("extended candidate source escapes source directory")
        raw_sources[name] = checked_bytes(
            source_path, require_sha256(source.get("sha256"))
        )
    return raw_sources, sources


def load_isolated_extended_candidate(
    path: Path, expected_sha256: str, *, usage: str
) -> IsolatedExtendedCandidate:
    """Verify the EX-007 literal candidate for isolated qualification only.

    This deliberately returns bytes rather than an IndexedSnapshot or a profile:
    provenance-tracked CSV facts are not curator-approved relations.
    """
    if usage != "isolated_qualification":
        raise ValueError("extended candidate requires isolated_qualification usage")
    path = path.resolve()
    profile = checked_document(path, expected_sha256)
    header(profile, "bioetl_iuphar_extended_candidate_profile", versions=(2,))
    _validate_profile(profile)
    snapshot_raw, snapshot_hash = _load_snapshot(path, profile)
    raw_sources, sources = _load_sources(path, profile)
    rebuilt = _rebuild_extended_candidate(raw_sources, sources)
    if snapshot_raw != rebuilt:
        raise ValueError("extended candidate differs from deterministic CSV rebuild")
    return IsolatedExtendedCandidate(
        snapshot_raw, require_sha256(expected_sha256), snapshot_hash
    )
