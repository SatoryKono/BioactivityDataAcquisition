"""Load verified offline IUPHAR extended candidates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_catalog import ReferenceCatalog

from ._manifest import object_document, sha256
from .admission_policy import AdmissionPolicy, validate_admission_policy
from .snapshot_candidate import verify_extended_snapshot_bundle
from .snapshot_candidate_base_loader import load_snapshot_manifest
from .snapshot_models import LoadedIupharSnapshot
from .snapshot_reviewed_inputs import (
    parse_draft_observations,
    parse_extended_reviewed_inputs,
)


@dataclass(frozen=True, slots=True)
class LoadedIupharCandidate:
    """Verified offline candidate; it is not an admitted live profile."""

    base: LoadedIupharSnapshot
    reference_catalog: ReferenceCatalog
    admission_policy: AdmissionPolicy
    profile_sha256: str
    snapshot_sha256: str

    @property
    def snapshot(self) -> IndexedSnapshot:
        """Return the indexed base with the verified reference for offline qualification.

        This projection is not an admitted profile and does not confer acceptance.
        The base snapshot and its legacy indexes remain unchanged.
        """
        snapshot = replace(self.base.snapshot, reference_catalog=self.reference_catalog)
        if not isinstance(snapshot, IndexedSnapshot):
            raise TypeError("candidate snapshot has an unsupported type")
        return snapshot


def load_extended_candidate(path: Path, expected_sha256: str) -> LoadedIupharCandidate:
    """Load a candidate for qualification only, after rebuilding its entire closure."""
    path = path.resolve()
    if path.name != "profile.json":
        raise ValueError("extended candidate profile must be named profile.json")
    bundle = verify_extended_snapshot_bundle(path.parent, expected_sha256)
    sources = {
        name: bundle.files[f"sources/reviewed/{name}"]
        for name in ("_IUPHAR_target.csv", "_IUPHAR_family.csv")
    }
    review = bundle.files["reviewed-inputs.json"]
    policy = validate_admission_policy(
        object_document(bundle.files["admission-policy.json"])
    )
    if object_document(review).get("artifact") == "bioetl_iuphar_draft_observations":
        catalog = parse_draft_observations(
            review, sources=sources, limits=policy.limits
        )
    else:
        catalog = parse_extended_reviewed_inputs(review, sources=sources)
    return LoadedIupharCandidate(
        base=load_snapshot_manifest(
            path.parent / "base-snapshot.json",
            sha256(bundle.files["base-snapshot.json"]),
        ),
        reference_catalog=catalog,
        admission_policy=policy,
        profile_sha256=bundle.profile_sha256,
        snapshot_sha256=bundle.snapshot_sha256,
    )
