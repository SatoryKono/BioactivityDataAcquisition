"""Evidence-based research selection for the frozen Gold v21 unresolved rows."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypedDict

from .gold_cohort_catalog import (
    GEF,
    GENE_FAMILIES,
    GO_FAMILIES,
    RNA_FAMILIES,
    SPECIFIC_FAMILIES,
    Rule,
)

_CATALYTIC = re.compile(
    r"(?:ase activity|atp hydrolysis activity|catalytic activity)(?:$|,)"
)
_SPECIALIZED = re.compile(
    r"\b(?:[\w-]*(?:ase|peptidase)|(?:[a-z-]+ )*catalytic|"
    r"(?:[a-z-]+ )*transmembrane transporter|(?:[a-z-]+ )*channel|"
    r"(?:[a-z-]+ )*(?:signaling |signalling |nuclear )receptor) activity$"
)
_EC = re.compile(r"\b[1-7]\.[\d-]+\.")


class RuleMatch(TypedDict):
    rule_id: str
    proposed_class: str
    evidence: dict[str, object]


@dataclass(frozen=True)
class _Features:
    name: str
    genes: frozenset[str]
    functions: tuple[tuple[str, str], ...]
    components: frozenset[str]


def _hit(rule: Rule, features: _Features) -> RuleMatch | None:
    name = features.name.casefold()
    match = (re.match if rule.prefix else re.fullmatch)(rule.name, name)
    if not match:
        return None
    evidence: dict[str, object] = {"pref_name": features.name}
    if rule.gene:
        # Name capture groups in the SLC/TRP/Rho/GEF/RBP rules bind the member.
        gene_pattern = rule.gene.format("", *(part.upper() for part in match.groups()))
        genes = sorted(
            symbol for symbol in features.genes if re.fullmatch(gene_pattern, symbol)
        )
        if not genes:
            return None
        evidence["gene_symbols"] = genes
    if rule.go_ids or rule.go_labels:
        go = sorted(
            (identifier, label)
            for identifier, label in features.functions
            if identifier in rule.go_ids
            or (rule.go_labels and re.search(rule.go_labels, label.casefold()))
        )
        if not go:
            return None
        evidence["go_functions"] = [list(pair) for pair in go]
    if rule.components:
        components = sorted(features.components.intersection(rule.components))
        if not components:
            return None
        evidence["go_components"] = components
    return {
        "rule_id": rule.rule_id,
        "proposed_class": rule.proposed_class,
        "evidence": evidence,
    }


def _go_family_eligible(name: str) -> bool:
    if re.search(r"\b(?:helicase|kinase|receptor)\b", name):
        return False
    excluded_suffix = name.endswith(
        (" us3", " ms29", "factor 5b", "factor 3 subunit f", "protein 1")
    )
    return not (
        excluded_suffix
        and any(token in name for token in ("ribosom", "translation", "morphogenetic"))
    )


def _go_exception(rule: Rule, name: str) -> bool:
    if rule.rule_id == "GO:Init":
        return "subunit gamma" in name or "subunit epsilon" in name
    if rule.rule_id == "GO:RNA":
        return "protein-interacting" in name
    return rule.rule_id == "GO:Ligand" and bool(
        re.search(r"fibroblast growth factor (?:11|12|13|14)$", name)
    )


def match_rules(row: Mapping[str, Any]) -> list[RuleMatch]:
    """Return supported matches in frozen selector order. The first wins.

    Kinesins and annexins are excluded from the proposed research families.
    An identifier alone is never examined. This function has no dependency on
    provider data, the pinned registry or the enrichment pipeline.
    """
    if row.get("target_type") != "SINGLE PROTEIN" or not row.get("pref_name"):
        return []
    features = _Features(
        row["pref_name"],
        frozenset(g.upper() for g in (row.get("gene_symbols") or [])),
        tuple((i, t) for i, t in (row.get("go_functions") or []) if i and t),
        frozenset(row.get("go_components") or []),
    )
    name = features.name.casefold()
    labels = [label.casefold() for _, label in features.functions]
    catalytic = any(_CATALYTIC.search(label) for label in labels)
    rules: list[Rule] = []
    if not catalytic and _go_family_eligible(name):
        rules.extend(rule for rule in GO_FAMILIES if not _go_exception(rule, name))
    rules.extend(SPECIFIC_FAMILIES)
    if not any(_SPECIALIZED.search(label) for label in labels) and not _EC.search(
        row.get("target_ec_numbers") or ""
    ):
        rules.extend(GENE_FAMILIES)
    rules.append(GEF)
    if not catalytic:
        rules.extend(RNA_FAMILIES)
    return [hit for rule in rules if (hit := _hit(rule, features)) is not None]
