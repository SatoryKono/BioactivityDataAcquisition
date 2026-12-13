"""Prepared transporter subclasses from the GtoPdb 2026.3.1 family graph."""

from __future__ import annotations

from collections.abc import Iterable

from .hierarchy import FamilyPath

TRANSPORTER_RULE = "gtopdb-2026.3.1-transporter-groups-v1"
_BRANCHES = {
    "863": "SLC",
    "136": "ABC",
    "138": "P-type ATPases",
    "156": "F-type ATPases",
    "157": "V-type ATPases",
}
# Family 193 is under branch 863 (SLC) in FAMILY_ROWS; subgroup only when working is SLC.
_FAMILIES = {"181": "SLC9", "152": "ABCB", "193": "SLC18"}


def transporter_group(
    paths: Iterable[FamilyPath], *, conflicting: bool
) -> tuple[str, str | None, str]:
    """Refine an independently confirmed Transporter, retaining fallback reasons."""
    paths = tuple(paths)
    votes = [
        {_BRANCHES[node] for node in path.root_to_leaf if node in _BRANCHES}
        for path in paths
    ]
    groups = set().union(*votes)
    if conflicting or len(groups) > 1 or (groups and not all(votes)):
        return "Other Transporter", None, "conflicting_transporter_branches"
    if not groups:
        return (
            "Other Transporter",
            None,
            "other_transporter_branch" if paths else "transporter_class_only",
        )
    families = {
        _FAMILIES[path.family_id] for path in paths if path.family_id in _FAMILIES
    }
    return (
        groups.pop(),
        families.pop() if len(families) == 1 else None,
        "reviewed_transporter_branch",
    )
