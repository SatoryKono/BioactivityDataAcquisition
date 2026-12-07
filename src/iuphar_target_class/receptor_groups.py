"""Release-bound receptor refinements for the reviewed GtoPdb family graph.

The GtoPdb GPCR family overview (family 694) distinguishes rhodopsin,
secretin, glutamate, Frizzled and Adhesion. Its immediate tree level is not
a group. The keys below denote reviewed family identities in release 2026.3.1.
"""

from __future__ import annotations

from collections.abc import Iterable

from .hierarchy import FamilyPath

RECEPTOR_RULE = "gtopdb-2026.3.1-receptor-groups-v1"
_GPCR = {
    "1": "A",
    "16": "A",
    "29": "B",
    "40": "C",
    "18": "C",
    "25": "Frizzled",
    "17": "Adhesion",
}
_FAMILY_GROUPS = {
    "G protein-coupled receptors": _GPCR,
    "Catalytic receptors": {
        "304": "Receptor tyrosine kinases",
        "303": "Receptor serine/threonine kinases",
        "1022": "Receptor guanylyl cyclases",
        "662": "Receptor guanylyl cyclases",
    },
    "Nuclear hormone receptors": {
        "96": "Estrogen receptors",
        "98": "3-Ketosteroid receptors",
    },
}


def receptor_group(
    label: str, paths: Iterable[FamilyPath], release: str
) -> tuple[str | None, str]:
    """Require compatible reviewed IDs on all paths of a confirmed receptor."""
    if release != "2026.3.1":
        return None, "unreviewed_receptor_release"
    mapping = _FAMILY_GROUPS.get(label, {})
    votes = [
        {mapping[key] for key in path.root_to_leaf if key in mapping} for path in paths
    ]
    candidates = set().union(*votes)
    if len(candidates) > 1:
        return None, "conflicting_receptor_families"
    if not votes or not all(votes):
        return None, "unmapped_receptor_family"
    return candidates.pop(), "reviewed_receptor_family"
