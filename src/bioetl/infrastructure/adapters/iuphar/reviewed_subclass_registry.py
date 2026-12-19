"""Versioned loader for 979 owner-approved subclass decisions (RF-101)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .reviewed_subclass_hashes import canonical_sha256, sorted_keys_sha256
from .reviewed_subclass_io import read_input_rows, read_manifest
from .reviewed_subclass_owner import bind_gold, normalize_owner_row
from .reviewed_subclass_types import (
    EXPECTED_L2C_OVERLAP,
    EXPECTED_PACKETS,
    EXPECTED_RAW_SHA,
    EXPECTED_SORTED_KEYS_SHA,
    EXPECTED_TOTAL,
    RegistryManifest,
    ReviewDecision,
    ReviewedSubclassRegistry,
)
from .reviewed_subclass_validation import (
    validate_manifest_packets,
    validate_packet_counts,
    validate_row_count,
    validate_source_fields,
    validate_supersedes,
    validate_unique_ids,
)

__all__ = [
    "EXPECTED_L2C_OVERLAP",
    "EXPECTED_PACKETS",
    "EXPECTED_RAW_SHA",
    "EXPECTED_SORTED_KEYS_SHA",
    "EXPECTED_TOTAL",
    "RegistryManifest",
    "ReviewDecision",
    "ReviewedSubclassRegistry",
    "bind_gold",
    "load_reviewed_subclass_registry",
    "normalize_owner_row",
]


def load_reviewed_subclass_registry(
    directory: Path,
    *,
    expected_manifest_sha256: str | None = None,
    source: Path | None = None,
) -> ReviewedSubclassRegistry:
    manifest = read_manifest(
        directory, expected_manifest_sha256=expected_manifest_sha256
    )
    if (
        manifest.version,
        manifest.input_sha256,
        manifest.sorted_keys_sha256,
        manifest.total,
        manifest.l2c_overlap,
    ) != (
        "1.0.0",
        EXPECTED_RAW_SHA,
        EXPECTED_SORTED_KEYS_SHA,
        EXPECTED_TOTAL,
        EXPECTED_L2C_OVERLAP,
    ):
        raise ValueError("unexpected registry manifest")
    validate_manifest_packets(manifest)
    input_path = source if source is not None else directory / "input.csv"
    if not input_path.exists():
        return ReviewedSubclassRegistry(
            manifest=manifest, decisions=(), status="BLOCKED"
        )
    decisions = _admit_decisions(input_path, manifest)
    return ReviewedSubclassRegistry(
        manifest=manifest,
        decisions=tuple(sorted(decisions, key=lambda item: item.target_id)),
        status="IMPORTED_PENDING_REVIEW",
    )


def _admit_decisions(
    input_path: Path, manifest: RegistryManifest
) -> list[ReviewDecision]:
    rows = read_input_rows(input_path, manifest)
    validate_row_count(rows, manifest.total)
    validate_manifest_packets(manifest)
    ids = [row["target_id"] for row in rows]
    validate_unique_ids(ids)
    _require_sorted_keys(ids, manifest.sorted_keys_sha256)
    decisions = [normalize_owner_row(row) for row in rows]
    if Counter(d.parent for d in decisions) != COMPOSITION:
        raise ValueError("parent composition mismatch")
    if {d.target_id for d in decisions if d.in_l2c} != L2C:
        raise ValueError("L2C membership mismatch")
    validate_packet_counts(decisions, manifest.packets)
    validate_source_fields(decisions)
    validate_supersedes(decisions)
    _require_canonical_sha(decisions, manifest.canonical_sha256)
    return decisions


def _require_sorted_keys(ids: list[str], expected: str) -> None:
    if sorted_keys_sha256(ids) != expected:
        raise ValueError("sorted keys SHA mismatch")


def _require_canonical_sha(decisions: list[ReviewDecision], expected: str) -> None:
    if canonical_sha256(decisions) != expected:
        raise ValueError("canonical registry SHA mismatch")


COMPOSITION = {
    "Other Protein Target": 501,
    "Enzyme": 367,
    "Receptor": 86,
    "Transporter": 21,
    "Ion Channel": 4,
}
L2C = frozenset(
    {
        "CHEMBL1250349",
        "CHEMBL2311237",
        "CHEMBL4105913",
        "CHEMBL4630804",
        "CHEMBL4680035",
        "CHEMBL5045",
    }
)
