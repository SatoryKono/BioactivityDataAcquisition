"""Project the independently reconciled catalytic axis for a selected protein."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.types import JsonDict
from iuphar_target_class.bioetl_input import reconciled_target_ec
from iuphar_target_class.primary_component import project_primary_component


def _id(value: object) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return str(value).strip() or None
    return None


def _component(data: Mapping[str, object]) -> Mapping[str, object]:
    value = data.get("target_components")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, Mapping) else {}


def _component_codes(component: Mapping[str, object]) -> list[str]:
    synonyms = component.get("target_component_synonyms")
    if not isinstance(synonyms, (list, tuple)):
        return []
    return sorted(
        {
            entry["component_synonym"]
            for entry in synonyms
            if isinstance(entry, Mapping)
            and entry.get("syn_type") == "EC_NUMBER"
            and isinstance(entry.get("component_synonym"), str)
        }
    )


def prepare_ec_input(business: Mapping[str, object], *, joined: bool) -> JsonDict:
    """Specify the source surface before the kernel selects any matching evidence."""
    taxon = _id(business.get("taxonomy_id"))
    primary = project_primary_component(business, taxon=taxon)
    component = primary.features
    supplied = business.get("target_ec_sources_v1") if joined else None
    sources = supplied if isinstance(supplied, Mapping) else {}
    prior = sources.get("chembl")
    observed = prior if isinstance(prior, Mapping) else {}
    selected = _component(business)
    codes = _component_codes(selected)
    target = _id(business.get("target_id"))
    target_codes = observed.get("raw") if joined else business.get("target_ec_numbers")
    accession = component.accession if component else None
    component_id = (
        component.component_id
        if component
        else _id(business.get("primary_component_id"))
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
    records = {"chembl": chembl}
    uniprot = sources.get("uniprot")
    if isinstance(uniprot, Mapping):
        same_owner = (
            bool(component and target and taxon)
            and uniprot.get("bound") is True
            and _id(uniprot.get("target_id")) == target
            and _id(uniprot.get("primary_component_id")) == component_id
            and _id(uniprot.get("taxonomy_id")) == taxon
            and uniprot.get("accession") == accession
        )
        records["uniprot"] = {**uniprot, "bound": same_owner}
    return {
        **business,
        "target_ec_sources_v1": records,
        "target_catalytic_axis_version": "1.0.0",
        "ec_component_form": selected.get("component_description"),
        "ec_component_codes": codes,
        "ec_target_raw": target_codes,
        "ec_component_reason": primary.reason,
    }


def ec_projection(
    business: Mapping[str, object], *, allow_preliminary: bool = False
) -> dict[str, str]:
    """Store the distinction between reported and independently assignable groups."""
    _, raw = reconciled_target_ec(business, allow_preliminary=allow_preliminary)
    sources = raw["sources"]
    reported = raw["groups"]
    status = raw["status"]
    if not isinstance(reported, list) or not isinstance(status, str):
        raise ValueError("invalid source reconciliation")
    target = _id(business.get("target_id"))
    component = project_primary_component(
        business, taxon=_id(business.get("taxonomy_id"))
    ).features
    if business.get("target_type") != "SINGLE PROTEIN":
        status = "out_of_scope"
    elif component is None or not target:
        status = "insufficient_evidence"
    elif status == "multiple_reported":
        status = "multiple_groups"
    groups = reported if status in {"single_group", "multiple_groups"} else []
    evidence = {
        "version": "1.0.0",
        "status": status,
        "target_id": target,
        "taxon": _id(business.get("taxonomy_id")),
        "entity": _id(business.get("target_type")),
        "accession": component.accession if component else None,
        "component_id": component.component_id
        if component
        else _id(business.get("primary_component_id")),
        "sources": sources,
        "reported_groups": reported,
        "component_form": business.get("ec_component_form"),
        "component_codes": business.get("ec_component_codes"),
        "target_ec_numbers_raw": business.get("ec_target_raw"),
        "reason": business.get("ec_component_reason") if component is None else status,
    }
    return {
        "ec_top_level_categories": serialize_json_canonical(groups),
        "ec_assignment_status": status,
        "ec_evidence": serialize_json_canonical(evidence),
    }
