"""Construct an isolated qualification index from candidate facts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_annotations import AcceptedReference
from iuphar_target_class.reference_catalog import Limits

from ._extended_candidate import (
    IsolatedExtendedCandidate,
    load_isolated_extended_candidate,
)


@dataclass(frozen=True, slots=True)
class IsolatedExtendedQualification:
    """Candidate facts for isolated experiments, not a curation decision."""

    candidate: IsolatedExtendedCandidate
    reference: AcceptedReference
    snapshot: IndexedSnapshot


def load_isolated_extended_qualification(
    path: Path, expected_sha256: str, *, usage: str, limits: Limits
) -> IsolatedExtendedQualification:
    """Build an incomplete qualification-only index from verified literal facts.

    The kernel's AcceptedReference is a computational container here, not a
    claim of curator acceptance. Its unscoped memberships remain taxon=None;
    unresolved type ledger entries are retained only in candidate bytes.
    Limits are supplied by the qualification caller, not inferred from the CSV.
    """
    candidate = load_isolated_extended_candidate(
        path, expected_sha256, usage=usage, limits=limits
    )
    reference = candidate.reference
    catalog = reference.catalog
    target_ids = sorted({item.target_id for item in catalog.memberships})
    snapshot = IndexedSnapshot.build(
        snapshot_id="isolated-candidate:" + candidate.snapshot_sha256,
        mapping_version="extended-v1",
        complete=False,
        admission_complete=False,
        catalog=tuple(
            CatalogTarget(target_id, (), None, None, None, (), ())
            for target_id in target_ids
        ),
        annotations={},
        family_nodes=(),
        type_to_class={},
        family_to_class={},
    )
    snapshot = replace(
        snapshot,
        reference_catalog=catalog,
        accepted_reference=reference,
        official_species=frozenset(),
    )
    return IsolatedExtendedQualification(candidate, reference, snapshot)
