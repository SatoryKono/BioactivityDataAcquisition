"""Pure resolution of explicitly admitted family and target-type facts.

No names, identifier normalization, compatibility rules or coverage are inferred.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from .hierarchy import is_synthetic_local_family_id
from .reference_catalog import Provenance, ReferenceCatalog


@dataclass(frozen=True, slots=True)
class FamilyDefinition:
    family_id: str
    name: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class FamilyIdentifierAlias:
    """One explicitly approved spelling of an official family identifier."""

    alias: str
    family_id: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class AcceptedReference:
    version: str
    catalog: ReferenceCatalog
    families: tuple[FamilyDefinition, ...]
    family_aliases: tuple[FamilyIdentifierAlias, ...] = ()

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("accepted dictionary version is required")
        object.__setattr__(self, "families", tuple(self.families))
        object.__setattr__(self, "family_aliases", tuple(self.family_aliases))


@dataclass(frozen=True, slots=True)
class ReferenceProjection:
    candidate_ids: tuple[str, ...]
    taxon: str | None
    entity: str
    component: str | None
    dictionary_version: str
    iuphar_family_name: str | None = None
    iuphar_family_id: str | None = None
    iuphar_type_name: str | None = None
    iuphar_type_index: str | None = None
    family_scope: str | None = None
    type_scope: str | None = None
    provenance: tuple[Provenance, ...] = ()
    status: str = "unknown"


class _ProjectionScope(TypedDict):
    candidate_ids: tuple[str, ...]
    taxon: str | None
    entity: str
    component: str | None
    dictionary_version: str


def _dictionary(
    accepted_reference: AcceptedReference,
) -> tuple[dict[str, set[str]], dict[str, str]]:
    definitions: dict[str, set[str]] = {}
    for family in accepted_reference.families:
        definitions.setdefault(family.family_id, set()).add(family.name)
    aliases: dict[str, str] = {}
    for alias in accepted_reference.family_aliases:
        if (
            not alias.alias
            or alias.family_id not in definitions
            or is_synthetic_local_family_id(alias.alias)
            or is_synthetic_local_family_id(alias.family_id)
            or (alias.alias in definitions and alias.alias != alias.family_id)
            or (alias.alias in aliases and aliases[alias.alias] != alias.family_id)
        ):
            raise ValueError("invalid family alias")
        aliases[alias.alias] = alias.family_id
    return definitions, aliases


def _family_ancestors(
    node: str,
    path: frozenset[str],
    parents: dict[str, set[str]],
    definitions: dict[str, set[str]],
) -> set[str]:
    # Reject cycles, dangling endpoints, and synthetic-to-official graph edges.
    if node in path or node not in definitions or len(definitions[node]) != 1:
        raise ValueError("invalid family graph")
    result = {node}
    for parent in parents.get(node, ()):
        if not is_synthetic_local_family_id(node) and is_synthetic_local_family_id(
            parent
        ):
            raise ValueError("synthetic parent of official family")
        result.update(_family_ancestors(parent, path | {node}, parents, definitions))
    return result


def _candidate_family(
    candidate: str,
    base: _ProjectionScope,
    catalog: ReferenceCatalog,
    definitions: dict[str, set[str]],
    aliases: dict[str, str],
    parents: dict[str, set[str]],
) -> str | None:
    ids = {
        aliases.get(m.family_id, m.family_id)
        for m in catalog.memberships
        if (m.target_id, m.taxon, m.entity, m.component)
        == (candidate, base["taxon"], base["entity"], base["component"])
    }
    chains = {i: _family_ancestors(i, frozenset(), parents, definitions) for i in ids}
    specific = [i for i in ids if all(other in chains[i] for other in ids)]
    return specific[0] if len(specific) == 1 else None


def _family_consensus(
    base: _ProjectionScope,
    catalog: ReferenceCatalog,
    definitions: dict[str, set[str]],
    aliases: dict[str, str],
) -> tuple[str | None, bool]:
    parents: dict[str, set[str]] = {}
    for edge in catalog.family_graph:
        parents.setdefault(edge.child_family_id, set()).add(edge.parent_family_id)

    graph_invalid = False
    try:
        for node in parents:
            _family_ancestors(node, frozenset(), parents, definitions)
        per_candidate = [
            _candidate_family(candidate, base, catalog, definitions, aliases, parents)
            for candidate in base["candidate_ids"]
        ]
    except (ValueError, RecursionError):
        graph_invalid = True
        per_candidate = []
    family_id = (
        per_candidate[0]
        if per_candidate
        and all(x == per_candidate[0] and x is not None for x in per_candidate)
        else None
    )
    # A local key is not an official IUPHAR family identifier.
    if family_id is not None and is_synthetic_local_family_id(family_id):
        family_id = None
    return family_id, graph_invalid


def _type_consensus(
    base: _ProjectionScope, catalog: ReferenceCatalog
) -> tuple[str, str] | None:
    type_pairs = []
    for candidate in base["candidate_ids"]:
        pairs = {
            (t.type_name, t.type_index)
            for t in catalog.type_assertions
            if (t.target_id, t.taxon, t.entity, t.component)
            == (candidate, base["taxon"], base["entity"], base["component"])
            and t.type_name
            and t.type_index
        }
        # Incomplete assertions must not hide contradictory or missing evidence.
        relevant = [
            t
            for t in catalog.type_assertions
            if (t.target_id, t.taxon, t.entity, t.component)
            == (candidate, base["taxon"], base["entity"], base["component"])
        ]
        type_pairs.append(
            next(iter(pairs))
            if len(pairs) == 1 and all(t.type_name and t.type_index for t in relevant)
            else None
        )
    return (
        type_pairs[0]
        if type_pairs and all(x == type_pairs[0] and x is not None for x in type_pairs)
        else None
    )


def _evidence(
    base: _ProjectionScope,
    accepted_reference: AcceptedReference,
    family_id: str | None,
    pair: tuple[str, str] | None,
) -> tuple[Provenance, ...]:
    catalog = accepted_reference.catalog
    candidates = base["candidate_ids"]
    taxon, entity, component = base["taxon"], base["entity"], base["component"]
    evidence: set[Provenance] = set()
    if family_id:
        evidence.update(
            f.provenance
            for f in accepted_reference.families
            if f.family_id == family_id
        )
        evidence.update(
            m.provenance
            for m in catalog.memberships
            if m.target_id in candidates
            and (m.taxon, m.entity, m.component) == (taxon, entity, component)
        )
        membership_ids = {
            m.family_id
            for m in catalog.memberships
            if m.target_id in candidates
            and (m.taxon, m.entity, m.component) == (taxon, entity, component)
        }
        evidence.update(
            alias.provenance
            for alias in accepted_reference.family_aliases
            if alias.alias in membership_ids
        )
        evidence.update(e.provenance for e in catalog.family_graph)
    if pair:
        evidence.update(
            t.provenance
            for t in catalog.type_assertions
            if t.target_id in candidates
            and (t.taxon, t.entity, t.component) == (taxon, entity, component)
        )
    return tuple(sorted(evidence))


def resolve_reference_annotations(
    candidate_ids: tuple[str, ...],
    accepted_reference: AcceptedReference,
    *,
    taxon: str | None,
    entity: str,
    component: str | None = None,
) -> ReferenceProjection:
    """Resolve consensus across all supplied candidates within one exact scope.

    Candidates must already include every unresolved identity alternative. Family
    graph edges are accepted facts; missing definitions and graph defects fail closed.
    """
    candidates = tuple(sorted(set(candidate_ids)))
    catalog = accepted_reference.catalog
    base: _ProjectionScope = {
        "candidate_ids": candidates,
        "taxon": taxon,
        "entity": entity,
        "component": component,
        "dictionary_version": accepted_reference.version,
    }
    if not candidates or any(not c for c in candidates) or not entity:
        return ReferenceProjection(**base)
    if (
        len(candidates) > catalog.limits.max_candidates
        or len(catalog.memberships)
        + len(catalog.family_graph)
        + len(catalog.type_assertions)
        + len(accepted_reference.families)
        + len(accepted_reference.family_aliases)
        > catalog.limits.max_records
    ):
        return ReferenceProjection(**base, status="resource_limit")
    try:
        definitions, aliases = _dictionary(accepted_reference)
    except ValueError:
        return ReferenceProjection(**base, status="invalid_dictionary")
    family_id, graph_invalid = _family_consensus(base, catalog, definitions, aliases)
    pair = _type_consensus(base, catalog)
    scope = "target" if component is None else "component"
    status = "unknown"
    if graph_invalid:
        status = "invalid_graph"
    elif family_id or pair:
        status = "resolved"
    return ReferenceProjection(
        **base,
        iuphar_family_name=next(iter(definitions[family_id])) if family_id else None,
        iuphar_family_id=family_id,
        iuphar_type_name=pair[0] if pair else None,
        iuphar_type_index=pair[1] if pair else None,
        family_scope=scope if family_id else None,
        type_scope=scope if pair else None,
        provenance=_evidence(base, accepted_reference, family_id, pair),
        status=status,
    )


def validate_reference_projection(
    result: ReferenceProjection, accepted_reference: AcceptedReference
) -> None:
    """Raise ValueError unless the entire projection follows the pinned facts."""
    expected = resolve_reference_annotations(
        result.candidate_ids,
        accepted_reference,
        taxon=result.taxon,
        entity=result.entity,
        component=result.component,
    )
    if result != expected:
        raise ValueError("projection does not match accepted reference")
