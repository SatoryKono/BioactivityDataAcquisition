"""Typed candidate-dependency handler surface for migration collection."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

_IUPHAR_TARGET_CSV = "_IUPHAR_target.csv"
_IUPHAR_FAMILY_CSV = "_IUPHAR_family.csv"
_IUPHAR_SOURCE_CSVS = frozenset({_IUPHAR_TARGET_CSV, _IUPHAR_FAMILY_CSV})
_SHA256_HEX = re.compile(r"[a-f0-9]{64}\Z")


def _digest(value: object) -> str:
    if not isinstance(value, str) or _SHA256_HEX.fullmatch(value) is None:
        raise ValueError("target dependency needs a lowercase SHA256")
    return value


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError("target dependency needs an object")
    return value


def _header(
    document: Mapping[str, object], artifact: str, versions: tuple[int, ...]
) -> None:
    if (
        document.get("artifact") != artifact
        or type(document.get("schema_version")) is not int
    ):
        raise ValueError("unsupported typed target dependency")
    if document["schema_version"] not in versions:
        raise ValueError("unsupported target dependency version")


class CandidateDependencyHandlers:
    """Candidate-specific handlers using the collector's verified references."""

    def reference(self, root: Path, value: object, kind: str | None = None) -> None:
        raise NotImplementedError

    def document(self, path: Path, kind: str, expected: str | None = None) -> None:
        raise NotImplementedError

    def add_candidate_profiles(
        self,
        profile: Path,
        profile_sha256: str,
        raw_profile: Path | None,
        raw_profile_sha256: str | None,
    ) -> None:
        """Collect one candidate and its optional pinned raw companion."""
        if (raw_profile is None) != (raw_profile_sha256 is None):
            raise ValueError(
                "raw candidate profile and digest must be supplied together"
            )
        self.document(profile, "candidate_profile", _digest(profile_sha256))
        if raw_profile is not None and raw_profile_sha256 is not None:
            self.document(
                raw_profile, "raw_candidate_profile", _digest(raw_profile_sha256)
            )

    def candidate_profile(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_extended_candidate_profile", (1, 2, 3))
        if document["schema_version"] in (2, 3):
            self.literal_candidate_profile(path, document)
            return
        if (
            set(document) != {"artifact", "schema_version", "snapshot", "acceptance"}
            or document["acceptance"] is not None
        ):
            raise ValueError("unsupported extended candidate profile")
        self.reference(path.parent, document["snapshot"], "candidate_snapshot")

    def literal_candidate_profile(
        self, path: Path, document: Mapping[str, object]
    ) -> None:
        """Preserve the fixed, source-bound EX-007 qualification closure."""
        from bioetl.infrastructure.adapters.iuphar import (
            validate_isolated_candidate_profile,
        )

        validate_isolated_candidate_profile(document)
        snapshot = _mapping(document.get("snapshot"))
        if (
            set(snapshot) != {"path", "sha256"}
            or snapshot.get("path") != "snapshot.json"
        ):
            raise ValueError("invalid extended candidate snapshot reference")
        self.reference(path.parent, snapshot)
        sources = _mapping(document.get("sources"))
        if set(sources) != _IUPHAR_SOURCE_CSVS:
            raise ValueError("invalid extended candidate source set")
        for name in sorted(_IUPHAR_SOURCE_CSVS):
            source = _mapping(sources[name])
            relative = f"2026.3.1/sources/reviewed/{name}"
            if (
                set(source) != {"path", "sha256"}
                or source.get("path") != f"../{relative}"
            ):
                raise ValueError("invalid extended candidate source path")
            self.reference(
                path.parent.parent, {"path": relative, "sha256": source["sha256"]}
            )

    def raw_candidate_profile(self, path: Path, document: Mapping[str, object]) -> None:
        """Collect the pinned raw candidate and its source without path traversal."""
        _header(document, "bioetl_iuphar_raw_species_candidate_profile", (1, 2))
        snapshot = _mapping(document.get("snapshot"))
        source = _mapping(document.get("source"))
        relative = "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
        if (
            set(snapshot) != {"path", "sha256"}
            or snapshot.get("path") != "snapshot.json"
            or set(source) != {"path", "sha256"}
            or source.get("path") != f"../{relative}"
        ):
            raise ValueError("invalid raw candidate source references")
        self.reference(path.parent, snapshot)
        self.reference(
            path.parent.parent, {"path": relative, "sha256": source["sha256"]}
        )

    def candidate_snapshot(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_extended_snapshot_candidate", (1,))
        if (
            set(document)
            != {
                "artifact",
                "schema_version",
                "format",
                "base_snapshot",
                "reviewed_inputs",
                "admission_policy",
                "supplemental_csvs",
                "normalization_sha256",
            }
            or document["format"] != "gtopdb_extended_candidate_v1"
        ):
            raise ValueError("unsupported extended candidate snapshot")
        _digest(document["normalization_sha256"])
        self.reference(path.parent, document.get("base_snapshot"), "snapshot")
        self.reference(path.parent, document.get("reviewed_inputs"))
        self.reference(path.parent, document.get("admission_policy"))
        sources = _mapping(document.get("supplemental_csvs"))
        if set(sources) != _IUPHAR_SOURCE_CSVS:
            raise ValueError("unsupported extended candidate sources")
        for reference in sources.values():
            self.reference(path.parent, reference)
