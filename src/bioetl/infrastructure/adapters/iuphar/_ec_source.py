"""Normalize ChEMBL catalytic source identifiers and component values."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.types import JsonDict
from iuphar_target_class.primary_component import project_primary_component


def source_id(value: object) -> str | None:
    """Normalize a text or integral source identifier, excluding booleans."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return str(value).strip() or None
    return None


def source_component(data: Mapping[str, object]) -> Mapping[str, object]:
    """Return the single source component when its structure is unambiguous."""
    value = data.get("target_components")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, Mapping) else {}


def source_component_codes(component: Mapping[str, object]) -> list[str]:
    """Return distinct EC-number synonyms in a stable order."""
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


def bind_enzyme_scope_for_replay(
    business: Mapping[str, object],
    catalytic: JsonDict,
    evidence: JsonDict,
    *,
    parent_class: str | None,
    status: str | None,
) -> None:
    """Bind a missing component key on an independently verified EC replay."""
    if (
        parent_class == "Enzyme"
        and status == "single_group"
        and evidence.get("component_id") is None
        and evidence.get("accession") is None
    ):
        evidence["component_id"], evidence["accession"] = _bound_enzyme_scope(
            business, catalytic, evidence
        )
