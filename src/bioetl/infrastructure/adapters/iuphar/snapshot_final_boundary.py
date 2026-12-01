"""Offline structural boundary for proposed extended qualification artifacts.

This schema is not an admission contract: validating its references does not
validate scientific evidence, approve a computational tuple, or enable enrich.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ._manifest import checked_document, header, referenced_path, require_sha256, sha256
from .snapshot_candidate import verify_extended_snapshot_bundle


@dataclass(frozen=True, slots=True)
class ExtendedFinalBoundary:
    """Verified artifact identities, without any admission decision."""

    final_sha256: str
    candidate_sha256: str
    snapshot_sha256: str
    policy_sha256: str
    receipt_sha256: str


def inspect_extended_final(path: Path, expected_sha256: str) -> ExtendedFinalBoundary:
    """Check the versioned offline graph; never grant production admission.

    The receipt is an opaque, pinned qualification artifact here. Its scientific
    semantics and the allowed computational tuples belong to EX-013 and are not
    inferred from hashes or from this structural check.
    """
    path = path.resolve()
    final = checked_document(path, expected_sha256)
    header(final, "bioetl_iuphar_extended_final_boundary", versions=(1,))
    if set(final) != {"artifact", "schema_version", "candidate", "receipt"}:
        raise ValueError("unsupported extended final boundary fields")
    candidate_path, candidate_hash = referenced_path(path.parent, final["candidate"])
    if candidate_path.name != "profile.json":
        raise ValueError("extended candidate profile must be named profile.json")
    receipt_path, receipt_hash = referenced_path(path.parent, final["receipt"])
    if receipt_path in (candidate_path, path) or candidate_path == path:
        raise ValueError("extended qualification references must be distinct")
    receipt = checked_document(receipt_path, receipt_hash)
    header(receipt, "bioetl_iuphar_extended_qualification_boundary", versions=(1,))
    if set(receipt) != {
        "artifact",
        "schema_version",
        "candidate_sha256",
        "snapshot_sha256",
        "policy_sha256",
    }:
        raise ValueError("unsupported extended qualification boundary fields")
    bundle = verify_extended_snapshot_bundle(candidate_path.parent, candidate_hash)
    policy_hash = sha256(bundle.files["admission-policy.json"])
    if (
        require_sha256(receipt["candidate_sha256"]) != candidate_hash
        or require_sha256(receipt["snapshot_sha256"]) != bundle.snapshot_sha256
        or require_sha256(receipt["policy_sha256"]) != policy_hash
    ):
        raise ValueError("extended qualification boundary identity mismatch")
    return ExtendedFinalBoundary(
        require_sha256(expected_sha256),
        candidate_hash,
        bundle.snapshot_sha256,
        policy_hash,
        receipt_hash,
    )
