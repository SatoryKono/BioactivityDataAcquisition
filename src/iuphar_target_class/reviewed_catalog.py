"""Combine reviewed exact anchors with the official target catalog."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace

from .matching import HGNC, UNIPROT, CatalogTarget
from .models import ProviderAnnotation
from .reference_catalog import ReferenceCatalog


@dataclass(frozen=True, slots=True)
class CatalogProjection:
    catalog: tuple[CatalogTarget, ...]
    annotations: dict[tuple[str, str], ProviderAnnotation]
    anchor_refs: dict[tuple[str, str, str, str], str]
    reference_catalog: ReferenceCatalog | None = None
    reviewed_annotations: tuple[tuple[tuple[str, str], ProviderAnnotation], ...] = ()


def merge_reviewed_catalog(
    official: tuple[CatalogTarget, ...],
    official_annotations: Mapping[tuple[str, str], ProviderAnnotation],
    reviewed_catalog: tuple[CatalogTarget, ...],
    reviewed_annotations: Mapping[tuple[str, str], ProviderAnnotation],
    *,
    reference_catalog: ReferenceCatalog | None = None,
    official_reference_catalog: ReferenceCatalog | None = None,
) -> CatalogProjection:
    """Project legacy anchors and retain extended reviewed facts separately.

    The reference model carries provenance and annotation facts without coercing
    them into the legacy single-valued provider payload or changing its policy.
    """
    if official_reference_catalog is not None:
        if reference_catalog is None:
            reference_catalog = official_reference_catalog
        else:
            if official_reference_catalog.limits != reference_catalog.limits:
                raise ValueError("reference catalog limits must agree")
            reference_catalog = ReferenceCatalog(
                identity_edges=(
                    *official_reference_catalog.identity_edges,
                    *reference_catalog.identity_edges,
                ),
                memberships=(
                    *official_reference_catalog.memberships,
                    *reference_catalog.memberships,
                ),
                family_graph=(
                    *official_reference_catalog.family_graph,
                    *reference_catalog.family_graph,
                ),
                type_assertions=(
                    *official_reference_catalog.type_assertions,
                    *reference_catalog.type_assertions,
                ),
                coverage=(
                    *official_reference_catalog.coverage,
                    *reference_catalog.coverage,
                ),
                ledger=(*official_reference_catalog.ledger, *reference_catalog.ledger),
                limits=reference_catalog.limits,
            )
    if reference_catalog is not None:
        # Keep the legacy anchor projection while retaining all extended
        # conflicts separately, including annotation-only records.
        legacy = _merge_legacy(
            official,
            official_annotations,
            tuple(target for target in reviewed_catalog if _anchor_pairs(target)),
            reviewed_annotations,
        )
        return CatalogProjection(
            legacy.catalog,
            legacy.annotations,
            legacy.anchor_refs,
            reference_catalog,
            tuple(sorted(reviewed_annotations.items())),
        )
    return _merge_legacy(
        official, official_annotations, reviewed_catalog, reviewed_annotations
    )


def _merge_legacy(
    official: tuple[CatalogTarget, ...],
    official_annotations: Mapping[tuple[str, str], ProviderAnnotation],
    reviewed_catalog: tuple[CatalogTarget, ...],
    reviewed_annotations: Mapping[tuple[str, str], ProviderAnnotation],
) -> CatalogProjection:
    catalog = {(row.target_id, row.species or ""): row for row in official}
    owners: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for row in official:
        for method, value in _anchor_pairs(row):
            owners[(row.species or "", method, value)].add(row.target_id)
    annotations = dict(official_annotations)
    anchor_refs = {}
    for target in reviewed_catalog:
        key = target.target_id, target.species or ""
        extra = _new_anchors(target, owners)
        if not extra:
            continue
        base = catalog.get(key)
        if base is None:
            # New variants supply exact anchors. Text uses official names.
            base = CatalogTarget(
                target.target_id, (), None, None, target.species, (), ()
            )
            annotations[key] = reviewed_annotations[key]
        catalog[key] = replace(
            base,
            uniprot_ids=(
                *base.uniprot_ids,
                *(token for method, token in extra if method == UNIPROT),
            ),
            hgnc_ids=(
                *base.hgnc_ids,
                *(token for method, token in extra if method == HGNC),
            ),
        )
        raw_payload = reviewed_annotations[key].raw_payload
        if raw_payload is None:
            raise ValueError("reviewed supplemental target has no source payload")
        anchor_refs.update(
            {(*key, method, token): raw_payload for method, token in extra}
        )
    return CatalogProjection(tuple(catalog.values()), annotations, anchor_refs)


def _new_anchors(
    target: CatalogTarget, owners: Mapping[tuple[str, str, str], set[str]]
) -> tuple[tuple[str, str], ...]:
    pairs = _anchor_pairs(target)
    if not pairs:
        raise ValueError("reviewed supplemental target has no exact identity anchor")
    species = target.species or ""
    official_owners = {
        (method, token): owners.get((species, method, token), set())
        for method, token in pairs
    }
    if any(ids - {target.target_id} for ids in official_owners.values()):
        return ()
    return tuple(pair for pair, ids in official_owners.items() if not ids)


def _anchor_pairs(target: CatalogTarget) -> tuple[tuple[str, str], ...]:
    return (
        *((UNIPROT, accession.upper()) for accession in target.uniprot_ids),
        *((HGNC, value) for value in target.hgnc_ids),
    )
