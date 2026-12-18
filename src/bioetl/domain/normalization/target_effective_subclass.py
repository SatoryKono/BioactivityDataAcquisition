"""Project effective target classes and validate their scoped subclass decisions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple

from bioetl.domain.normalization import target_family_subclass_catalog as families
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
    select_effective_enzyme_subclass,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    reviewed_activity,
    row_accessions,
    row_component_id,
    scoped_subclass_review,
    transporter_subgroup,
    verified_ion_channel_review,
    verified_transporter_review,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
    EFFECTIVE_SUBCLASS_V4_VERSION,
    V4Subclass,
    ec_multifunctional,
    family_subclass,
    scoped_family_subclasses,
)
from bioetl.domain.normalization.target_subclass_decision import (
    NUCLEAR_RECEPTOR_SUBCLASS,
    matches_effective_projection,
    projects_effective_subclass,
    valid_subclass_decision,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    ENZYME_REVIEWS,
    ION_CHANNEL_REVIEWS,
    TRANSPORTER_ROLE_REVIEWS,
    SubclassReview,
)

EFFECTIVE_SUBCLASS_VERSION = "1.1.0"
EFFECTIVE_SUBCLASS_MARKER = "effective_subclass_projection_version"
_ION_CHANNEL = "Ion Channel"
_UNRESOLVED = {
    "Enzyme": "Unresolved enzyme subclass",
    "Transporter": "Unresolved transporter subclass",
    _ION_CHANNEL: "Unresolved ion channel subclass",
}
_TRANSPORTER_GROUPS = frozenset(
    {"ABC", "SLC", "P-type ATPases", "F-type ATPases", "V-type ATPases"}
)
_OTHER_TRANSPORTER = "Other Transporter"
_VOLTAGE_GATED = "Voltage-gated ion channels"
_SUBGROUP_STATUSES = ("official", "local", "fallback")
EFFECTIVE_SUBCLASS_LABELS = {
    "Enzyme": frozenset(EC_ENZYME_SUBCLASS_LABELS)
    | {review.label for review in ENZYME_REVIEWS.values()}
    | {_UNRESOLVED["Enzyme"]},
    "Transporter": _TRANSPORTER_GROUPS
    | {_OTHER_TRANSPORTER, _UNRESOLVED["Transporter"]},
}
# Reviewed Voltage-gated labels only. Kept outside EFFECTIVE_SUBCLASS_LABELS so
# contract generation does not require every Ion Channel row to carry one label.
ION_CHANNEL_EFFECTIVE_SUBCLASS_LABELS = frozenset(
    {_VOLTAGE_GATED, _UNRESOLVED[_ION_CHANNEL]}
)


class _Decision(NamedTuple):
    label: str
    kind: str
    reason: str
    references: tuple[str, ...] = ()
    subgroup: str | None = None
    component_role: str | None = None


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, str):
        raise ValueError("Effective subclass requires canonical JSON evidence")
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("Effective subclass evidence must be an object")
    return parsed


def _same_reported_form(review: SubclassReview, ec: Mapping[str, object]) -> bool:
    codes = ec.get("component_codes")
    return (
        ec.get("component_form") == review.form
        and isinstance(codes, list)
        and sorted(codes) == sorted(review.codes)
        and _reported_groups_match(review.reaction_levels, ec.get("sources"))
    )


def _reported_groups_match(
    reaction_levels: tuple[tuple[int, ...], ...], sources: object
) -> bool:
    if not isinstance(sources, list):
        return False
    groups = {levels[0] for levels in reaction_levels}
    return all(set(source["groups"]).issubset(groups) for source in sources)


def _reviewed_enzyme_decision(
    review: SubclassReview, status: str, ec: Mapping[str, object]
) -> _Decision | None:
    if not review.reaction_levels:
        if status in {"unassigned", "insufficient_evidence"}:
            return _Decision(
                review.label, "role", "reviewed_component_role", review.references
            )
    elif status in {"multiple_groups", "conflicting_sources"} and _same_reported_form(
        review, ec
    ):
        return _Decision(
            review.label, "catalytic", "reviewed_component_reactions", review.references
        )
    return None


def _enzyme_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision:
    ec = _object(row.get("ec_evidence"))
    status = str(row["ec_assignment_status"])
    if (review := scoped_subclass_review(row, evidence, ENZYME_REVIEWS)) and (
        decision := _reviewed_enzyme_decision(review, status, ec)
    ):
        return decision
    groups = json.loads(str(row["ec_top_level_categories"]))
    label, _, reason = select_effective_enzyme_subclass(
        status, groups, verified_multifunctional=False
    )
    if label is not None:
        return _Decision(label, "catalytic", reason)
    if activity := reviewed_activity(row, evidence, ec):
        return _Decision(
            activity.label, "catalytic", "reviewed_proteolysis_v1", activity.references
        )
    return _Decision(_UNRESOLVED["Enzyme"], "unresolved", reason)


def _transporter_branch(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision | None:
    working = row.get("target_working_subclass")
    if not isinstance(working, str) or working not in _TRANSPORTER_GROUPS:
        return None
    if evidence.get("reason") != "reviewed_transporter_branch":
        return None
    role = scoped_subclass_review(row, evidence, TRANSPORTER_ROLE_REVIEWS)
    references, component_role = (role.references, role.label) if role else ((), None)
    return _Decision(
        working,
        "family",
        "reviewed_transporter_branch",
        references,
        transporter_subgroup(row.get("iuphar_family_paths"), working),
        component_role,
    )


def _other_transporter(row: Mapping[str, object]) -> _Decision:
    if row.get("target_working_subclass") == _OTHER_TRANSPORTER:
        return _Decision(_OTHER_TRANSPORTER, "family", "other_transporter_branch")
    return _Decision(
        _UNRESOLVED["Transporter"], "unresolved", "other_transporter_branch"
    )


def _transporter_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision:
    if branch := _transporter_branch(row, evidence):
        return branch
    if review := verified_transporter_review(row, evidence):
        return _Decision(
            review.label,
            "family",
            "reviewed_component_family",
            review.references,
            review.subgroup,
        )
    if evidence.get("reason") == "other_transporter_branch":
        return _other_transporter(row)
    return _Decision(_UNRESOLVED["Transporter"], "unresolved", str(evidence["reason"]))


def _ion_channel_decision(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision:
    if review := verified_ion_channel_review(row, evidence):
        return _Decision(
            review.label,
            "family",
            "reviewed_component_family",
            review.references,
            review.subgroup,
            "pore-forming alpha subunit",
        )
    return _Decision(
        _UNRESOLVED[_ION_CHANNEL], "unresolved", str(evidence["reason"])
    )


def _select_effective_subclass(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision:
    parent = row.get("effective_class")
    if parent == "Enzyme":
        return _enzyme_decision(row, evidence)
    if parent == "Transporter":
        return _transporter_decision(row, evidence)
    if parent == _ION_CHANNEL:
        return _ion_channel_decision(row, evidence)
    return _Decision(NUCLEAR_RECEPTOR_SUBCLASS, "family", str(evidence["reason"]))


def _candidate_family_decision(
    row: Mapping[str, object], working: Mapping[str, object]
) -> V4Subclass | None:
    if row.get("effective_class") not in {"Enzyme", "Transporter"}:
        return None
    scope = (row_accessions(row), row_component_id(row))
    if scope != ([working.get("accession")], working.get("component_id")):
        return None
    return family_subclass(scoped_family_subclasses(row, working))


def _enzyme_review_prevents_override(base: _Decision) -> bool:
    return base.kind == "role" or (
        base.reason == "reviewed_component_reactions"
        and base.label == MULTIFUNCTIONAL_ENZYME_SUBCLASS
    )


def _new_subclass_decision(
    row: Mapping[str, object], working: Mapping[str, object], base: _Decision
) -> V4Subclass | None:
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


def _projection_markers(projection_version: str) -> dict[str, str | None]:
    output: dict[str, str | None] = {EFFECTIVE_SUBCLASS_MARKER: projection_version}
    if projection_version == EFFECTIVE_SUBCLASS_V4_VERSION:
        output[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD] = EFFECTIVE_SUBCLASS_V4_POLICY_SHA256
    elif projection_version != EFFECTIVE_SUBCLASS_VERSION:
        raise ValueError("unsupported effective subclass projection")
    return output


def _decision_evidence(
    row: Mapping[str, object], working: Mapping[str, object], *, v4: bool
) -> tuple[str, str | None, dict[str, object]]:
    decision = _select_effective_subclass(row, working)
    effective: dict[str, object] = {
        "label": decision.label,
        "kind": decision.kind,
        "reason": decision.reason,
        "references": list(decision.references),
        "component_role": decision.component_role,
        "subgroup": decision.subgroup,
    }
    if v4 and (new := _new_subclass_decision(row, working, decision)):
        subgroup = transporter_subgroup(row.get("iuphar_family_paths"), new.label)
        effective.update(
            label=new.label, kind=new.kind, reason=new.reason, subgroup=subgroup
        )
        effective["subclass_evidence"] = new.evidence
        return new.label, subgroup, effective
    return decision.label, decision.subgroup, effective


def project_effective_subclass(
    row: Mapping[str, object], *, projection_version: str = EFFECTIVE_SUBCLASS_VERSION
) -> dict[str, str | None]:
    """Keep provenance and the working decision alongside one effective label."""
    output = _projection_markers(projection_version)
    if not projects_effective_subclass(row):
        if projection_version == EFFECTIVE_SUBCLASS_VERSION:
            output.update(families.project_other_family(row))
        return output
    evidence = _object(row.get("target_subclass_evidence"))
    label, subgroup, effective = _decision_evidence(
        row, evidence, v4=projection_version == EFFECTIVE_SUBCLASS_V4_VERSION
    )
    evidence["effective_subclass"] = effective
    output.update(
        effective_subclasses=serialize_json_canonical([label]),
        target_subclass_evidence=serialize_json_canonical(evidence),
    )
    status = row.get("target_subclass_status")
    if row.get("effective_class") == "Transporter" and status in _SUBGROUP_STATUSES:
        output["target_subgroup"] = subgroup
    return output


def valid_effective_subclasses(
    row: Mapping[str, object],
    *,
    projection_version: str = EFFECTIVE_SUBCLASS_VERSION,
    accepted: Mapping[str, str | None] | None = None,
) -> bool:
    """Reproduce the projected decision before accepting a persisted row."""
    try:
        if not valid_subclass_decision(row, accepted=accepted):
            return False
        expected = project_effective_subclass(
            row, projection_version=projection_version
        )
        if "effective_subclasses" not in expected and families.orphaned_decision(row):
            return False
        return matches_effective_projection(row, expected)
    except (KeyError, ValueError, TypeError):
        return False
