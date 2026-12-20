"""Typed taxonomy lifecycle: rename, merge, split, withdraw.

A rename keeps the stable ID. A split never transfers decisions unless one
successor is proven. Withdrawn IDs cannot be reused.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from iuphar_target_class.taxonomy_node_identity import (
    DIMENSION_FAMILY,
    TaxonomyIdentityError,
    parse_stable_id,
    reject_name_derived_id,
)


@dataclass(frozen=True, slots=True)
class NodeRecord:
    """One versioned taxonomy node."""

    stable_id: str
    namespace: str
    native_id: str
    node_type: str
    dimension: str
    graph_version: str
    parents: tuple[str, ...]
    valid_from: str
    valid_to: str | None
    source: str
    display_name: str | None
    catalog_label: str | None
    status: str


@dataclass(frozen=True, slots=True)
class RelationRecord:
    """Typed replacement or hierarchy relation."""

    relation: str
    source_id: str
    target_id: str
    graph_version: str
    evidence: str | None
    decision: str


@dataclass(frozen=True, slots=True)
class RegistrySnapshot:
    """Immutable snapshot of nodes, relations and retired IDs."""

    graph_version: str
    nodes: tuple[NodeRecord, ...]
    relations: tuple[RelationRecord, ...]
    retired_ids: frozenset[str]


def index_nodes(snapshot: RegistrySnapshot) -> dict[str, NodeRecord]:
    """Index nodes by stable ID and reject duplicates."""
    indexed: dict[str, NodeRecord] = {}
    for node in snapshot.nodes:
        if node.stable_id in indexed:
            raise TaxonomyIdentityError(f"duplicate stable id: {node.stable_id}")
        indexed[node.stable_id] = node
    return indexed


def rename_node(
    snapshot: RegistrySnapshot,
    stable_id: str,
    *,
    display_name: str | None,
    catalog_label: str | None,
    graph_version: str,
) -> RegistrySnapshot:
    """Rename a node without changing its stable identifier."""
    nodes = index_nodes(snapshot)
    current = nodes.get(stable_id)
    if current is None:
        raise TaxonomyIdentityError(f"rename target is missing: {stable_id}")
    reject_name_derived_id(current.native_id, display_name)
    updated = replace(
        current,
        display_name=display_name,
        catalog_label=catalog_label,
        graph_version=graph_version,
    )
    relation = RelationRecord(
        relation="rename",
        source_id=stable_id,
        target_id=stable_id,
        graph_version=graph_version,
        evidence="display-name-change",
        decision="KEEP_ID",
    )
    new_nodes = tuple(
        updated if node.stable_id == stable_id else node for node in snapshot.nodes
    )
    return RegistrySnapshot(
        graph_version=graph_version,
        nodes=new_nodes,
        relations=(*snapshot.relations, relation),
        retired_ids=snapshot.retired_ids,
    )


def split_node(
    snapshot: RegistrySnapshot,
    stable_id: str,
    successors: Sequence[str],
    *,
    evidence: str | None,
    graph_version: str,
) -> RegistrySnapshot:
    """Record a split. Ambiguous heirs stay HOLD and keep the old ID."""
    nodes = index_nodes(snapshot)
    if stable_id not in nodes:
        raise TaxonomyIdentityError(f"split source is missing: {stable_id}")
    unique = tuple(dict.fromkeys(successors))
    if len(unique) < 2:
        raise TaxonomyIdentityError("split requires at least two successors")
    for successor in unique:
        parse_stable_id(successor)
        if successor in snapshot.retired_ids:
            raise TaxonomyIdentityError(f"split reuses retired id: {successor}")
    proven = evidence is not None and len(unique) == 1
    decision = "TRANSFER" if proven else "HOLD"
    relations = list(snapshot.relations)
    for successor in unique:
        relations.append(
            RelationRecord(
                relation="split",
                source_id=stable_id,
                target_id=successor,
                graph_version=graph_version,
                evidence=evidence,
                decision=decision,
            )
        )
    return RegistrySnapshot(
        graph_version=graph_version,
        nodes=snapshot.nodes,
        relations=tuple(relations),
        retired_ids=snapshot.retired_ids,
    )


def apply_split_successor(
    snapshot: RegistrySnapshot,
    stable_id: str,
    chosen_successor: str,
) -> str:
    """Refuse automatic transfer when a split has two or more heirs."""
    heirs = [
        relation.target_id
        for relation in snapshot.relations
        if relation.relation == "split" and relation.source_id == stable_id
    ]
    if len(set(heirs)) != 1:
        raise TaxonomyIdentityError(
            "ambiguous split requires a separate decision; "
            f"refusing automatic successor {chosen_successor}"
        )
    only = heirs[0]
    if only != chosen_successor:
        raise TaxonomyIdentityError("chosen successor is not the proven heir")
    return only


def merge_nodes(
    snapshot: RegistrySnapshot,
    source_ids: Sequence[str],
    survivor_id: str,
    *,
    evidence: str,
    graph_version: str,
) -> RegistrySnapshot:
    """Merge nodes onto one survivor. Retired IDs stay retired."""
    if len(tuple(dict.fromkeys(source_ids))) < 2:
        raise TaxonomyIdentityError("merge requires at least two source ids")
    nodes = index_nodes(snapshot)
    if survivor_id not in nodes:
        raise TaxonomyIdentityError(f"merge survivor is missing: {survivor_id}")
    retired = set(snapshot.retired_ids)
    relations = list(snapshot.relations)
    for source_id in source_ids:
        if source_id not in nodes:
            raise TaxonomyIdentityError(f"merge source is missing: {source_id}")
        relations.append(
            RelationRecord(
                relation="merge",
                source_id=source_id,
                target_id=survivor_id,
                graph_version=graph_version,
                evidence=evidence,
                decision="MERGE",
            )
        )
        if source_id != survivor_id:
            retired.add(source_id)
    kept = tuple(
        node
        if node.stable_id not in retired or node.stable_id == survivor_id
        else replace(node, status="withdrawn", valid_to=graph_version)
        for node in snapshot.nodes
    )
    return RegistrySnapshot(
        graph_version=graph_version,
        nodes=kept,
        relations=tuple(relations),
        retired_ids=frozenset(retired),
    )


def withdraw_node(
    snapshot: RegistrySnapshot,
    stable_id: str,
    *,
    graph_version: str,
) -> RegistrySnapshot:
    """Withdraw a node. The retired ID cannot be issued again."""
    nodes = index_nodes(snapshot)
    if stable_id not in nodes:
        raise TaxonomyIdentityError(f"withdraw target is missing: {stable_id}")
    updated = tuple(
        replace(node, status="withdrawn", valid_to=graph_version)
        if node.stable_id == stable_id
        else node
        for node in snapshot.nodes
    )
    relation = RelationRecord(
        relation="withdraw",
        source_id=stable_id,
        target_id=stable_id,
        graph_version=graph_version,
        evidence="withdrawn",
        decision="RETIRE",
    )
    return RegistrySnapshot(
        graph_version=graph_version,
        nodes=updated,
        relations=(*snapshot.relations, relation),
        retired_ids=frozenset({*snapshot.retired_ids, stable_id}),
    )


def reject_reused_id(snapshot: RegistrySnapshot, stable_id: str) -> None:
    """A withdrawn identifier cannot return as a live node."""
    if stable_id in snapshot.retired_ids:
        raise TaxonomyIdentityError(f"retired id reused: {stable_id}")


def reject_cross_dimension_link(
    source: NodeRecord,
    target: NodeRecord,
) -> None:
    """Parent links stay inside one dimension."""
    if source.dimension != target.dimension:
        raise TaxonomyIdentityError(
            "cross-dimension reference: "
            f"{source.stable_id} ({source.dimension}) -> "
            f"{target.stable_id} ({target.dimension})"
        )
    if source.dimension != DIMENSION_FAMILY and source.namespace != target.namespace:
        raise TaxonomyIdentityError("cross-namespace parent link")


def lookup_historical(
    snapshots: Mapping[str, RegistrySnapshot],
    graph_version: str,
    stable_id: str,
) -> NodeRecord:
    """Read one node from a supported historical snapshot."""
    snapshot = snapshots.get(graph_version)
    if snapshot is None:
        raise TaxonomyIdentityError(f"historical version is missing: {graph_version}")
    node = index_nodes(snapshot).get(stable_id)
    if node is None:
        raise TaxonomyIdentityError(
            f"historical node is missing: {graph_version} {stable_id}"
        )
    return node
