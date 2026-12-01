"""Construct an isolated qualification index from candidate facts."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.reference_annotations import (
    AcceptedReference,
    FamilyDefinition,
)
from iuphar_target_class.reference_catalog import (
    FamilyEdge,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
)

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
    candidate = load_isolated_extended_candidate(path, expected_sha256, usage=usage)
    document = json.loads(candidate.snapshot_bytes)
    families = []
    edges = []
    memberships = []
    for relation in document["relations"]:
        provenance = relation["provenance"]
        for row in provenance["source_records"]:
            origin = Provenance(
                origin_group=provenance["source"],
                source_row=str(row),
                source_hash=provenance["source_sha256"],
                decision_ref="unreviewed:" + provenance["rule_version"],
            )
            if relation["kind"] == "family":
                families.append(
                    FamilyDefinition(relation["family_id"], relation["name"], origin)
                )
            elif relation["kind"] == "family_edge":
                edges.append(
                    FamilyEdge(
                        relation["child_family_id"],
                        relation["parent_family_id"],
                        origin,
                    )
                )
            elif relation["kind"] == "membership":
                memberships.append(
                    Membership(
                        relation["target_id"],
                        relation["family_id"],
                        None,
                        "target",
                        None,
                        origin,
                    )
                )
            else:
                raise ValueError("unsupported extended candidate relation")
    catalog = ReferenceCatalog((), tuple(memberships), tuple(edges), (), (), (), limits)
    reference = AcceptedReference("extended-v1", catalog, tuple(families))
    snapshot = IndexedSnapshot.build(
        snapshot_id="isolated-candidate:" + candidate.snapshot_sha256,
        mapping_version="extended-v1",
        complete=False,
        admission_complete=False,
        catalog=(),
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
