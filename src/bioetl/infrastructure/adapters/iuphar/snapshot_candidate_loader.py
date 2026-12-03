"""Load verified offline IUPHAR extended candidates."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_annotations import ExactScopeReference, FamilyName
from iuphar_target_class.reference_catalog import ReferenceCatalog

from ._manifest import (
    checked_document,
    header,
    object_document,
    referenced_path,
    require_sha256,
    sha256,
)
from ._snapshot_extended_review import ReviewedReferenceCatalog
from .admission_policy import AdmissionPolicy, validate_admission_policy
from .snapshot_candidate import verify_extended_snapshot_bundle
from .snapshot_candidate_base_loader import load_snapshot_manifest
from .snapshot_candidate_review import (
    ACQUISITION_TARGETS_SOURCE,
    candidate_review_sources,
)
from .snapshot_candidate_source_verification import _validate_candidate_reference_rows
from .snapshot_evidence import load_source_evidence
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

    def to_exact_scope_reference(self) -> ExactScopeReference:
        """Project reviewed schema-3/4 facts for offline qualification, not admission."""
        catalog = self.reference_catalog
        if self.admission_policy.status == "DRAFT" or not isinstance(
            catalog, ReviewedReferenceCatalog
        ):
            raise ValueError("exact-scope qualification requires reviewed schema 3")
        if {item.family_id for item in catalog.memberships} - {
            item.family_id for item in catalog.family_definitions
        }:
            raise ValueError("accepted family name dictionary is incomplete")
        return ExactScopeReference(
            snapshot_id=self.base.snapshot.snapshot_id,
            dictionary_version=self.snapshot_sha256,
            catalog=catalog,
            family_names=tuple(
                FamilyName(item.family_id, item.name, item.provenance)
                for item in catalog.family_definitions
            ),
        )

    @property
    def snapshot(self) -> IndexedSnapshot:
        """Return the indexed base with the verified reference for offline qualification.

        This projection is not an admitted profile and does not confer acceptance.
        The base snapshot and its legacy indexes remain unchanged.
        """
        return self.base.snapshot.with_reviewed_stable_identifiers(
            self.reference_catalog,
            include_value_coverage=any(
                claim.covered_values is not None
                for claim in self.reference_catalog.coverage
            ),
        )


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
    pins = object_document(review).get("source_sha256")
    raw_artifacts = {}
    source_evidence = None
    if isinstance(pins, dict) and ACQUISITION_TARGETS_SOURCE in pins:
        base_document = object_document(bundle.files["base-snapshot.json"])
        acquisition, acquisition_hash = referenced_path(
            path.parent, base_document.get("acquisition")
        )
        coverage, coverage_hash = referenced_path(
            path.parent, base_document.get("coverage")
        )
        source_evidence = load_source_evidence(
            acquisition, acquisition_hash, coverage, coverage_hash
        )
        raw_artifacts = dict(source_evidence.raw_artifacts)
    sources = candidate_review_sources(review, sources, raw_artifacts)
    policy = validate_admission_policy(
        object_document(bundle.files["admission-policy.json"])
    )
    if object_document(review).get("artifact") == "bioetl_iuphar_draft_observations":
        catalog = parse_draft_observations(
            review, sources=sources, limits=policy.limits
        )
    else:
        catalog = parse_extended_reviewed_inputs(
            review, sources=sources, source_evidence=source_evidence
        )
    base = load_snapshot_manifest(
        path.parent / "base-snapshot.json",
        sha256(bundle.files["base-snapshot.json"]),
    )
    # Schema 4 is already source-verified by its parser, including on recompile.
    if (
        policy.status == "APPROVED"
        and isinstance(catalog, ReviewedReferenceCatalog)
        and object_document(review).get("schema_version") != 4
    ):
        _validate_candidate_reference_rows(bundle, path.parent, base)
    return LoadedIupharCandidate(
        base=base,
        reference_catalog=catalog,
        admission_policy=policy,
        profile_sha256=bundle.profile_sha256,
        snapshot_sha256=bundle.snapshot_sha256,
    )
