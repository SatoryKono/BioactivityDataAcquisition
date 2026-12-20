"""Graph invariants and deterministic full paths for taxonomy nodes."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from iuphar_target_class.taxonomy_node_identity import TaxonomyIdentityError

ParentMap = Mapping[str, tuple[str, ...]]


def parent_map_from_rows(
    rows: Iterable[tuple[int, str, tuple[int, ...]]],
) -> dict[str, tuple[str, ...]]:
    """Build a parent map keyed by literal official IDs."""
    parent_map: dict[str, tuple[str, ...]] = {}
    for family_id, _node_type, parents in rows:
        native = str(family_id)
        if native in parent_map:
            raise TaxonomyIdentityError(f"duplicate official id: {native}")
        parent_map[native] = tuple(str(parent) for parent in parents)
    return parent_map


def children_map(parent_map: ParentMap) -> dict[str, tuple[str, ...]]:
    """Invert parent links. Child order is sorted for determinism."""
    children: dict[str, list[str]] = defaultdict(list)
    for native, parents in parent_map.items():
        for parent in parents:
            children[parent].append(native)
    return {key: tuple(sorted(values, key=int)) for key, values in children.items()}


def descendants_inclusive(parent_map: ParentMap, root: str) -> frozenset[str]:
    """Return the root and every descendant reachable by parent links."""
    children = children_map(parent_map)
    seen: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(children.get(node, ()))
    return frozenset(seen)


def all_full_paths(parent_map: ParentMap) -> dict[str, tuple[tuple[str, ...], ...]]:
    """Return every root-to-node path. Multi-parent nodes keep every path."""
    memo: dict[str, tuple[tuple[str, ...], ...]] = {}

    def paths(node: str) -> tuple[tuple[str, ...], ...]:
        cached = memo.get(node)
        if cached is not None:
            return cached
        parents = parent_map[node]
        if not parents:
            memo[node] = ((node,),)
            return memo[node]
        collected: list[tuple[str, ...]] = []
        for parent in parents:
            for prefix in paths(parent):
                collected.append((*prefix, node))
        ordered = tuple(sorted(collected))
        memo[node] = ordered
        return ordered

    for node in parent_map:
        paths(node)
    return memo


def format_path(path: Sequence[str]) -> str:
    """Serialize one path as a stable arrow chain."""
    return "->".join(path)


def validate_official_graph(parent_map: ParentMap) -> None:
    """Reject orphans, cycles, missing parents and duplicate parent links."""
    nodes = set(parent_map)
    for native, parents in parent_map.items():
        if len(parents) != len(set(parents)):
            raise TaxonomyIdentityError(f"duplicate parent link on {native}")
        if native in parents:
            raise TaxonomyIdentityError(f"self-loop on {native}")
        missing = [parent for parent in parents if parent not in nodes]
        if missing:
            raise TaxonomyIdentityError(
                f"parent reference without a valid node: {native} -> {missing}"
            )
    _reject_cycles(parent_map)
    _reject_orphans(parent_map)


def _reject_cycles(parent_map: ParentMap) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise TaxonomyIdentityError(f"parent cycle at {node}")
        visiting.add(node)
        for parent in parent_map[node]:
            walk(parent)
        visiting.remove(node)
        visited.add(node)

    for node in parent_map:
        walk(node)


def _reject_orphans(parent_map: ParentMap) -> None:
    referenced = {parent for parents in parent_map.values() for parent in parents}
    dangling = referenced - set(parent_map)
    if dangling:
        raise TaxonomyIdentityError(f"orphan parent ids: {sorted(dangling, key=int)}")


def diamond_ids(parent_map: ParentMap) -> tuple[str, ...]:
    """Official nodes with more than one immediate parent."""
    return tuple(
        sorted(
            (node for node, parents in parent_map.items() if len(parents) > 1), key=int
        )
    )
