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
        """Project reviewed schema-3 facts for offline qualification, not admission."""
        catalog = self.reference_catalog
        if self.admission_policy.status == "DRAFT" or not isinstance(
            catalog, ReviewedReferenceCatalog
        ):
            raise ValueError("exact-scope qualification requires reviewed schema 3")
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
        base = self.base.snapshot
        return IndexedSnapshot(
            snapshot_id=base.snapshot_id,
            mapping_version=base.mapping_version,
            complete=base.complete,
            catalog=base.catalog,
            lookup=base.lookup,
            annotations=base.annotations,
            families=base.families,
            type_to_class=base.type_to_class,
            family_to_class=base.family_to_class,
            identifier_catalog=base.identifier_catalog,
            complex_ids=base.complex_ids,
            species_annotations=base.species_annotations,
            admission_complete=base.admission_complete,
            type_to_subclass=base.type_to_subclass,
            family_to_subclass=base.family_to_subclass,
            graph_defect=base.graph_defect,
            reviewed_classes=base.reviewed_classes,
            reviewed_anchors=base.reviewed_anchors,
            official_species=base.official_species,
            accepted_reference=base.accepted_reference,
            reference_catalog=self.reference_catalog,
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
