"""Versioned EC decision for the effective subclass of an Enzyme."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)
from iuphar_target_class.enzyme_subclasses import (
    UMPS_FORM_REVIEW,
    enzyme_working_subclass,
    verified_multifunctional_form,
)
from iuphar_target_class.reviewed_enzyme_evidence import ReviewedEnzymeEvidence

_REFUSALS = {
    "out_of_scope": ("out_of_scope", "unsupported_entity"),
    "unassigned": ("unassigned", "no_bound_ec"),
    "insufficient_evidence": ("unassigned", "no_bound_ec"),
    "conflicting_sources": ("conflicting", "ec_source_conflict"),
    "conflicting_activity_name": ("conflicting", "ec_activity_conflict"),
    "multiple_groups": ("unassigned", "unverified_multifunctional_form"),
}


def _decision(
    business: Mapping[str, object],
    proof: ReviewedEnzymeEvidence,
    status: str,
    groups: list[int],
) -> tuple[str | None, str, str]:
    if status == "multiple_groups" and verified_multifunctional_form(business, proof):
        return "Multifunctional", "local", "same_protein_reviewed_form"
    if status == "single_group":
        label = enzyme_working_subclass("Enzyme", status, groups, business)
        if label is None:
            raise ValueError("single_group EC requires one recognized category")
        return label, "local", "confirmed_ec_group"
    subclass_status, reason = _REFUSALS[status]
    return None, subclass_status, reason


def effective_enzyme_projection(
    business: Mapping[str, object],
    parent_class: str | None,
    fields: Mapping[str, str | None],
    proof: ReviewedEnzymeEvidence,
) -> dict[str, str | None]:
    """Seal a complete EC-derived decision for exactly the Enzyme class."""
    version = ENZYME_SUBCLASS_PROJECTION_VERSION
    output: dict[str, str | None] = {"enzyme_subclass_projection_version": version}
    if parent_class != "Enzyme":
        return output

    raw_groups = fields.get("ec_top_level_categories")
    raw_ec = fields.get("ec_evidence")
    raw_subclass = fields.get("target_subclass_evidence")
    status = fields.get("ec_assignment_status")
    if any(value is None for value in (raw_groups, raw_ec, raw_subclass, status)):
        raise ValueError("effective Enzyme subclass requires a complete EC decision")
    assert raw_groups is not None and raw_ec is not None
    assert raw_subclass is not None and status is not None
    label, subclass_status, reason = _decision(
        business, proof, status, json.loads(raw_groups)
    )
    catalytic = json.loads(raw_ec)
    evidence = json.loads(raw_subclass)
    evidence.update(
        source="BioETL reviewed EC",
        release=evidence.get("release") or "validated_sources_v1",
        reason=reason,
        rule_version=f"enzyme-ec-subclasses-{version}",
        ec_assignment_status=status,
        ec_sources=catalytic["sources"],
    )
    if label == "Multifunctional":
        evidence["form_review"] = {
            **UMPS_FORM_REVIEW,
            "source_hashes": dict(proof.source_hashes),
        }
    elif status == "multiple_groups":
        evidence["form_review_reason"] = (
            "input_does_not_match_reviewed_form"
            if proof.form_verified
            else proof.form_reason
        )
    elif status == "conflicting_activity_name":
        evidence["qualified_name"] = catalytic["qualified_name"]
    output.update(
        effective_subclasses=serialize_json_canonical([label] if label else []),
        target_working_subclass=label,
        target_subgroup=None,
        target_subclass_status=subclass_status,
        target_subclass_evidence=serialize_json_canonical(evidence),
    )
    return output
