"""Source verification for published IUPHAR snapshots."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ._manifest import checked_bytes, referenced_path, sha256
from ._official_targets_csv import OfficialProjection
from .snapshot_evidence import SourceEvidence, load_source_evidence
from .snapshot_reviewed_inputs import parse_reviewed_inputs
from .snapshot_species_review import verify_species_projection


def read_optional_inputs(
    path: Path | None, digest: str | None, role: str
) -> bytes | None:
    """Verify both halves of an optional path and digest pair before use."""
    if (path is None) != (digest is None):
        raise ValueError(f"{role} require a path and SHA-256")
    return (
        checked_bytes(path, digest) if path is not None and digest is not None else None
    )


def read_supplemental_files(
    review: bytes | None, supplemental_csv_dir: Path | None
) -> dict[str, bytes] | None:
    """Read only CSVs pinned by the review and confined to its source directory."""
    if review is None and supplemental_csv_dir is not None:
        raise ValueError("supplemental CSV directory requires reviewed inputs")
    return (
        {
            name: checked_bytes(
                *referenced_path(supplemental_csv_dir, {"path": name, "sha256": digest})
            )
            for name, digest in parse_reviewed_inputs(review).source_hashes.items()
        }
        if review is not None and supplemental_csv_dir is not None
        else None
    )


def verify_snapshot_sources(
    document: Mapping[str, object], root: Path, targets: bytes
) -> tuple[SourceEvidence, OfficialProjection, bytes | None]:
    """Recompute published projections; manifest flags cannot establish admission."""
    acquisition, acquisition_hash = referenced_path(root, document.get("acquisition"))
    coverage, coverage_hash = referenced_path(root, document.get("coverage"))
    evidence = load_source_evidence(
        acquisition, acquisition_hash, coverage, coverage_hash
    )
    if (
        document.get("provider_release") != evidence.provider_release
        or document.get("retrieved_at") != evidence.retrieved_at
    ):
        raise ValueError(
            "snapshot release or timestamp differs from acquisition evidence"
        )
    if document.get("annotation_capability") != "family_only":
        raise ValueError("snapshot claims unsupported direct target-type capability")
    reviewed_inputs = None
    if "reviewed_inputs" in document:
        review, review_hash = referenced_path(root, document["reviewed_inputs"])
        reviewed_inputs = checked_bytes(review, review_hash)
        _verify_supplemental_files(document, root, reviewed_inputs)
    projection, species_review = verify_species_projection(
        evidence, document, root, reviewed_inputs
    )
    if targets != projection.targets:
        raise ValueError(
            "snapshot targets differ from the verified official source projection"
        )
    identity = _snapshot_identity(
        evidence, projection.targets, reviewed_inputs, species_review
    )
    if (
        document.get("snapshot_id")
        != "gtopdb:" + evidence.provider_release + ":" + identity
    ):
        raise ValueError("snapshot identity differs from source-derived bytes")
    return evidence, projection, reviewed_inputs


def _verify_supplemental_files(
    document: Mapping[str, object], root: Path, reviewed_inputs: bytes
) -> None:
    references = document.get("supplemental_csvs", {})
    hashes = parse_reviewed_inputs(reviewed_inputs).source_hashes
    if not isinstance(references, Mapping) or references.keys() != hashes.keys():
        raise ValueError("snapshot supplemental CSV manifest differs from review")
    for name, expected_hash in hashes.items():
        path, digest = referenced_path(root, references[name])
        if digest != expected_hash:
            raise ValueError("snapshot supplemental CSV digest differs from review")
        checked_bytes(path, digest)


def _snapshot_identity(
    evidence: SourceEvidence,
    targets: bytes,
    reviewed_inputs: bytes | None,
    species_review: bytes | None = None,
) -> str:
    source_bytes = evidence.acquisition_bytes + evidence.coverage_bytes + targets
    if reviewed_inputs is not None:
        source_bytes += b"\x00reviewed-inputs\x00" + bytes.fromhex(
            sha256(reviewed_inputs)
        )
    if species_review is not None:
        source_bytes += b"\x00species-review\x00" + bytes.fromhex(
            sha256(species_review)
        )
    return sha256(source_bytes)
