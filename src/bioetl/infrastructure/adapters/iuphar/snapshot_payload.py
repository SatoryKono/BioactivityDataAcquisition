"""Deterministic offline publication of a source-verified species snapshot."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.identifier_roles import MATCHING_POLICY_VERSION

from ._manifest import checked_bytes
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
) -> SnapshotBundle:
    """Write a new immutable bundle only after all input/source checks succeed."""
    evidence = load_source_evidence(
        acquisition, acquisition_sha256, coverage, coverage_sha256
    )
    if (reviewed_inputs is None) != (reviewed_inputs_sha256 is None):
        raise ValueError("reviewed inputs require a path and SHA-256")
    review = (
        checked_bytes(reviewed_inputs, reviewed_inputs_sha256)
        if reviewed_inputs is not None and reviewed_inputs_sha256 is not None
        else None
    )
    if review is None and supplemental_csv_dir is not None:
        raise ValueError("supplemental CSV directory requires reviewed inputs")
    sources = (
        {
            name: checked_bytes(supplemental_csv_dir / name, digest)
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
    )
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
