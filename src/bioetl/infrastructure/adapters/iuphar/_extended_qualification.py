"""Construct an isolated qualification index from candidate facts."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.pipeline import IndexedSnapshot
from iuphar_target_class.pipeline_io import isolated_candidate_snapshot_id
from iuphar_target_class.reference_annotations import AcceptedReference
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)

from ._extended_candidate import (
    IsolatedExtendedCandidate,
    load_isolated_extended_candidate,
)
from ._manifest import checked_bytes
from ._raw_candidate_qualification import (
    _SOURCE,
    _source_rows,
    load_raw_candidate_companion,
)


@dataclass(frozen=True, slots=True)
class IsolatedExtendedQualification:
    """Candidate facts for isolated experiments, not a curation decision."""

    candidate: IsolatedExtendedCandidate
    reference: AcceptedReference
    snapshot: IndexedSnapshot
    raw_snapshot_bytes: bytes | None = None


def _target_source_facts(
    candidate: IsolatedExtendedCandidate,
) -> tuple[dict[str, list[Membership]], dict[str, list[dict]]]:
    """Index only facts attributed to the target CSV, retaining their origins."""
    memberships_by_target: dict[str, list[Membership]] = defaultdict(list)
    for item in candidate.reference.catalog.memberships:
        if item.provenance.origin_group.endswith("/_IUPHAR_target.csv"):
            memberships_by_target[item.target_id].append(item)
    ledger_by_target: dict[str, list[dict]] = defaultdict(list)
    for item in json.loads(candidate.snapshot_bytes)["type_ledger"]:
        if item["provenance"]["source"].endswith("/_IUPHAR_target.csv"):
            ledger_by_target[item["target_id"].strip()].append(item)
    return memberships_by_target, ledger_by_target


def _species_evidence(
    raw_catalog: ReferenceCatalog,
) -> dict[tuple[str, str], dict[str, set[Provenance]]]:
    """Index species identifiers, excluding text derived from those identifiers."""
    taxa_by_record: dict[tuple[str, str], dict[str, set[Provenance]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for edge in raw_catalog.identity_edges:
        if (
            edge.scope.taxon is not None
            and edge.provenance.decision_ref == "unreviewed:raw-species-v1"
        ):
            taxa_by_record[edge.provenance.source_row, edge.target_id][
                edge.scope.taxon
            ].add(edge.provenance)
    return taxa_by_record


def _matching_family(
    family: str, memberships: list[Membership]
) -> tuple[str, list[Membership]] | None:
    if not family.isascii() or not family.isdecimal():
        return None
    candidates = [
        item
        for item in memberships
        if item.family_id.isascii()
        and item.family_id.isdecimal()
        and int(item.family_id) == int(family)
    ]
    ids = {item.family_id for item in candidates}
    return (next(iter(ids)), candidates) if len(ids) == 1 else None


def _scoped_type_assertions(
    target: str,
    taxon: str,
    ledger: list[dict],
    species_origins: set[Provenance],
) -> list[TypeAssertion]:
    pairs = {
        (item["type"].strip(), item["Type_name"].strip(), item["type_index"].strip())
        for item in ledger
    }
    if len(pairs) != 1 or not all(next(iter(pairs))):
        return []
    _, type_name, type_index = next(iter(pairs))
    assertions = [
        TypeAssertion(target, type_name, type_index, taxon, "target", None, origin)
        for origin in species_origins
    ]
    for item in ledger:
        provenance = item["provenance"]
        for source_row in provenance["source_records"]:
            origin = Provenance(
                provenance["source"],
                str(source_row),
                provenance["source_sha256"],
                "self-qualification:target-type-consensus-v1",
            )
            assertions.append(
                TypeAssertion(
                    target, type_name, type_index, taxon, "target", None, origin
                )
            )
    return assertions


def _scoped_reference(
    candidate: IsolatedExtendedCandidate,
    raw_catalog: ReferenceCatalog,
    raw_source: Path,
    source_sha256: str,
) -> ReferenceCatalog:
    """Self-qualify source-agreeing records without granting production admission.

    Numeric family IDs must map to one target CSV literal; type triples must
    agree across that target's CSV rows. Species needs a same-row identifier.
    """
    base = candidate.reference.catalog
    memberships_by_target, ledger_by_target = _target_source_facts(candidate)
    taxa_by_record = _species_evidence(raw_catalog)
    scoped_memberships = set(base.memberships)
    scoped_types = set(base.type_assertions)
    fixed_records = (
        len(base.family_graph)
        + len(candidate.reference.families)
        + len(candidate.reference.family_aliases)
    )
    for number, row in _source_rows(checked_bytes(raw_source, source_sha256)):
        target, family = row["Target id"].strip(), row["Family id"].strip()
        matched = _matching_family(family, memberships_by_target[target])
        if matched is None:
            continue
        family_id, candidates = matched
        species_evidence = taxa_by_record[str(number), target]
        for taxon in sorted(species_evidence):
            raw_origin = Provenance(
                _SOURCE + "#Family id",
                str(number),
                source_sha256,
                "self-qualification:family-id-roundtrip-v1",
            )
            scoped_memberships.add(
                Membership(target, family_id, taxon, "target", None, raw_origin)
            )
            scoped_memberships.update(
                Membership(target, family_id, taxon, "target", None, origin)
                for origin in species_evidence[taxon]
            )
            scoped_memberships.update(replace(item, taxon=taxon) for item in candidates)
            scoped_types.update(
                _scoped_type_assertions(
                    target, taxon, ledger_by_target[target], species_evidence[taxon]
                )
            )
            # Match resolve_reference_annotations' global fact budget, after
            # the same deduplication ReferenceCatalog applies. Identity edges
            # are independently bounded per search and are not counted here.
            if (
                fixed_records + len(scoped_memberships) + len(scoped_types)
                > base.limits.max_records
            ):
                raise ValueError("extended qualification reference resource_limit")
    return replace(
        base,
        identity_edges=raw_catalog.identity_edges,
        memberships=tuple(scoped_memberships),
        type_assertions=tuple(scoped_types),
    )


def load_isolated_extended_qualification(
    path: Path,
    expected_sha256: str,
    *,
    usage: str,
    limits: Limits,
    raw_profile: Path | None = None,
    raw_profile_sha256: str | None = None,
) -> IsolatedExtendedQualification:
    """Build an incomplete qualification-only index from verified literal facts.

    The kernel's AcceptedReference is a computational container here, not a
    claim of curator acceptance. Source-agreeing raw species facts can be
    self-qualified for isolated matching; unresolved ledger entries remain visible.
    Limits are supplied by the qualification caller, not inferred from the CSV.
    """
    candidate = load_isolated_extended_candidate(
        path, expected_sha256, usage=usage, limits=limits
    )
    reference = candidate.reference
    catalog = reference.catalog
    if (raw_profile is None) != (raw_profile_sha256 is None):
        raise ValueError("raw candidate profile and digest must be supplied together")
    raw_snapshot_bytes = None
    targets: tuple[CatalogTarget, ...] = ()
    if raw_profile is not None and raw_profile_sha256 is not None:
        raw = load_raw_candidate_companion(
            raw_profile, raw_profile_sha256, usage=usage, limits=limits
        )
        raw_catalog = raw.candidate.snapshot.reference_catalog
        if raw_catalog is None:
            raise ValueError("raw candidate reference is missing")
        catalog = _scoped_reference(
            candidate,
            raw_catalog,
            raw_profile.resolve().parent.parent / _SOURCE,
            raw.candidate.source_sha256,
        )
        reference = replace(reference, catalog=catalog)
        raw_snapshot_bytes = raw.snapshot_bytes
        targets = raw.candidate.snapshot.catalog
    # Membership-only targets still need their literal provider-ID lookup.
    target_ids = sorted(
        {item.target_id for item in catalog.memberships}
        - {target.target_id for target in targets}
    )
    snapshot = IndexedSnapshot.build(
        snapshot_id=isolated_candidate_snapshot_id(
            candidate.snapshot_bytes, raw_snapshot_bytes
        ),
        mapping_version="extended-v1",
        complete=False,
        admission_complete=False,
        catalog=targets
        + tuple(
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
    return IsolatedExtendedQualification(
        candidate, reference, snapshot, raw_snapshot_bytes
    )
