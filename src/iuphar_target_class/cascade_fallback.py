"""Ordered subclass proposals. Target evidence is kept separate from joined data."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256

from bioetl.domain.normalization.target_candidate_policy import (
    CandidatePolicy,
    SubclassProposal,
    select_working_subclass,
)
from iuphar_target_class.cascade_catalog import CATALOG_SHA256, Catalog, Hit, Row

_KEY = "target_component_synonyms"


def _terms(value: object) -> tuple[str, ...]:
    if not isinstance(value, str):
        return ()
    return tuple(t.strip() for t in value.split("|") if t.strip())


def _array(value: object) -> list[object]:
    if not value:
        return []
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, list) else [value]


def _tokens(row: Row, kind: str) -> set[str]:
    items = [
        r.get("component_synonym")
        for r in _array(row.get(_KEY))
        if isinstance(r, dict) and r.get("syn_type") == kind
    ]
    if kind == "UNIPROT":
        items.extend((row.get("pref_name"), *_array(row.get("component_descriptions"))))
    else:
        items.extend(_terms(row.get("target_gene_synonyms")))
    words = {value.strip().casefold() for value in items if isinstance(value, str)}
    return words - {"", "unknown", "none", "null"}


def _codes(value: object) -> Iterable[str]:
    if isinstance(value, list):
        for node in value:
            yield from _codes(node)
    if isinstance(value, dict):
        for item in value.get("ecNumbers", []):
            if isinstance(item, dict) and isinstance(item.get("value"), str):
                yield item["value"]
        for child in value.values():
            yield from _codes(child)


@dataclass(frozen=True, slots=True)
class Protein:
    """Joined facts bound to a single UniProt primary accession."""

    accession: str
    ec: tuple[str, ...]
    go: tuple[str, ...]
    family: tuple[str, ...]
    keywords: frozenset[str]
    domains: frozenset[str]

    @classmethod
    def from_entry(cls, entry: Row) -> Protein:
        accession = entry.get("primaryAccession")
        if not isinstance(accession, str) or not accession:
            raise ValueError("Missing UniProt accession")
        codes = set(_codes(entry.get("proteinDescription")))
        family: list[str] = []
        for note in _array(entry.get("comments")):
            if not isinstance(note, dict):
                continue
            if note.get("commentType") == "SIMILARITY":
                family.extend(
                    t["value"].casefold()
                    for t in note.get("texts", [])
                    if isinstance(t.get("value"), str)
                )
            if note.get("commentType") == "CATALYTIC ACTIVITY":
                code = note.get("reaction", {}).get("ecNumber")
                if isinstance(code, str):
                    codes.add(code)
        refs = [
            r
            for r in _array(entry.get("uniProtKBCrossReferences"))
            if isinstance(r, dict)
        ]
        domains = frozenset(
            str(r["id"]) for r in refs if r.get("database") in {"InterPro", "Pfam"}
        )
        go = tuple(
            sorted(
                str(r["id"])
                for r in refs
                if r.get("database") == "GO" and _function_ref(r)
            )
        )
        keys = frozenset(
            str(t["name"])
            for t in _array(entry.get("keywords"))
            if isinstance(t, dict) and "name" in t
        )
        return cls(
            accession, tuple(sorted(codes)), go, tuple(sorted(family)), keys, domains
        )


def _function_ref(ref: Row) -> bool:
    return any(
        isinstance(p, dict)
        and p.get("key") == "GoTerm"
        and str(p.get("value")).startswith("F:")
        for p in _array(ref.get("properties"))
    )


def _family(catalog: Catalog, parent: str, entry: Protein) -> Hit | None:
    for term, label in catalog.rules["family"]:
        if catalog.parents.get(label) == parent and any(
            term in phrase for phrase in entry.family
        ):
            return Hit(label, 4, "family|" + term)
    for term, label in catalog.rules["keyword"]:
        if term in entry.keywords and catalog.parents.get(label) == parent:
            return Hit(label, 4, "keyword|" + term)
    return None


def _domain(catalog: Catalog, parent: str, entry: Protein) -> Hit | None:
    for term, label in catalog.rules["domain"]:
        if term in entry.domains and catalog.parents.get(label) == parent:
            return Hit(label, 6, term)
    return None


def _hits(catalog: Catalog, row: Row, entry: Protein | None) -> Iterable[Hit | None]:
    key = str(row["target_id"])
    parent = str(row["effective_class"])
    yield catalog.transfer(key, parent, _tokens(row, "UNIPROT"), 1)
    codes = _terms(row.get("target_ec_numbers"))
    if parent == "Enzyme":
        yield catalog.enzyme((*codes, *(entry.ec if entry else ())))
    terms = tuple(
        t if t.startswith("GO:") else t.casefold()
        for t in _terms(row.get("target_xref_go_function"))
    )
    yield catalog.function(parent, (*terms, *(entry.go if entry else ())))
    if entry:
        yield _family(catalog, parent, entry)
    yield catalog.transfer(key, parent, _tokens(row, "GENE_SYMBOL"), 5)
    if entry:
        yield _domain(catalog, parent, entry)


def evidence_digest(row: Row, hit: Hit) -> str:
    """Tie the origin to the target, component, parent, rule and catalog version."""
    anchor = [
        row[k]
        for k in (
            "target_id",
            "primary_component_id",
            "taxonomy_id",
            "component_accessions",
            "effective_class",
        )
    ]
    facts = json.dumps([CATALOG_SHA256, anchor, hit], separators=(",", ":"))
    return sha256(facts.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Resolver:
    """Evaluate one row using immutable data. A held source must have separate clearance."""

    catalog: Catalog
    policy: CandidatePolicy

    def resolve(
        self,
        row: Row,
        *,
        composite: bool,
        protein: Protein | None = None,
        blocked: frozenset[str] = frozenset(),
        independent: frozenset[str] = frozenset(),
    ) -> Hit | None:
        parent = str(row.get("effective_class"))
        if parent not in self.policy.modes:
            return None
        if (
            row.get("target_subclass_status") != "unassigned"
            or row.get("target_working_subclass") is not None
        ):
            return None
        if row.get("target_type") != "SINGLE PROTEIN" or not row.get(
            "primary_component_id"
        ):
            return None
        accessions = _array(row.get("component_accessions"))
        if len(accessions) != 1 or not accessions[0]:
            return None
        entry = protein if composite else None
        if entry and accessions != [entry.accession]:
            return None
        direct = self._resolve_direct(row, entry, composite, blocked, independent)
        if direct is not None:
            return direct
        label, _ = select_working_subclass(
            self.policy, parent, (), composite=composite, blocked_evidence=blocked
        )
        return Hit(label, 7, "frozen_parent_mode") if label else None

    def _resolve_direct(
        self,
        row: Row,
        entry: Protein | None,
        composite: bool,
        blocked: frozenset[str],
        independent: frozenset[str],
    ) -> Hit | None:
        parent = str(row["effective_class"])
        for hit in _hits(self.catalog, row, entry):
            if hit is None or self.catalog.parents.get(hit.label) != parent:
                continue
            digest = evidence_digest(row, hit)
            if blocked and (digest in blocked or digest not in independent):
                continue
            proposal = SubclassProposal("cascade", hit.label, digest, "APPLY", hit.step)
            label, reason = select_working_subclass(
                self.policy,
                parent,
                [proposal],
                composite=composite,
                blocked_evidence=blocked,
            )
            if (label, reason) == (hit.label, f"step_{hit.step}"):
                return hit
        return None
