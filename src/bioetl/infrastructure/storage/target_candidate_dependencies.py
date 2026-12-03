"""Validate the typed dependency closure of an experimental target candidate."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path


def _digest(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None:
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

    def candidate_reference_bundle(
        self, path: Path, document: Mapping[str, object]
    ) -> None:
        """Follow the exact candidate pinned by a version 2 reference bundle."""
        if set(document) != {
            "artifact",
            "schema_version",
            "snapshot_id",
            "snapshot_manifest_sha256",
            "candidate",
        }:
            raise ValueError("invalid candidate reference bundle fields")
        self.reference(path.parent, document.get("candidate"), "candidate_profile")

    def candidate_profile(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_extended_candidate_profile", (1, 2))
        if document["schema_version"] == 2:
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
        names = {"_IUPHAR_target.csv", "_IUPHAR_family.csv"}
        if set(sources) != names:
            raise ValueError("invalid extended candidate source set")
        for name in sorted(names):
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
        self.reference(path.parent, document["base_snapshot"], "snapshot")
        self.reference(path.parent, document["reviewed_inputs"])
        self.reference(path.parent, document["admission_policy"])
        sources = _mapping(document["supplemental_csvs"])
        if set(sources) != {"_IUPHAR_target.csv", "_IUPHAR_family.csv"}:
            raise ValueError("unsupported extended candidate sources")
        for reference in sources.values():
            self.reference(path.parent, reference)
