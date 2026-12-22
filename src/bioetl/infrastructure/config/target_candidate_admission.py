"""Load the qualification-only Target 4.0 policy and bind its source pins."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.domain.normalization.target_candidate_policy import CandidatePolicy

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar import LoadedIupharProfile


def load_candidate_policy(root: Path, profile: LoadedIupharProfile) -> CandidatePolicy:
    """Bind the isolated V40 qualification to its exact source receipt."""
    path = root / "candidate-v4" / "admission-v1.json"
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError("Missing target candidate admission") from exc
    policy = CandidatePolicy(data)
    if (
        policy.profile_sha256 != profile.profile_sha256
        or policy.acceptance_sha256 != profile.acceptance_sha256
        or policy.snapshot_sha256 != profile.snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("Target candidate admission differs from the source receipt")
    return policy
