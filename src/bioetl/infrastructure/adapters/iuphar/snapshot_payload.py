"""Deterministic offline publication of a source-verified species snapshot."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.identifier_roles import MATCHING_POLICY_VERSION

from ._manifest import checked_bytes, referenced_path
from .gold_family_approvals import read_gold_family_registry
from .snapshot_candidate import (
    EXTENDED_SNAPSHOT_FORMAT as EXTENDED_SNAPSHOT_FORMAT,
)
from .snapshot_candidate import (
    compile_extended_snapshot_bundle as compile_extended_snapshot_bundle,
)
from .snapshot_candidate import (
    publish_extended_snapshot_bundle as publish_extended_snapshot_bundle,
)
from .snapshot_candidate import (
    verify_extended_snapshot_bundle as verify_extended_snapshot_bundle,
)
from .snapshot_candidate_base import (
    SNAPSHOT_FORMAT as SNAPSHOT_FORMAT,
)
from .snapshot_candidate_base import (
    SnapshotBundle as SnapshotBundle,
)
from .snapshot_candidate_base import (
    compile_snapshot_bundle as compile_snapshot_bundle,
)
from .snapshot_candidate_source_verification import (
    verify_snapshot_sources as verify_snapshot_sources,
)
from .snapshot_evidence import load_source_evidence
from .snapshot_reviewed_inputs import parse_reviewed_inputs


def _optional_bytes(path: Path | None, digest: str | None, role: str) -> bytes | None:
    if (path is None) != (digest is None):
        raise ValueError(f"{role} require a path and SHA-256")
    return (
        checked_bytes(path, digest) if path is not None and digest is not None else None
    )


def build_snapshot_bundle(
    *,
    acquisition: Path,
    acquisition_sha256: str,
    coverage: Path,
    coverage_sha256: str,
    output_dir: Path,
    matching_policy_version: str = MATCHING_POLICY_VERSION,
    reviewed_inputs: Path | None = None,
    reviewed_inputs_sha256: str | None = None,
    supplemental_csv_dir: Path | None = None,
    gold_family_approvals: Path | None = None,
    gold_family_approvals_sha256: str | None = None,
    species_review: Path | None = None,
    species_review_sha256: str | None = None,
) -> SnapshotBundle:
    """Write a new immutable bundle only after all input/source checks succeed."""
    evidence = load_source_evidence(
        acquisition, acquisition_sha256, coverage, coverage_sha256
    )
    review = _optional_bytes(reviewed_inputs, reviewed_inputs_sha256, "reviewed inputs")
    if review is None and supplemental_csv_dir is not None:
        raise ValueError("supplemental CSV directory requires reviewed inputs")
    sources = (
        {
            name: checked_bytes(
                *referenced_path(supplemental_csv_dir, {"path": name, "sha256": digest})
            )
            for name, digest in parse_reviewed_inputs(review).source_hashes.items()
        }
        if review is not None and supplemental_csv_dir is not None
        else None
    )
    bundle = compile_snapshot_bundle(
        evidence,
        matching_policy_version=matching_policy_version,
        reviewed_inputs=review,
        supplemental_csvs=sources,
        gold_family_approvals=read_gold_family_registry(
            gold_family_approvals, gold_family_approvals_sha256
        ),
        species_review=_optional_bytes(
            species_review, species_review_sha256, "species review"
        ),
    )
    if output_dir.is_symlink():
        raise ValueError("snapshot output directory cannot be redirected")
    output = output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for relative, content in sorted(bundle.files.items()):
        destination = output / relative
        if not destination.resolve().is_relative_to(output):
            raise ValueError("snapshot output escapes the bundle directory")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(content)
    return bundle
