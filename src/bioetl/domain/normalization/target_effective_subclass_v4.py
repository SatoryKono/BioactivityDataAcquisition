"""Versioned evidence for effective subclass projection 1.2.0."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import NamedTuple

from bioetl.domain.normalization._reference_id_support import (
    _parse_json_array,
    _parse_json_object,
)
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_cascade_contract import CASCADE_PARENTS
from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    row_accessions,
    row_component_id,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD as EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256 as EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    EFFECTIVE_SUBCLASS_V4_VERSION as EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_BY_ID,
    FAMILY_SUBCLASS_RELEASE,
    FAMILY_SUBCLASS_SNAPSHOT,
    FAMILY_SUBCLASS_SOURCE_SHA256,
    OTHER_PROTEIN,
)
from bioetl.domain.normalization.target_subclass_reviews import WORKING_REVIEW_SOURCE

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


def _family_profile_matches(
    row: Mapping[str, object], working: Mapping[str, object]
) -> bool:
    identity = (
        row.get("iuphar_target_id") == working.get("provider_target_id"),
        row.get("target_class_profile_sha256") == working.get("profile_sha256"),
        working.get("snapshot_id") == FAMILY_SUBCLASS_SNAPSHOT,
        working.get("release") == FAMILY_SUBCLASS_RELEASE,
    )
    return all(identity)


def _family_component_matches(working: Mapping[str, object]) -> bool:
    return (
        working.get("entity") == "SINGLE PROTEIN"
        and working.get("scope") == "target"
        and _SHA256.fullmatch(str(working.get("provider_payload_sha256"))) is not None
        and all(working.get(key) for key in ("taxon", "component_id", "accession"))
    )


def _family_scope(row: Mapping[str, object], working: Mapping[str, object]) -> bool:
    # Membership and identity must come from the same frozen target projection.
    return (
        row.get("iuphar_match_status") == "matched"
        and row.get("iuphar_annotation_status") in {"complete", "partial"}
        and _family_profile_matches(row, working)
        and _family_component_matches(working)
    )


def _transporter_family_label(label: str | None, nodes: list[str]) -> str | None:
    branches = TRANSPORTER_BRANCHES.keys() & set(nodes)
    groups = {TRANSPORTER_BRANCHES[branch] for branch in branches}
    if len(groups) != 1:
        return None
    (group,) = groups
    return group if label in {None, group} else None


def _family_label(parent: object, family_id: str, nodes: list[str]) -> str | None:
    label = FAMILY_SUBCLASS_BY_ID.get(family_id)
    if label == OTHER_PROTEIN:
        return label
    if parent == "Enzyme":
        return label if label in EC_LABELS else None
    return _transporter_family_label(label, nodes)


def _path_nodes(value: object, family_id: str) -> list[str] | None:
    if not isinstance(value, list) or value[-1:] != [family_id]:
        return None
    return value if all(isinstance(node, str) for node in value) else None


def _known_family_path(
    path: object, accepted: set[str]
) -> tuple[str, list[str]] | None:
    if not isinstance(path, dict):
        return None
    family_id = path.get("family_id")
    if not isinstance(family_id, str) or family_id not in accepted:
        return None
    nodes = _path_nodes(path.get("root_to_leaf"), family_id)
    return (family_id, nodes) if nodes is not None else None


def _labels_by_family(
    row: Mapping[str, object], accepted: set[str]
) -> dict[str, set[str]]:
    labels: dict[str, set[str]] = {}
    for raw in _parse_json_array(row.get("iuphar_family_paths")) or ():
        if path := _known_family_path(raw, accepted):
            family_id, nodes = path
            if label := _family_label(row.get("effective_class"), family_id, nodes):
                labels.setdefault(family_id, set()).add(label)
    return labels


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
    return _unambiguous_subclasses(_labels_by_family(row, accepted))


def _unambiguous_subclasses(labels: dict[str, set[str]]) -> tuple[FamilySubclass, ...]:
    return tuple(
        FamilySubclass(key, next(iter(values)))
        for key, values in sorted(labels.items())
        if len(values) == 1
    )


def _concrete_family_label(labels: set[str]) -> tuple[str, str] | None:
    concrete = labels - {OTHER_PROTEIN}
    if len(concrete) >= 2:
        return MULTIFUNCTIONAL_ENZYME_SUBCLASS, "multiple_confirmed_family_subclasses"
    if len(concrete) == 1 and OTHER_PROTEIN in labels:
        return next(iter(concrete)), "concrete_family_subclass_over_other_protein"
    return None


def family_subclass(
    pairs: tuple[FamilySubclass, ...],
) -> V4Subclass | None:
    """Combine reviewed family votes after excluding the generic Other Protein."""
    selected = _concrete_family_label({pair.label for pair in pairs})
    if selected is None:
        return None
    label, reason = selected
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


class BaseDecision(NamedTuple):
    """Working decision before the V4 family and EC refinements."""

    label: str
    kind: str
    reason: str
    references: tuple[str, ...] = ()
    subgroup: str | None = None
    component_role: str | None = None


def _candidate_family_decision(
    row: Mapping[str, object], working: Mapping[str, object]
) -> V4Subclass | None:
    if row.get("effective_class") not in {"Enzyme", "Transporter"}:
        return None
    scope = (row_accessions(row), row_component_id(row))
    if scope != ([working.get("accession")], working.get("component_id")):
        return None
    return family_subclass(scoped_family_subclasses(row, working))


def _enzyme_review_prevents_override(base: BaseDecision) -> bool:
    return base.kind == "role" or (
        base.reason == "reviewed_component_reactions"
        and base.label == MULTIFUNCTIONAL_ENZYME_SUBCLASS
    )


def refine_subclass(
    row: Mapping[str, object], working: Mapping[str, object], base: BaseDecision
) -> V4Subclass | None:
    """Refine the working label only with scoped V4 evidence."""
    if _enzyme_review_prevents_override(base):
        return None
    # A scoped review can establish that two reported EC groups describe one
    # transferred reaction.
    if (
        row.get("effective_class") == "Enzyme"
        and base.reason != "reviewed_component_reactions"
    ) and (ec := ec_multifunctional(row, working)):
        return ec
    return _candidate_family_decision(row, working)


def project_reviewed_local_membership(
    row: Mapping[str, object], *, validate: Callable[[Mapping[str, object]], bool]
) -> dict[str, str]:
    """Sync a verified local working membership with its effective array in V40."""
    if row.get("target_subclass_status") != "local":
        return {}
    evidence = _parse_json_object(row.get("target_subclass_evidence")) or {}
    working = row.get("target_working_subclass")
    labels = _parse_json_array(row.get("effective_subclasses") or "[]")
    canonical_parent = CASCADE_PARENTS.get(str(working))
    if not all(
        (
            evidence.get("source")
            in ("BioETL reviewed protein group", WORKING_REVIEW_SOURCE),
            isinstance(working, str),
            canonical_parent is not None,
            canonical_parent == row.get("effective_class"),
            labels in ([], [working]),
            validate(row),
        )
    ):
        return {}
    return {"effective_subclasses": serialize_json_canonical([working])}
