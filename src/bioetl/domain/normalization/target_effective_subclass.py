"""Project effective target classes and validate their scoped subclass decisions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple

from bioetl.domain.normalization._reference_id_support import _parse_json_array
from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
    select_effective_enzyme_subclass,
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
    TRANSPORTER_REVIEWS,
    TRANSPORTER_ROLE_REVIEWS,
    SubclassReview,
)

EFFECTIVE_SUBCLASS_VERSION = "1.1.0"
EFFECTIVE_SUBCLASS_MARKER = "effective_subclass_projection_version"
_UNRESOLVED = {
    "Enzyme": "Unresolved enzyme subclass",
    "Transporter": "Unresolved transporter subclass",
}
_TRANSPORTER_GROUPS = frozenset(
    {"ABC", "SLC", "P-type ATPases", "F-type ATPases", "V-type ATPases"}
)
_OTHER_TRANSPORTER = "Other Transporter"
EFFECTIVE_SUBCLASS_LABELS = {
    "Enzyme": frozenset(EC_ENZYME_SUBCLASS_LABELS)
    | {review.label for review in ENZYME_REVIEWS.values()}
    | {_UNRESOLVED["Enzyme"]},
    "Transporter": _TRANSPORTER_GROUPS
    | {_OTHER_TRANSPORTER, _UNRESOLVED["Transporter"]},
}
# Reviewed GtoPdb 2026.3.1 family IDs, including narrower subfamilies.
_TRANSPORTER_SUBGROUPS = {
    "ABC": {"152": "ABCB", "153": "ABCC"},
    "SLC": {
        "176": "SLC6",
        "177": "SLC6",
        "180": "SLC8",
        "181": "SLC9",
        "184": "SLC12",
        "187": "SLC15",
        "189": "SLC17",
        "193": "SLC18",
        "194": "SLC19",
        "204": "SLC25",
        "206": "SLC25",
        "216": "SLC29",
        "1017": "SLC65",
    },
    "P-type ATPases": {
        "158": "Na+/K+-ATPase family",
        "159": "Ca2+-ATPase family",
        "160": "H+/K+-ATPase family",
    },
}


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


def _decode_accessions(value: object) -> object:
    if isinstance(value, tuple):
        return list(value)
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value) if value.lstrip().startswith("[") else [value]
    except ValueError:
        return None


def _row_accessions(row: Mapping[str, object]) -> object:
    for column in ("chembl.target.component_accessions", "component_accessions"):
        if column in row:
            return _decode_accessions(row[column])
    return [row.get("uniprot_accession")]


def _row_component_id(row: Mapping[str, object]) -> str:
    value = row.get(
        "chembl.target.primary_component_id", row.get("primary_component_id")
    )
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def _review(
    row: Mapping[str, object],
    evidence: Mapping[str, object],
    reviews: Mapping[str, SubclassReview],
) -> SubclassReview | None:
    review = reviews.get(str(evidence.get("target_id")))
    if review is None or evidence.get("entity") != "SINGLE PROTEIN":
        return None
    scope = (
        evidence.get("accession"),
        evidence.get("component_id"),
        evidence.get("taxon"),
    )
    row_component = (_row_accessions(row), _row_component_id(row))
    if scope == review[:3] and row_component == (
        [review.accession],
        review.component_id,
    ):
        return review
    return None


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
    if (review := _review(row, evidence, ENZYME_REVIEWS)) and (
        decision := _reviewed_enzyme_decision(review, status, ec)
    ):
        return decision
    groups = json.loads(str(row["ec_top_level_categories"]))
    label, _, reason = select_effective_enzyme_subclass(
        status, groups, verified_multifunctional=False
    )
    if label is not None:
        return _Decision(label, "catalytic", reason)
    return _Decision(_UNRESOLVED["Enzyme"], "unresolved", reason)


def _transporter_subgroup(value: object, group: str) -> str | None:
    paths = _parse_json_array(value) or ()
    families = _TRANSPORTER_SUBGROUPS.get(group, {})
    approved = {
        families.get(path.get("family_id", ""))
        for path in paths
        if isinstance(path, dict)
    } - {None}
    return next(iter(approved)) if len(approved) == 1 else None


def _transporter_branch(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision | None:
    working = row.get("target_working_subclass")
    if not isinstance(working, str) or working not in _TRANSPORTER_GROUPS:
        return None
    if evidence.get("reason") != "reviewed_transporter_branch":
        return None
    role = _review(row, evidence, TRANSPORTER_ROLE_REVIEWS)
    references, component_role = (role.references, role.label) if role else ((), None)
    return _Decision(
        working,
        "family",
        "reviewed_transporter_branch",
        references,
        _transporter_subgroup(row.get("iuphar_family_paths"), working),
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
    review = _review(row, evidence, TRANSPORTER_REVIEWS)
    if review and evidence.get("reason") in {"source_unavailable", "not_found"}:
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


def _select_effective_subclass(
    row: Mapping[str, object], evidence: Mapping[str, object]
) -> _Decision:
    parent = row.get("effective_class")
    if parent == "Enzyme":
        return _enzyme_decision(row, evidence)
    if parent == "Transporter":
        return _transporter_decision(row, evidence)
    return _Decision(NUCLEAR_RECEPTOR_SUBCLASS, "family", str(evidence["reason"]))


def _new_subclass_decision(
    row: Mapping[str, object], working: Mapping[str, object], base: _Decision
) -> V4Subclass | None:
    if row.get("effective_class") == "Enzyme":
        # A scoped review can establish that two reported EC groups describe
        # one transferred reaction. It can also identify a non-catalytic role.
        if base.kind == "role":
            return None
        if base.reason == "reviewed_component_reactions":
            if base.label == MULTIFUNCTIONAL_ENZYME_SUBCLASS:
                return None
        elif ec := ec_multifunctional(row, working):
            return ec
    if row.get("effective_class") in {"Enzyme", "Transporter"} and (
        _row_accessions(row) == [working.get("accession")]
        and _row_component_id(row) == working.get("component_id")
    ):
        return family_subclass(scoped_family_subclasses(row, working))
    return None


def project_effective_subclass(
    row: Mapping[str, object], *, projection_version: str = EFFECTIVE_SUBCLASS_VERSION
) -> dict[str, str | None]:
    """Keep provenance and the working decision alongside one effective label."""
    output: dict[str, str | None] = {EFFECTIVE_SUBCLASS_MARKER: projection_version}
    v4 = projection_version == EFFECTIVE_SUBCLASS_V4_VERSION
    if v4:
        output[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD] = EFFECTIVE_SUBCLASS_V4_POLICY_SHA256
    elif projection_version != EFFECTIVE_SUBCLASS_VERSION:
        raise ValueError("unsupported effective subclass projection")
    parent = row.get("effective_class")
    if not projects_effective_subclass(row):
        return output
    evidence = _object(row.get("target_subclass_evidence"))
    decision = _select_effective_subclass(row, evidence)
    effective: dict[str, object] = {
        "label": decision.label,
        "kind": decision.kind,
        "reason": decision.reason,
        "references": list(decision.references),
        "component_role": decision.component_role,
        "subgroup": decision.subgroup,
    }
    label = decision.label
    subgroup = decision.subgroup
    if v4 and (new := _new_subclass_decision(row, evidence, decision)):
        label = new.label
        subgroup = _transporter_subgroup(row.get("iuphar_family_paths"), label)
        effective.update(
            label=label, kind=new.kind, reason=new.reason, subgroup=subgroup
        )
        effective["subclass_evidence"] = new.evidence
    evidence["effective_subclass"] = effective
    output.update(
        effective_subclasses=serialize_json_canonical([label]),
        target_subclass_evidence=serialize_json_canonical(evidence),
    )
    if parent == "Transporter" and row.get("target_subclass_status") in (
        "official",
        "local",
        "fallback",
    ):
        output["target_subgroup"] = subgroup
    return output


def valid_effective_subclasses(
    row: Mapping[str, object], *, projection_version: str = EFFECTIVE_SUBCLASS_VERSION
) -> bool:
    """Reproduce the projected decision before accepting a persisted row."""
    try:
        return valid_subclass_decision(row) and matches_effective_projection(
            row, project_effective_subclass(row, projection_version=projection_version)
        )
    except (KeyError, ValueError, TypeError):
        return False
