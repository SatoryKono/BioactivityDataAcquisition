"""Read component-specific QuickGO evidence for offline RF-214 qualification.

A source statement is distinct from an approved assignment. This reader has
no method to admit a function or change a classification.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True, slots=True)
class FunctionScope:
    """One exact component and product, optionally an explicit isoform."""

    target_id: str
    component_id: int
    accession: str
    taxon: int
    description_sha256: str
    product: str

    def __post_init__(self) -> None:
        if not (
            re.fullmatch(r"CHEMBL[1-9]\d*", self.target_id, re.ASCII)
            and type(self.component_id) is int
            and self.component_id > 0
            and type(self.taxon) is int
            and self.taxon > 0
            and re.fullmatch(r"[a-f0-9]{64}", self.description_sha256)
            and re.fullmatch(r"[A-Z0-9]+", self.accession)
            and re.fullmatch(self.accession + r"(?:-[1-9]\d*)?", self.product, re.ASCII)
        ):
            raise ValueError("invalid component or product")


@dataclass(frozen=True, order=True, slots=True)
class Statement:
    """Keep every original annotation, including dependent repetitions."""

    reference: str
    relation: str
    annotation_id: str


@dataclass(frozen=True, slots=True)
class FunctionEvidence:
    """Source observations for one precise question, never a release verdict."""

    scope: FunctionScope
    term: str
    source_sha256: str
    statements: tuple[Statement, ...]

    @property
    def primary_references(self) -> tuple[str, ...]:
        """One publication is at most one line of support for this question."""
        return tuple(sorted({row.reference for row in self.statements}))

    @property
    def polarity(self) -> str:
        """Do not majority-vote or generalize negation beyond the scope."""
        relations = {row.relation for row in self.statements}
        if len(relations) > 1:
            return "conflict"
        return next(iter(relations), "unknown")


def _statement(
    row: dict[str, object], scope: FunctionScope, term: str
) -> Statement | None:
    product = "UniProtKB:" + scope.product
    relation = row.get("qualifier")
    ref = row.get("reference")
    identifier = row.get("id")
    if (
        row.get("geneProductId") != product
        or row.get("taxonId") != scope.taxon
        or row.get("goId") != term
        or row.get("goAspect") != "molecular_function"
        or row.get("goEvidence") != "IDA"
        or row.get("evidenceCode") != "ECO:0000314"
        or row.get("extensions") is not None
        or not isinstance(relation, str)
        or relation not in ("enables", "NOT|enables")
        or not isinstance(identifier, str)
        or not re.fullmatch(product + r"!\d+", identifier, re.ASCII)
        or not isinstance(ref, str)
        or not re.fullmatch(r"PMID:[1-9]\d*", ref, re.ASCII)
    ):
        return None
    return Statement(ref, relation, identifier)


def read_function(
    content: bytes,
    *,
    expected_sha256: str,
    binding: FunctionScope,
    component: FunctionScope,
    term: str,
) -> FunctionEvidence:
    """Check an independently bound Gold key and a complete, single-page snapshot."""
    digest = sha256(content).hexdigest()
    if digest != expected_sha256:
        raise ValueError("QuickGO digest mismatch")
    if binding != component or not re.fullmatch(r"GO:\d{7}", term, re.ASCII):
        raise ValueError("function scope mismatch")
    source = json.loads(content)
    rows = source["results"]
    if not isinstance(rows, list) or source["numberOfHits"] != len(rows):
        raise ValueError("incomplete QuickGO results")
    seen = set()
    statements = []
    for row in rows:
        observation = _statement(row, component, term)
        if observation is None:
            continue
        if observation.annotation_id in seen:
            raise ValueError("duplicate QuickGO observation ID")
        seen.add(observation.annotation_id)
        statements.append(observation)
    return FunctionEvidence(component, term, digest, tuple(sorted(statements)))
