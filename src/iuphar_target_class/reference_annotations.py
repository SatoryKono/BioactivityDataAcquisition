"""Pure resolution of explicitly admitted family and target-type facts.

No names, identifier normalization, compatibility rules or coverage are inferred.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict

from .hierarchy import is_synthetic_local_family_id
from .reference_catalog import Provenance, ReferenceCatalog

if TYPE_CHECKING:
    from .models import ClassificationResult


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
        if not family.name.strip():
            raise ValueError("invalid family definition")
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
    cache: dict[str, set[str]],
) -> set[str]:
    # Reject cycles, dangling endpoints, and synthetic-to-official graph edges.
    if node in path or node not in definitions or len(definitions[node]) != 1:
        raise ValueError("invalid family graph")
    if node in cache:
        return cache[node]
    result = {node}
    for parent in parents.get(node, ()):
        if not is_synthetic_local_family_id(node) and is_synthetic_local_family_id(
            parent
        ):
            raise ValueError("synthetic parent of official family")
        result.update(
            _family_ancestors(parent, path | {node}, parents, definitions, cache)
        )
    cache[node] = result
    return result


def _candidate_family(
    candidate: str,
    base: _ProjectionScope,
    catalog: ReferenceCatalog,
    definitions: dict[str, set[str]],
    aliases: dict[str, str],
    parents: dict[str, set[str]],
    cache: dict[str, set[str]],
) -> str | None:
    ids = {
        aliases.get(m.family_id, m.family_id)
        for m in catalog.memberships
        if (m.target_id, m.taxon, m.entity, m.component)
        == (candidate, base["taxon"], base["entity"], base["component"])
    }
    chains = {
        i: _family_ancestors(i, frozenset(), parents, definitions, cache) for i in ids
    }
    specific = [i for i in ids if all(other in chains[i] for other in ids)]
    return specific[0] if len(specific) == 1 else None


def _family_consensus(
    base: _ProjectionScope,
    catalog: ReferenceCatalog,
    definitions: dict[str, set[str]],
    aliases: dict[str, str],
) -> tuple[str | None, bool, set[str]]:
    parents: dict[str, set[str]] = {}
    for edge in catalog.family_graph:
        parents.setdefault(edge.child_family_id, set()).add(edge.parent_family_id)

    graph_invalid = False
    cache: dict[str, set[str]] = {}
    try:
        for node in parents:
            _family_ancestors(node, frozenset(), parents, definitions, cache)
        per_candidate = [
            _candidate_family(
                candidate, base, catalog, definitions, aliases, parents, cache
            )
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
    return family_id, graph_invalid, set(cache)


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
            and t.type_name.strip()
            and t.type_index
            and t.type_index.strip()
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
            if len(pairs) == 1
            and all(
                t.type_name.strip() and t.type_index and t.type_index.strip()
                for t in relevant
            )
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
    family_definitions_used: set[str],
) -> tuple[Provenance, ...]:
    catalog = accepted_reference.catalog
    candidates = base["candidate_ids"]
    taxon, entity, component = base["taxon"], base["entity"], base["component"]
    evidence: set[Provenance] = set()
    if family_id:
        evidence.update(
            f.provenance
            for f in accepted_reference.families
            if f.family_id in family_definitions_used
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
    family_id, graph_invalid, family_definitions_used = _family_consensus(
        base, catalog, definitions, aliases
    )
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
        provenance=_evidence(
            base, accepted_reference, family_id, pair, family_definitions_used
        ),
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


def validate_saved_reference_projection(
    result: ReferenceProjection,
    accepted_reference: AcceptedReference,
    *,
    snapshot_id: str,
    expected_snapshot_id: str,
    candidate_ids: tuple[str, ...],
    taxon: str | None,
    entity: str,
    component: str | None,
) -> None:
    """Validate a deserialized projection against independently trusted context.

    The caller must obtain the reference and expected snapshot from verified
    dependencies, and the expected scope from the independently checked row;
    values copied from the projection itself do not establish that binding.
    """
    if (
        not snapshot_id
        or not expected_snapshot_id
        or snapshot_id != expected_snapshot_id
    ):
        raise ValueError("reference projection snapshot mismatch")
    if (result.candidate_ids, result.taxon, result.entity, result.component) != (
        candidate_ids,
        taxon,
        entity,
        component,
    ):
        raise ValueError("reference projection scope mismatch")
    validate_reference_projection(result, accepted_reference)


# --- EX-010 exact-scope projection (#13587); separate from consensus AcceptedReference ---


@dataclass(frozen=True, slots=True)
class FamilyName:
    family_id: str
    name: str
    provenance: Provenance

    def __post_init__(self) -> None:
        if not self.family_id.strip() or not self.name.strip():
            raise ValueError("family id and name must be non-blank")


@dataclass(frozen=True, slots=True)
class ExactScopeReference:
    """Snapshot-bound exact-scope reference facts for V33 classify overlays."""

    snapshot_id: str
    dictionary_version: str
    catalog: ReferenceCatalog
    family_names: tuple[FamilyName, ...]

    def __post_init__(self) -> None:
        if not self.snapshot_id.strip() or not self.dictionary_version.strip():
            raise ValueError("reference snapshot and dictionary version are required")
        object.__setattr__(self, "family_names", tuple(self.family_names))


@dataclass(frozen=True, slots=True)
class ExactScopeProjection:
    family_name: str | None = None
    family_id: str | None = None
    type_name: str | None = None
    type_index: str | None = None
    family_scope: str | None = None
    type_scope: str | None = None
    accepted_annotation_ids: tuple[str, ...] = ()


def resolve_reference_projection(
    reference: ExactScopeReference,
    *,
    target_id: str | None,
    taxon: str | None,
    entity: str | None,
) -> ExactScopeProjection:
    """Resolve exact whole-entity scope; do not infer unknown or ambiguous facts.

    Graph specificity and candidate consensus intentionally remain unsupported:
    multiple distinct memberships or type pairs never select a first row.
    """
    if target_id is None or taxon is None or entity is None:
        return ExactScopeProjection()
    memberships = tuple(
        item
        for item in reference.catalog.memberships
        if (item.target_id, item.taxon, item.entity, item.component)
        == (target_id, taxon, entity, None)
    )
    types = tuple(
        item
        for item in reference.catalog.type_assertions
        if (item.target_id, item.taxon, item.entity, item.component)
        == (target_id, taxon, entity, None)
    )
    if len(memberships) + len(types) > reference.catalog.limits.max_records:
        raise ValueError("reference annotation resource limit exceeded")
    family_ids = {item.family_id for item in memberships}
    names = {
        item.name for item in reference.family_names if item.family_id in family_ids
    }
    if family_ids - {item.family_id for item in reference.family_names}:
        raise ValueError("accepted family name dictionary is incomplete")
    family_id = (
        next(iter(family_ids)) if len(family_ids) == 1 and len(names) == 1 else None
    )
    family_name = next(iter(names)) if family_id else None
    pairs = {(item.type_name, item.type_index) for item in types}
    pair = next(iter(pairs)) if len(pairs) == 1 else (None, None)
    type_name, type_index = pair
    if (
        not type_name
        or not type_name.strip()
        or not type_index
        or not type_index.strip()
    ):
        type_name, type_index = None, None
    refs = set()
    if family_id:
        refs.update(item.provenance.decision_ref for item in memberships)
        refs.update(
            item.provenance.decision_ref
            for item in reference.family_names
            if item.family_id == family_id
        )
    if type_name:
        refs.update(item.provenance.decision_ref for item in types)
    scope = f"{taxon}:{entity}"
    return ExactScopeProjection(
        family_name,
        family_id,
        type_name,
        type_index,
        scope if family_id else None,
        scope if type_name else None,
        tuple(sorted(refs)),
    )


def validate_exact_scope_projection(
    result: ClassificationResult,
    accepted_reference: ExactScopeReference,
    *,
    taxon: str | None,
    entity: str | None,
) -> None:
    """Reject assertions not derivable from the supplied exact scoped reference."""
    if result.snapshot_id != accepted_reference.snapshot_id:
        raise ValueError("reference snapshot does not match classification")
    target = result.matched_target_id if result.match_status == "matched" else None
    expected = resolve_reference_projection(
        accepted_reference, target_id=target, taxon=taxon, entity=entity
    )
    actual = ExactScopeProjection(
        result.iuphar_family_name,
        result.iuphar_family_id,
        result.iuphar_type_name,
        result.iuphar_type_index,
        result.family_scope,
        result.type_scope,
        result.accepted_annotation_ids,
    )
    if actual != expected:
        raise ValueError("reference projection is not accepted for target and scope")
