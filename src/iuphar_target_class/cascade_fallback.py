"""Ordered subclass proposals. Target evidence is kept separate from joined data."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id
from bioetl.domain.normalization.target_candidate_policy import (
    CandidatePolicy,
    SubclassProposal,
    select_working_subclass,
)
from bioetl.domain.normalization.target_cascade_contract import (
    CASCADE_TERMINAL_STEP,
    evidence_hash,
)
from bioetl.domain.normalization.target_cascade_contract import (
    COMPOSITE_CASCADE_STEPS as COMPOSITE_DIRECT_STEPS,
)
from bioetl.domain.normalization.target_cascade_contract import (
    STANDALONE_CASCADE_STEPS as STANDALONE_DIRECT_STEPS,
)
from iuphar_target_class.cascade_catalog import Catalog, Hit, Row
from iuphar_target_class.rf005_admitted_rules import (
    rf005_domain,
    rf005_family,
    rf005_function,
    rf005_name,
)

_KEY = "target_component_synonyms"
# AUD-025: standalone chembl_target has no joined UniProt/InterPro facts.
STANDALONE_CASCADE_STEPS = (*sorted(STANDALONE_DIRECT_STEPS), CASCADE_TERMINAL_STEP)
COMPOSITE_CASCADE_STEPS = (*sorted(COMPOSITE_DIRECT_STEPS), CASCADE_TERMINAL_STEP)


def _terms(value: object) -> tuple[str, ...]:
    if isinstance(value, str) and not value.lstrip().startswith("["):
        return tuple(t.strip() for t in value.split("|") if t.strip())
    return tuple(t.strip() for t in _array(value) if isinstance(t, str) and t.strip())


def _array(value: object) -> list[object]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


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
    def from_joined(cls, row: Row) -> Protein | None:
        """Read only independently bound normalized UniProt feature columns."""
        value = row.get("candidate_joined_protein")
        scope = component_scope(row)
        if not isinstance(value, Mapping) or scope is None:
            return None
        digest = value.get("source_hash")
        if (
            value.get("accession") != scope["accession"]
            or value.get("taxonomy_id") != scope["taxon"]
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            return None
        go = {
            str(item["id"])
            for item in _array(value.get("go_terms"))
            if isinstance(item, Mapping)
            and item.get("aspect") == "F"
            and item.get("id")
        }
        keywords = {
            str(item["name"])
            for item in _array(value.get("keywords"))
            if isinstance(item, Mapping) and item.get("name")
        }
        domains = {
            str(item["id"])
            for field in ("interpro_xrefs", "pfam_xrefs")
            for item in _array(value.get(field))
            if isinstance(item, Mapping) and item.get("id")
        }
        family = value.get("similarity_comment")
        return cls(
            scope["accession"],
            _terms(value.get("protein_ec_numbers")),
            tuple(sorted(go)),
            (family.casefold(),) if isinstance(family, str) and family else (),
            frozenset(keywords),
            frozenset(domains),
        )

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


def cascade_steps(*, composite: bool) -> tuple[int, ...]:
    """Return the admitted cascade steps for standalone or Composite."""
    return COMPOSITE_CASCADE_STEPS if composite else STANDALONE_CASCADE_STEPS


def _hits(
    catalog: Catalog,
    row: Row,
    entry: Protein | None,
    *,
    composite: bool,
    steps: frozenset[int] | None = None,
) -> Iterable[Hit | None]:
    allowed = frozenset(cascade_steps(composite=composite))
    if steps is not None:
        allowed &= steps
    key = str(row["target_id"])
    parent = str(row["effective_class"])
    names = _tokens(row, "UNIPROT")
    if 1 in allowed:
        yield catalog.transfer(key, parent, names, 1)
        yield rf005_name(parent, names)
    codes = _terms(row.get("target_ec_numbers"))
    if 2 in allowed and parent == "Enzyme":
        yield catalog.enzyme((*codes, *(entry.ec if entry else ())))
    terms = tuple(
        t if t.startswith("GO:") else t.casefold()
        for t in _terms(row.get("target_xref_go_function"))
    )
    function_terms = (*terms, *(entry.go if entry else ()))
    if 3 in allowed:
        yield catalog.function(parent, function_terms)
        yield rf005_function(parent, function_terms)
    if entry and 4 in allowed:
        yield _family(catalog, parent, entry)
        yield rf005_family(parent, entry.family)
    if 5 in allowed:
        yield catalog.transfer(key, parent, _tokens(row, "GENE_SYMBOL"), 5)
    if entry and 6 in allowed:
        yield _domain(catalog, parent, entry)
        yield rf005_domain(parent, entry.domains)


def evidence_digest(row: Row, hit: Hit) -> str:
    """Tie the origin to the target, component, parent, rule and catalog version."""
    scope = component_scope(row)
    if scope is None:
        raise ValueError("Cascade evidence requires component scope")
    return evidence_hash(
        scope,
        parent=str(row["effective_class"]),
        label=hit.label,
        step=hit.step,
        basis=hit.basis,
    )


def component_scope(row: Row) -> dict[str, str] | None:
    """Use the supplied single component and never infer an accession."""
    if row.get("target_type") != "SINGLE PROTEIN":
        return None
    key = row.get("target_id")
    component = normalize_target_taxon_id(row.get("primary_component_id"))
    taxon = normalize_target_taxon_id(row.get("taxonomy_id"))
    accessions = _array(row.get("component_accessions"))
    if not isinstance(key, str) or not key or not component or not taxon:
        return None
    if len(accessions) != 1 or not isinstance(accessions[0], str) or not accessions[0]:
        return None
    return {
        "target_id": key,
        "component_id": component,
        "taxon": taxon,
        "accession": accessions[0],
    }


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
        steps: frozenset[int] | None = None,
        allow_mode: bool = True,
    ) -> Hit | None:
        admitted = self._admitted(row, composite, protein)
        if admitted is None:
            return None
        parent, entry = admitted
        direct = self._resolve_direct(
            row, entry, composite, blocked, independent, steps
        )
        if direct is not None or not allow_mode:
            return direct
        label, _ = select_working_subclass(
            self.policy, parent, (), composite=composite, blocked_evidence=blocked
        )
        return Hit(label, 7, "frozen_parent_mode") if label else None

    def _admitted(
        self, row: Row, composite: bool, protein: Protein | None
    ) -> tuple[str, Protein | None] | None:
        parent = str(row.get("effective_class"))
        if parent not in self.policy.modes:
            return None
        if (
            row.get("target_subclass_status") != "unassigned"
            or row.get("target_working_subclass") is not None
        ):
            return None
        scope = component_scope(row)
        if scope is None:
            return None
        entry = protein if composite else None
        if entry and scope["accession"] != entry.accession:
            return None
        return parent, entry

    def _resolve_direct(
        self,
        row: Row,
        entry: Protein | None,
        composite: bool,
        blocked: frozenset[str],
        independent: frozenset[str],
        steps: frozenset[int] | None = None,
    ) -> Hit | None:
        parent = str(row["effective_class"])
        for hit in _hits(self.catalog, row, entry, composite=composite, steps=steps):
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
