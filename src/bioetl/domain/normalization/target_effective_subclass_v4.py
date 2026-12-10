"""Versioned evidence for effective subclass projection 1.2.0."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import NamedTuple

from bioetl.domain.normalization._reference_id_support import _parse_json_array
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_BY_ID,
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
    FAMILY_SUBCLASS_SOURCE_SHA256,
    OTHER_PROTEIN,
)

EFFECTIVE_SUBCLASS_V4_VERSION = "1.2.0"
EFFECTIVE_SUBCLASS_V4_POLICY_FIELD = "target_subclass_family_catalog_sha256"
# The policy revision is in the version marker. This second physical identifier
# pins the family vocabulary and identifies an empty V4 Delta table.
EFFECTIVE_SUBCLASS_V4_POLICY_SHA256 = FAMILY_SUBCLASS_SOURCE_SHA256

EC_LABELS = frozenset(EC_ENZYME_SUBCLASS_LABELS)
TRANSPORTER_BRANCHES = {
    "136": "ABC",
    "863": "SLC",
    "138": "P-type ATPases",
    "156": "F-type ATPases",
    "157": "V-type ATPases",
}
_SHA256 = re.compile(r"[0-9a-f]{64}")


class FamilySubclass(NamedTuple):
    family_id: str
    label: str


class V4Subclass(NamedTuple):
    label: str
    reason: str
    kind: str
    evidence: dict[str, object]


def _scoped_ec(
    row: Mapping[str, object], working: Mapping[str, object]
) -> dict[str, object] | None:
    if row.get("ec_assignment_status") != "multiple_groups" or not valid_ec_decision(
        row
    ):
        return None
    ec = json.loads(str(row["ec_evidence"]))
    scope = ("target_id", "component_id", "accession", "taxon", "entity")
    return ec if all(ec.get(field) == working.get(field) for field in scope) else None


def ec_multifunctional(
    row: Mapping[str, object], working: Mapping[str, object]
) -> V4Subclass | None:
    """Use multiple validated EC classes for the same catalytic component."""
    ec = _scoped_ec(row, working)
    if ec is None:
        return None
    groups = json.loads(str(row["ec_top_level_categories"]))
    return V4Subclass(
        MULTIFUNCTIONAL_ENZYME_SUBCLASS,
        "multiple_confirmed_ec_subclasses",
        "catalytic",
        {
            "groups": groups,
            "subclasses": sorted(
                EC_ENZYME_SUBCLASS_LABELS[group - 1] for group in groups
            ),
            "component_form": ec["component_form"],
            "component_codes": ec["component_codes"],
        },
    )


def _family_scope(row: Mapping[str, object], working: Mapping[str, object]) -> bool:
    # Match metadata and membership come from the same frozen target projection.
    # A failed or conflicting identity may not contribute a family vote.
    return (
        row.get("iuphar_match_status") == "matched"
        and row.get("iuphar_annotation_status") in {"complete", "partial"}
        and row.get("iuphar_target_id") == working.get("provider_target_id")
        and row.get("target_class_profile_sha256") == working.get("profile_sha256")
        and working.get("snapshot_id") == FAMILY_SUBCLASS_SNAPSHOT
        and working.get("release") == FAMILY_SUBCLASS_RELEASE
        and working.get("entity") == "SINGLE PROTEIN"
        and working.get("scope") == "target"
        and _SHA256.fullmatch(str(working.get("provider_payload_sha256"))) is not None
        and all(working.get(key) for key in ("taxon", "component_id", "accession"))
    )


def _family_label(parent: object, family_id: str, nodes: list[object]) -> str | None:
    label = FAMILY_SUBCLASS_BY_ID.get(family_id)
    if label == OTHER_PROTEIN:
        return label
    if parent == "Enzyme":
        return label if label in EC_LABELS else None
    groups = {
        TRANSPORTER_BRANCHES[node]
        for node in nodes
        if isinstance(node, str) and node in TRANSPORTER_BRANCHES
    }
    if len(groups) != 1:
        return None
    (group,) = groups
    return group if label in {None, group} else None


def scoped_family_subclasses(
    row: Mapping[str, object], working: Mapping[str, object]
) -> tuple[FamilySubclass, ...]:
    """Resolve concrete labels for confirmed leaf memberships in the pinned release."""
    if not _family_scope(row, working):
        return ()
    accepted = {
        identifier
        for identifier in _parse_json_array(row.get("iuphar_family_ids")) or ()
        if isinstance(identifier, str)
    }
    paths = _parse_json_array(row.get("iuphar_family_paths")) or ()
    labels: dict[str, set[str]] = {}
    for path in paths:
        if not isinstance(path, dict):
            continue
        family_id, nodes = path.get("family_id"), path.get("root_to_leaf")
        if (
            not isinstance(family_id, str)
            or family_id not in accepted
            or not isinstance(nodes, list)
            or not nodes
            or nodes[-1] != family_id
            or not all(isinstance(node, str) for node in nodes)
        ):
            continue
        label = _family_label(row.get("effective_class"), family_id, nodes)
        if label is not None:
            labels.setdefault(family_id, set()).add(label)
    return tuple(
        FamilySubclass(key, next(iter(values)))
        for key, values in sorted(labels.items())
        if len(values) == 1
    )


def family_subclass(
    pairs: tuple[FamilySubclass, ...],
) -> V4Subclass | None:
    """Combine reviewed family votes after excluding the generic Other Protein."""
    concrete = {pair.label for pair in pairs} - {OTHER_PROTEIN}
    if len(concrete) >= 2:
        label = MULTIFUNCTIONAL_ENZYME_SUBCLASS
        reason = "multiple_confirmed_family_subclasses"
    elif len(concrete) == 1 and any(pair.label == OTHER_PROTEIN for pair in pairs):
        label = next(iter(concrete))
        reason = "concrete_family_subclass_over_other_protein"
    else:
        return None
    return V4Subclass(
        label,
        reason,
        "family",
        {
            "family_subclasses": [
                {
                    "family_id": pair.family_id,
                    "subclass": pair.label,
                    "source_row": pair.family_id,
                }
                for pair in pairs
            ],
            "source_sha256": FAMILY_SUBCLASS_SOURCE_SHA256,
            "source_release": FAMILY_SUBCLASS_RELEASE,
        },
    )
