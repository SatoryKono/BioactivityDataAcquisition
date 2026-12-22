"""Project the independently reconciled catalytic axis for a selected protein."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
    allows_ec_mixture,
    select_effective_enzyme_subclass,
)
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.adapters.iuphar._ec_source import (
    source_component,
    source_component_codes,
    source_id,
)
from iuphar_target_class.bioetl_input import reconciled_target_ec
from iuphar_target_class.effective_policy import activity_name_objection
from iuphar_target_class.enzyme_subclasses import (
    ENZYME_SUBCLASS_RULE,
    UMPS_FORM_REVIEW,
    enzyme_working_subclass,
)
from iuphar_target_class.primary_component import project_primary_component


def _bind_uniprot(
    records: dict[str, object],
    uniprot: object,
    scope: Mapping[str, object],
    *,
    accession: str | None,
    has_component: bool,
) -> None:
    if not isinstance(uniprot, Mapping):
        return
    observed = {
        **uniprot,
        "taxonomy_id": normalize_target_taxon_id(uniprot.get("taxonomy_id")),
    }
    same_owner = (
        has_component
        and bool(scope["target_id"] and scope["taxonomy_id"])
        and uniprot.get("bound") is True
        and all(
            source_id(observed.get(key)) == expected for key, expected in scope.items()
        )
        and uniprot.get("accession") == accession
    )
    records["uniprot"] = {**observed, "bound": same_owner}


def prepare_ec_input(
    business: Mapping[str, object],
    *,
    joined: bool,
    component_identity_only: bool = False,
) -> JsonDict:
    """Specify the source surface before the kernel selects any matching evidence."""
    taxon = normalize_target_taxon_id(business.get("taxonomy_id"))
    business = {**business, "taxonomy_id": taxon}
    primary = project_primary_component(
        business, taxon=taxon, include_annotations=not component_identity_only
    )
    component = primary.features
    supplied = business.get("target_ec_sources_v1") if joined else None
    sources = supplied if isinstance(supplied, Mapping) else {}
    prior = sources.get("chembl")
    observed = prior if isinstance(prior, Mapping) else {}
    selected = source_component(business)
    codes = source_component_codes(selected)
    target = source_id(business.get("target_id"))
    target_codes = observed.get("raw") if joined else business.get("target_ec_numbers")
    accession = component.accession if component else None
    component_id = (
        component.component_id
        if component
        else source_id(business.get("primary_component_id"))
    )
    scope = {
        "target_id": target,
        "taxonomy_id": taxon,
        "primary_component_id": component_id,
    }
    chembl = {
        **observed,
        **scope,
        "accession": accession,
        "bound": bool(component and target),
        "raw": codes if codes else target_codes,
        "column": "target_components.target_component_synonyms.EC_NUMBER"
        if codes
        else "target_ec_numbers",
        "source_hash": observed.get("source_hash") or business.get("content_hash"),
    }
    records: dict[str, object] = {"chembl": chembl}
    _bind_uniprot(
        records,
        sources.get("uniprot"),
        scope,
        accession=accession,
        has_component=bool(component),
    )
    return {
        **business,
        "target_ec_sources_v1": records,
        "target_catalytic_axis_version": "1.0.0",
        "ec_component_form": selected.get("component_description"),
        "ec_component_codes": codes,
        "ec_component_sequence": selected.get("sequence"),
        "ec_target_raw": target_codes,
        "ec_component_reason": primary.reason,
    }


def ec_projection(
    business: Mapping[str, object],
    *,
    allow_preliminary: bool = False,
    component_identity_only: bool = False,
) -> dict[str, str]:
    """Store the distinction between reported and independently assignable groups."""
    _, raw = reconciled_target_ec(business, allow_preliminary=allow_preliminary)
    sources = raw["sources"]
    reported = raw["groups"]
    status = raw["status"]
    if not isinstance(reported, list) or not isinstance(status, str):
        raise ValueError("invalid source reconciliation")
    target = source_id(business.get("target_id"))
    component = project_primary_component(
        business,
        taxon=source_id(business.get("taxonomy_id")),
        include_annotations=not component_identity_only,
    ).features
    if business.get("target_type") != "SINGLE PROTEIN":
        status = "out_of_scope"
    elif component is None or not target:
        status = "insufficient_evidence"
    elif status == "multiple_reported":
        status = "multiple_groups"
    objection = activity_name_objection(business, reported)
    if objection and status in {"single_group", "multiple_groups"}:
        status = "conflicting_activity_name"
    groups = reported if status in {"single_group", "multiple_groups"} else []
    evidence = {
        "version": "1.0.0",
        "status": status,
        "target_id": target,
        "taxon": source_id(business.get("taxonomy_id")),
        "entity": source_id(business.get("target_type")),
        "accession": component.accession if component else None,
        "component_id": component.component_id
        if component
        else source_id(business.get("primary_component_id")),
        "sources": sources,
        "reported_groups": reported,
        "component_form": business.get("ec_component_form"),
        "component_codes": business.get("ec_component_codes"),
        "target_ec_numbers_raw": business.get("ec_target_raw"),
        "reason": business.get("ec_component_reason") if component is None else status,
        **objection,
    }
    return {
        "ec_top_level_categories": serialize_json_canonical(groups),
        "ec_assignment_status": status,
        "ec_evidence": serialize_json_canonical(evidence),
    }


def _bound_enzyme_scope(
    business: Mapping[str, object], catalytic: JsonDict, evidence: JsonDict
) -> tuple[str, str]:
    """Recover only primary identity, never a gene, from the untouched input."""
    taxon = source_id(business.get("taxonomy_id"))
    primary = project_primary_component(business, taxon=taxon)
    component = project_primary_component(
        business, taxon=taxon, include_annotations=False
    ).features
    if component is None or primary.reason != "ambiguous_component_gene_symbol":
        raise ValueError("EC replay lacks an unambiguous primary component")
    identity = {
        "target_id": source_id(business.get("target_id")),
        "taxon": component.taxon,
        "entity": "SINGLE PROTEIN",
    }
    if not identity["target_id"] or any(
        catalytic.get(k) != v or evidence.get(k) != v for k, v in identity.items()
    ):
        raise ValueError("EC replay target scope mismatch")
    if (component.component_id, component.accession) != (
        catalytic.get("component_id"),
        catalytic.get("accession"),
    ):
        raise ValueError("EC replay component scope mismatch")
    return component.component_id, component.accession


def enzyme_subclass_projection(
    business: Mapping[str, object],
    parent_class: str | None,
    projection: Mapping[str, str | None],
    *,
    verify_ec_identity: bool = False,
) -> dict[str, str | None]:
    """Attach a working category and retain both independent sources of evidence."""
    raw_groups = projection.get("ec_top_level_categories")
    source_evidence = projection.get("ec_evidence")
    base = projection.get("target_subclass_evidence")
    if not raw_groups or not source_evidence or not base:
        return {}
    status = projection.get("ec_assignment_status")
    if parent_class == "Enzyme" and status == "conflicting_activity_name":
        catalytic = json.loads(source_evidence)
        evidence = json.loads(base)
        evidence.update(
            source="BioETL reviewed EC",
            reason=catalytic["reason"],
            qualified_name=catalytic["qualified_name"],
            ec_sources=catalytic["sources"],
            rule_version=ENZYME_SUBCLASS_RULE,
        )
        return {
            "target_working_subclass": None,
            "target_subgroup": None,
            "target_subclass_status": "conflicting",
            "target_subclass_evidence": serialize_json_canonical(evidence),
        }
    groups = json.loads(raw_groups)
    catalytic = json.loads(source_evidence)
    label = enzyme_working_subclass(parent_class, status, groups, business)
    reason = (
        "same_protein_reviewed_form"
        if label == MULTIFUNCTIONAL_ENZYME_SUBCLASS
        else "confirmed_ec_group"
    )
    if label is None and parent_class == "Enzyme" and status == "multiple_groups":
        label, _, reason = select_effective_enzyme_subclass(
            status,
            groups,
            verified_multifunctional=False,
            allow_ec_mixture=allows_ec_mixture(catalytic),
        )
    if label is None:
        return {}
    evidence = json.loads(base)
    if (
        verify_ec_identity
        and parent_class == "Enzyme"
        and status == "single_group"
        and evidence.get("component_id") is None
        and evidence.get("accession") is None
    ):
        evidence["component_id"], evidence["accession"] = _bound_enzyme_scope(
            business, catalytic, evidence
        )
    evidence.update(
        source="BioETL reviewed EC",
        release=evidence.get("release") or "validated_sources_v1",
        reason=reason,
        rule_version=ENZYME_SUBCLASS_RULE,
        ec_assignment_status=status,
        ec_sources=catalytic["sources"],
    )
    if reason == "same_protein_reviewed_form":
        evidence["form_review"] = UMPS_FORM_REVIEW
    return {
        "target_working_subclass": label,
        "target_subclass_status": "local",
        "target_subclass_evidence": serialize_json_canonical(evidence),
    }
