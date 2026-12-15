"""Source-bound features used by the explicit Gold family policy."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from .identifier_normalization import parse_uniprot_isoform

Aspect = Literal["MF", "CC", "BP"]
# NCBI root, domains, cellular root and viral root provide no organism binding.
_TAXON_ROOTS = frozenset({"1", "2", "2157", "2759", "10239", "131567"})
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
    return normalized if re.fullmatch(r"[1-9]\d*", normalized, re.ASCII) else None


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _parse_go_term(ref: object) -> GoTerm | None:
    if not isinstance(ref, Mapping):
        raise ValueError("invalid_component_xrefs")
    aspect = _ASPECTS.get(_text(ref.get("xref_src_db")).upper().replace("_", ""))
    if aspect is None:
        return None
    go_id = _text(ref.get("xref_id"))
    label = _text(ref.get("xref_name"))
    if not re.fullmatch(r"GO:\d{7}", go_id, re.ASCII) or not label:
        raise ValueError("invalid_component_go_term")
    return GoTerm(go_id, aspect, label)


def _raw_terms(component: Mapping[str, object]) -> tuple[GoTerm, ...]:
    refs = component.get("target_component_xrefs") or []
    if not isinstance(refs, list):
        raise ValueError("invalid_component_xrefs")
    terms: dict[str, GoTerm] = {}
    for ref in refs:
        term = _parse_go_term(ref)
        if term is None:
            continue
        previous = terms.get(term.go_id)
        if previous and (
            previous.aspect != term.aspect
            or previous.term.casefold() != term.term.casefold()
        ):
            raise ValueError("conflicting_component_go_term")
        terms[term.go_id] = min(term, previous) if previous else term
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


def _single_protein_component(
    business: Mapping[str, object], *, allow_frozen_components: bool
) -> Mapping[str, object]:
    if business.get("target_type") != "SINGLE PROTEIN":
        raise ValueError("unsupported_target_type")
    parts = _decode(business.get("target_components"))
    if isinstance(parts, Mapping):
        parts = [parts]
    if allow_frozen_components and isinstance(parts, tuple):
        parts = list(parts)
    if (
        not isinstance(parts, list)
        or len(parts) != 1
        or not isinstance(parts[0], Mapping)
    ):
        raise ValueError("missing_or_ambiguous_component")
    comp = parts[0]
    if (
        comp.get("component_type") != "PROTEIN"
        or comp.get("relationship") != "SINGLE PROTEIN"
    ):
        raise ValueError("unsupported_component_role")
    return comp


def _primary_identity(
    business: Mapping[str, object],
    comp: Mapping[str, object],
) -> tuple[str, str]:
    component_id = _identifier(comp.get("component_id"))
    primary_id = _identifier(business.get("primary_component_id"))
    if not component_id or not primary_id:
        raise ValueError("missing_primary_component_id")
    if component_id != primary_id:
        raise ValueError("primary_component_id_mismatch")
    accession = _text(comp.get("accession"))
    accessions = business.get("component_accessions")
    if isinstance(accessions, str):
        accessions = (
            _decode(accessions) if accessions.lstrip().startswith("[") else [accessions]
        )
    if not accession or not accessions:
        raise ValueError("missing_primary_component_accession")
    if not isinstance(accessions, (list, tuple)) or list(accessions) != [accession]:
        raise ValueError("primary_component_accession_mismatch")
    return component_id, accession


def _bound_taxon(
    business: Mapping[str, object], comp: Mapping[str, object], taxon: str | None
) -> tuple[str, str]:
    if not taxon or business.get("taxonomy_id") is None:
        raise ValueError("missing_target_taxon")
    if _identifier(business.get("taxonomy_id")) != taxon:
        raise ValueError("target_taxon_mismatch")
    taxon_keys = [key for key in ("tax_id", "taxonomy_id") if comp.get(key) is not None]
    if any(_identifier(comp[key]) != taxon for key in taxon_keys):
        raise ValueError("component_taxon_mismatch")
    return taxon, "component" if taxon_keys else "single_protein_target"


def primary_component_form(business: Mapping[str, object]) -> str | None:
    raw = business.get("target_components")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if isinstance(raw, list) and len(raw) == 1:
        raw = raw[0]
    if not isinstance(raw, Mapping):
        return None
    form = raw.get("component_description")
    return form if isinstance(form, str) else None


def project_primary_component(
    business: Mapping[str, object],
    *,
    taxon: str | None,
    include_annotations: bool = True,
) -> PrimaryComponentProjection:
    """Bind one ChEMBL protein; gene symbols and GO terms serve family decisions."""
    try:
        component = _single_protein_component(
            business, allow_frozen_components=not include_annotations
        )
        key, accession = _primary_identity(business, component)
        if not include_annotations and not parse_uniprot_isoform(accession).valid:
            raise ValueError("invalid_primary_component_accession")
        bound_taxon, source = _bound_taxon(business, component, taxon)
        if not include_annotations and (
            bound_taxon in _TAXON_ROOTS or business.get("species_group_flag") is True
        ):
            raise ValueError("target_taxon_not_specific")
        features = PrimaryComponentFeatures(
            key,
            accession,
            bound_taxon,
            source,
            _gene_symbol(component) if include_annotations else None,
            _raw_terms(component) if include_annotations else (),
        )
    except ValueError as exc:
        return PrimaryComponentProjection(None, str(exc))
    return PrimaryComponentProjection(features)
