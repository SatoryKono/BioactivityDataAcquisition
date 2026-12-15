"""Versioned EC decision for the effective subclass of an Enzyme."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_MULTIFUNCTIONAL_REASON,
    ENZYME_SUBCLASS_PROJECTION_VERSION,
    ENZYME_SUBCLASS_RULE_VERSION,
    allows_ec_mixture,
    select_effective_enzyme_subclass,
)
from iuphar_target_class.enzyme_subclasses import (
    UMPS_FORM_REVIEW,
    verified_multifunctional_form,
)
from iuphar_target_class.reviewed_enzyme_evidence import ReviewedEnzymeEvidence

from .ec_projection import ec_projection, enzyme_subclass_projection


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
    catalytic = json.loads(raw_ec)
    label, subclass_status, reason = select_effective_enzyme_subclass(
        status,
        json.loads(raw_groups),
        verified_multifunctional=(
            status == "multiple_groups"
            and verified_multifunctional_form(business, proof)
        ),
        allow_ec_mixture=allows_ec_mixture(catalytic),
    )
    evidence = json.loads(raw_subclass)
    evidence.update(
        source="BioETL reviewed EC",
        release=evidence.get("release") or "validated_sources_v1",
        reason=reason,
        rule_version=ENZYME_SUBCLASS_RULE_VERSION,
        ec_assignment_status=status,
        ec_sources=catalytic["sources"],
    )
    if reason == "same_protein_reviewed_form":
        evidence["form_review"] = {
            **UMPS_FORM_REVIEW,
            "source_hashes": dict(proof.source_hashes),
        }
    elif status == "multiple_groups" and reason != EC_MULTIFUNCTIONAL_REASON:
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


def add_enzyme_fields(
    business: Mapping[str, object],
    parent_class: str | None,
    fields: dict[str, str | None],
    *,
    allow_preliminary: bool,
    proof: ReviewedEnzymeEvidence | None,
    component_identity_only: bool = False,
) -> None:
    """Attach the EC evidence and the version-appropriate Enzyme projection."""
    fields.update(
        ec_projection(
            business,
            allow_preliminary=allow_preliminary,
            component_identity_only=component_identity_only,
        )
    )
    projection = (
        effective_enzyme_projection(business, parent_class, fields, proof)
        if proof is not None
        else enzyme_subclass_projection(business, parent_class, fields)
    )
    fields.update(projection)
