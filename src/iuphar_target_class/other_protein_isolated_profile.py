"""Isolated Other Protein Target permits. Test decisions are not accepted gain."""

from __future__ import annotations

from collections.abc import Mapping

PROFILE = "isolated-test-v1"
SCOPE_FIELDS = (
    "target_id",
    "component_id",
    "accession",
    "taxon",
    "form",
    "parent",
    "origin",
    "gold_evidence_sha256",
    "profile",
    "official",
)


def isolated_local_assignment(
    row: Mapping[str, object],
    permission: Mapping[str, object],
) -> dict[str, object] | None:
    """Assign a local test term only when the scoped permit matches exactly.

    The official label and its source stay unchanged. A missing role, a domain
    without that role, an unconfirmed parent, or any scope substitution
    refuses the assignment. The result is not an accepted increment.
    """
    if row.get("profile") != PROFILE or permission.get("profile") != PROFILE:
        return None
    if row.get("parent") != "confirmed" or permission.get("parent") != "confirmed":
        return None
    if permission.get("form_evidence") is not True:
        return None
    if permission.get("role_evidence") is not True:
        return None
    term = permission.get("term")
    if not isinstance(term, str) or not term:
        return None
    for field in SCOPE_FIELDS:
        if field not in row or field not in permission:
            return None
        if row[field] != permission[field]:
            return None
    return {
        "official": row["official"],
        "local": term,
        "source": row["origin"],
        "accepted_gain": 0,
    }
