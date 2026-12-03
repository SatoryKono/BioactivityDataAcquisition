"""Select a bounded literal candidate scope without granting acceptance."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import NotRequired, TypedDict

from iuphar_target_class.reference_catalog import Limits


class _Relation(TypedDict):
    kind: str
    target_id: NotRequired[str]
    family_id: NotRequired[str]
    child_family_id: NotRequired[str]
    parent_family_id: NotRequired[str]


def _checked_target_scope(target_ids: tuple[str, ...], limits: Limits) -> set[str]:
    if (
        not target_ids
        or any(
            not isinstance(item, str) or not item or item != item.strip()
            for item in target_ids
        )
        or len(set(target_ids)) != len(target_ids)
    ):
        raise ValueError("invalid extended candidate target scope")
    # Every selected target needs a membership; max_candidates instead bounds
    # candidates within each individual reference projection.
    if len(target_ids) > limits.max_records:
        raise ValueError("extended candidate reference resource_limit")
    return set(target_ids)


def _scope_families(relations: list[_Relation], requested: set[str]) -> set[str]:
    memberships = [
        item
        for item in relations
        if item["kind"] == "membership" and item["target_id"] in requested
    ]
    if {item["target_id"] for item in memberships} != requested:
        raise ValueError("unknown extended candidate target scope")
    parents: dict[str, set[str]] = defaultdict(set)
    for item in relations:
        if item["kind"] == "family_edge":
            parents[item["child_family_id"]].add(item["parent_family_id"])
    families = {item["family_id"] for item in memberships}
    pending = list(families)
    while pending:
        for parent in parents[pending.pop()] - families:
            families.add(parent)
            pending.append(parent)
    return families


def scoped_snapshot(
    snapshot: bytes, target_ids: tuple[str, ...], limits: Limits
) -> bytes:
    """Keep all memberships and ancestor facts for the explicit target scope."""
    requested = _checked_target_scope(target_ids, limits)
    relations: list[_Relation] = json.loads(snapshot)["relations"]
    families = _scope_families(relations, requested)
    selected = [
        item
        for item in relations
        if (item["kind"] == "membership" and item["target_id"] in requested)
        or (item["kind"] == "family" and item["family_id"] in families)
        or (item["kind"] == "family_edge" and item["child_family_id"] in families)
    ]
    return json.dumps({"relations": selected}, ensure_ascii=False).encode("utf-8")
