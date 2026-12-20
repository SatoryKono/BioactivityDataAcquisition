"""Decisions for the 44 catalog/path conflicts under SLC branch 863."""

from __future__ import annotations

from iuphar_target_class.taxonomy_audit import CONTROL_33, TRANSFERASE_10
from iuphar_target_class.taxonomy_node_graph import descendants_inclusive
from iuphar_target_class.taxonomy_node_identity import (
    UNLABELED_BRANCH_863,
    official_id,
)
from iuphar_target_class.taxonomy_node_sources import (
    BRANCH_863_ROOT,
    GROUPING_145,
    HISTORICAL_44,
    load_catalog_labels,
    load_historical_audit_labels,
    official_types,
)


def branch_863_conflict_rows(
    parent_map: dict[str, tuple[str, ...]],
) -> list[dict[str, str]]:
    """One reproducible decision or HOLD for each of the 44 historical conflicts."""
    branch = descendants_inclusive(parent_map, BRANCH_863_ROOT)
    current = load_catalog_labels()
    historical = load_historical_audit_labels()
    types = official_types()
    rows: list[dict[str, str]] = []
    for native in sorted(HISTORICAL_44, key=int):
        if native not in branch:
            raise RuntimeError(f"historical conflict is outside branch 863: {native}")
        current_label = current[native]
        historical_label = historical[native]
        decision, reason, owner = _decide(
            native, current_label, historical_label, types[native]
        )
        rows.append(
            {
                "family_id": native,
                "stable_id": official_id(native).stable_id,
                "historical_label": historical_label,
                "current_label": current_label,
                "node_type": types[native],
                "decision": decision,
                "reason": reason,
                "owner": owner,
            }
        )
    return rows


def unlabeled_branch_rows(
    parent_map: dict[str, tuple[str, ...]],
) -> list[dict[str, str]]:
    """Two unlabeled branch nodes. Membership is not simulated."""
    branch = descendants_inclusive(parent_map, BRANCH_863_ROOT)
    current = load_catalog_labels()
    rows: list[dict[str, str]] = []
    for native in sorted(UNLABELED_BRANCH_863, key=int):
        if native not in branch:
            raise RuntimeError(f"unlabeled node is outside branch 863: {native}")
        if native in current:
            raise RuntimeError(
                f"unlabeled node unexpectedly has a catalog label: {native}"
            )
        rows.append(
            {
                "family_id": native,
                "stable_id": official_id(native).stable_id,
                "catalog_label": "",
                "decision": "NO_MEMBERSHIP",
                "reason": "catalog has no label; membership is not simulated",
            }
        )
    return rows


def _decide(
    native: str,
    current_label: str,
    historical_label: str,
    node_type: str,
) -> tuple[str, str, str]:
    if native in CONTROL_33:
        if current_label != "SLC":
            raise RuntimeError(
                f"control family {native} current label is not SLC: {current_label!r}"
            )
        if historical_label == "ABC":
            reason = (
                "historical catalog ABC conflicted with branch 863; "
                "current label SLC after #14678; official id unchanged"
            )
        elif historical_label == "SLC":
            reason = (
                "control family already labeled SLC on the #14686 snapshot; "
                "#14678 remains the owner of the 33-family handoff"
            )
        else:
            raise RuntimeError(
                f"control family {native} historical label drifted: {historical_label!r}"
            )
        return ("RESOLVED", reason, "#14678")
    if native == GROUPING_145:
        return (
            "HOLD",
            "grouping node 145 cannot vote; catalog label is recorded without a vote",
            "#14686",
        )
    if native in TRANSFERASE_10:
        if current_label != "Transferase":
            raise RuntimeError(f"transferase conflict {native} lost its catalog label")
        return (
            "BLOCK",
            f"catalog Transferase on {node_type} node {native} remains incompatible",
            "#14686",
        )
    raise RuntimeError(f"unclassified historical conflict: {native}")
