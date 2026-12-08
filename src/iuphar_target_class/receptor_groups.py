"""Release-bound receptor refinements for the reviewed GtoPdb family graph.

The GtoPdb GPCR family overview (family 694) distinguishes rhodopsin,
secretin, glutamate, Frizzled and Adhesion. Its immediate tree level is not
a group. The keys below denote reviewed family identities in release 2026.3.1.
The v2 additions bind the release's target/family pairs to the provider's
five GPCR class lists. See reports/evidence/13923 for the crosswalk.
"""

from __future__ import annotations

from collections.abc import Iterable

from .hierarchy import FamilyPath

RECEPTOR_RULE = "gtopdb-2026.3.1-receptor-groups-v2"
_GPCR = {
    "1": "A",
    "2": "A",
    "3": "A",
    "4": "A",
    "5": "A",
    "6": "A",
    "7": "A",
    "9": "A",
    "10": "A",
    "11": "B",
    "12": "C",
    "13": "A",
    "14": "A",
    "15": "A",
    "16": "A",
    "17": "Adhesion",
    "18": "C",
    "19": "B",
    "20": "A",
    "21": "A",
    "25": "Frizzled",
    "26": "C",
    "27": "A",
    "29": "B",
    "30": "A",
    "31": "A",
    "33": "A",
    "35": "A",
    "36": "A",
    "38": "A",
    "40": "C",
    "41": "A",
    "43": "A",
    "46": "A",
    "47": "A",
    "50": "A",
    "51": "A",
    "52": "A",
    "53": "B",
    "55": "A",
    "58": "A",
    "59": "A",
    "61": "A",
    "62": "A",
    "63": "A",
    "65": "A",
    "66": "A",
    "135": "A",
    "1114": "A",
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
