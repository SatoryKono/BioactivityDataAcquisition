"""Source-bound features used by the explicit Gold family policy."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Aspect = Literal["MF", "CC", "BP"]
_ASPECTS: dict[str, Aspect] = {
    "GOFUNCTION": "MF",
    "GOCOMPONENT": "CC",
    "GOPROCESS": "BP",
}


@dataclass(frozen=True, slots=True, order=True)
class GoTerm:
    go_id: str
    aspect: Aspect
    term: str


@dataclass(frozen=True, slots=True)
class PrimaryComponentFeatures:
    component_id: str
    accession: str
    taxon: str
    taxon_source: str
    gene_symbol: str | None
    go_terms: tuple[GoTerm, ...]


@dataclass(frozen=True, slots=True)
class PrimaryComponentProjection:
    features: PrimaryComponentFeatures | None
    reason: str | None = None


def _decode(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None


def _identifier(value: object) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    normalized = str(value).strip()
    return normalized if re.fullmatch(r"[1-9][0-9]*", normalized) else None


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _raw_terms(component: Mapping[str, object]) -> tuple[GoTerm, ...]:
    refs = component.get("target_component_xrefs") or []
    if not isinstance(refs, list):
        raise ValueError("invalid_component_xrefs")
    terms: dict[str, GoTerm] = {}
    for ref in refs:
        if not isinstance(ref, Mapping):
            raise ValueError("invalid_component_xrefs")
        aspect = _ASPECTS.get(_text(ref.get("xref_src_db")).upper().replace("_", ""))
        if aspect is None:
            continue
        go_id = _text(ref.get("xref_id"))
        label = _text(ref.get("xref_name"))
        if not re.fullmatch(r"GO:[0-9]{7}", go_id) or not label:
            raise ValueError("invalid_component_go_term")
        term = GoTerm(go_id, aspect, label)
        previous = terms.get(go_id)
        if previous and (
            previous.aspect != aspect or previous.term.casefold() != label.casefold()
        ):
            raise ValueError("conflicting_component_go_term")
        terms[go_id] = min(term, previous) if previous else term
    return tuple(sorted(terms.values()))


def _gene_symbol(component: Mapping[str, object]) -> str | None:
    synonyms = component.get("target_component_synonyms") or []
    if not isinstance(synonyms, list) or any(
        not isinstance(item, Mapping) for item in synonyms
    ):
        raise ValueError("invalid_component_synonyms")
    symbols = {
        _text(item.get("component_synonym"))
        for item in synonyms
        if item.get("syn_type") == "GENE_SYMBOL"
        and _text(item.get("component_synonym"))
    }
    if len(symbols) > 1:
        raise ValueError("ambiguous_component_gene_symbol")
    return next(iter(symbols), None)


def project_primary_component(
    business: Mapping[str, object], *, taxon: str | None
) -> PrimaryComponentProjection:
    """Read only one identified primary ChEMBL protein component and its children."""
    if business.get("target_type") != "SINGLE PROTEIN":
        return PrimaryComponentProjection(None, "unsupported_target_type")
    parts = _decode(business.get("target_components"))
    if isinstance(parts, Mapping):
        parts = [parts]
    if (
        not isinstance(parts, list)
        or len(parts) != 1
        or not isinstance(parts[0], Mapping)
    ):
        return PrimaryComponentProjection(None, "missing_or_ambiguous_component")
    comp = parts[0]
    if (
        comp.get("component_type") != "PROTEIN"
        or comp.get("relationship") != "SINGLE PROTEIN"
    ):
        return PrimaryComponentProjection(None, "unsupported_component_role")
    component_id = _identifier(comp.get("component_id"))
    primary_id = _identifier(business.get("primary_component_id"))
    if not component_id or not primary_id:
        return PrimaryComponentProjection(None, "missing_primary_component_id")
    if component_id != primary_id:
        return PrimaryComponentProjection(None, "primary_component_id_mismatch")
    accession = _text(comp.get("accession"))
    accessions = business.get("component_accessions")
    if isinstance(accessions, str):
        accessions = (
            _decode(accessions) if accessions.lstrip().startswith("[") else [accessions]
        )
    if not accession or not accessions:
        return PrimaryComponentProjection(None, "missing_primary_component_accession")
    if not isinstance(accessions, (list, tuple)) or list(accessions) != [accession]:
        return PrimaryComponentProjection(None, "primary_component_accession_mismatch")
    if not taxon or business.get("taxonomy_id") is None:
        return PrimaryComponentProjection(None, "missing_target_taxon")
    if _identifier(business.get("taxonomy_id")) != taxon:
        return PrimaryComponentProjection(None, "target_taxon_mismatch")
    taxon_keys = [key for key in ("tax_id", "taxonomy_id") if comp.get(key) is not None]
    if any(_identifier(comp[key]) != taxon for key in taxon_keys):
        return PrimaryComponentProjection(None, "component_taxon_mismatch")
    try:
        symbol = _gene_symbol(comp)
        terms = _raw_terms(comp)
    except ValueError as exc:
        return PrimaryComponentProjection(None, str(exc))
    return PrimaryComponentProjection(
        PrimaryComponentFeatures(
            component_id,
            accession,
            taxon,
            "component" if taxon_keys else "single_protein_target",
            symbol,
            terms,
        )
    )
