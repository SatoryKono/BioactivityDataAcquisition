"""Pure, explicitly scoped reference facts; no curation or data loading occurs here."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

from .identifier_normalization import approved_symbol_key, normalize_text

SearchStatus = Literal[
    "matched", "ambiguous", "no_hit", "unknown", "incompatible", "resource_limit"
]


@dataclass(frozen=True, slots=True, order=True)
class Scope:
    namespace: str
    field: str
    taxon: str | None
    entity: str
    component: str | None = None


def _lookup_value(scope: Scope, value: str) -> str:
    if (scope.namespace, scope.field) == ("gene", "gene_name"):
        return normalize_text(value)
    if (scope.namespace, scope.field) == ("hgnc", "name"):
        return approved_symbol_key(value)
    return value


@dataclass(frozen=True, slots=True, order=True)
class Provenance:
    origin_group: str
    source_row: str
    source_hash: str
    decision_ref: str

    def __post_init__(self) -> None:
        if not all(
            (self.origin_group, self.source_row, self.source_hash, self.decision_ref)
        ):
            raise ValueError("provenance must identify source and admission decision")


@dataclass(frozen=True, slots=True)
class IdentityEdge:
    target_id: str
    scope: Scope
    value: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class Membership:
    target_id: str
    family_id: str
    taxon: str | None
    entity: str
    component: str | None
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class FamilyEdge:
    child_family_id: str
    parent_family_id: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class TypeAssertion:
    target_id: str
    type_name: str
    type_index: str | None
    taxon: str | None
    entity: str
    component: str | None
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class Coverage:
    """Completeness for a whole scope or the explicitly listed lookup values.

    A limited, complete claim asserts enough review to resolve alternatives for
    each listed value. It supports positive edges only; it cannot establish
    absence outside the sources reviewed. An incomplete claim applies only
    within its listed scope or values. None denotes the entire scope; an empty
    tuple covers no values.
    """

    scope: Scope
    complete: bool
    provenance: Provenance
    covered_values: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.covered_values is not None and (
            not isinstance(self.covered_values, tuple)
            or any(
                not isinstance(value, str)
                or not _lookup_value(self.scope, value).strip()
                for value in self.covered_values
            )
        ):
            raise ValueError("covered values must be a tuple of non-empty strings")


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    scope: Scope
    value: str
    target_id: str
    decision: Literal["accepted", "rejected_with_proof", "unresolved"]
    provenance: Provenance
    reason: str

    def __post_init__(self) -> None:
        if self.decision not in {"accepted", "rejected_with_proof", "unresolved"}:
            raise ValueError("invalid admission decision")
        if not self.target_id or not self.value or not self.reason.strip():
            raise ValueError("ledger entries require target, value and reason")


@dataclass(frozen=True, slots=True)
class Limits:
    max_records: int
    max_candidates: int

    def __post_init__(self) -> None:
        if type(self.max_records) is not int or type(self.max_candidates) is not int:
            raise ValueError("limits must be integers")
        if self.max_records < 1 or self.max_candidates < 1:
            raise ValueError("limits must be positive")

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            [self.max_records, self.max_candidates], separators=(",", ":")
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Search outcome; completeness is for this lookup, not the entire scope."""

    status: SearchStatus
    candidates: tuple[str, ...]
    ledger: tuple[LedgerEntry, ...]
    coverage_complete: bool
    limits_fingerprint: str


@dataclass(frozen=True, slots=True)
class ReferenceCatalog:
    identity_edges: tuple[IdentityEdge, ...]
    memberships: tuple[Membership, ...]
    family_graph: tuple[FamilyEdge, ...]
    type_assertions: tuple[TypeAssertion, ...]
    coverage: tuple[Coverage, ...]
    ledger: tuple[LedgerEntry, ...]
    limits: Limits
    _edge_index: Mapping[tuple[Scope, str], tuple[IdentityEdge, ...]] = field(
        init=False, repr=False, compare=False
    )
    _ledger_index: Mapping[tuple[Scope, str], tuple[LedgerEntry, ...]] = field(
        init=False, repr=False, compare=False
    )
    _coverage_index: Mapping[Scope, tuple[Coverage, ...]] = field(
        init=False, repr=False, compare=False
    )
    _value_coverage_index: Mapping[tuple[Scope, str], tuple[Coverage, ...]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        # Copy input iterables and retain distinct provenance; never modify input.
        for name in (
            "identity_edges",
            "memberships",
            "family_graph",
            "type_assertions",
            "coverage",
            "ledger",
        ):
            object.__setattr__(
                self, name, tuple(sorted(set(getattr(self, name)), key=repr))
            )
        edges: dict[tuple[Scope, str], list[IdentityEdge]] = defaultdict(list)
        entries: dict[tuple[Scope, str], list[LedgerEntry]] = defaultdict(list)
        coverage: dict[Scope, list[Coverage]] = defaultdict(list)
        value_coverage: dict[tuple[Scope, str], list[Coverage]] = defaultdict(list)
        for edge in self.identity_edges:
            edges[edge.scope, _lookup_value(edge.scope, edge.value)].append(edge)
        for entry in self.ledger:
            entries[entry.scope, _lookup_value(entry.scope, entry.value)].append(entry)
        for item in self.coverage:
            if item.covered_values is None:
                coverage[item.scope].append(item)
            else:
                for value in {
                    _lookup_value(item.scope, value) for value in item.covered_values
                }:
                    value_coverage[item.scope, value].append(item)
        object.__setattr__(
            self,
            "_edge_index",
            MappingProxyType({k: tuple(v) for k, v in edges.items()}),
        )
        object.__setattr__(
            self,
            "_ledger_index",
            MappingProxyType({k: tuple(v) for k, v in entries.items()}),
        )
        object.__setattr__(
            self,
            "_coverage_index",
            MappingProxyType({k: tuple(v) for k, v in coverage.items()}),
        )
        object.__setattr__(
            self,
            "_value_coverage_index",
            MappingProxyType({k: tuple(v) for k, v in value_coverage.items()}),
        )

    def search(
        self, scope: Scope, value: str, *, stable_id: bool = False, indexed: bool = True
    ) -> SearchResult:
        """Search an exact scope; stable IDs need no completeness for positive hits."""
        value = _lookup_value(scope, value)
        if indexed:
            edges = self._edge_index.get((scope, value), ())
            entries = self._ledger_index.get((scope, value), ())
            coverage = self._coverage_index.get(scope, ())
            value_coverage = self._value_coverage_index.get((scope, value), ())
        else:
            edges = tuple(
                e
                for e in self.identity_edges
                if e.scope == scope and _lookup_value(scope, e.value) == value
            )
            entries = tuple(
                e
                for e in self.ledger
                if e.scope == scope and _lookup_value(scope, e.value) == value
            )
            coverage = tuple(
                c
                for c in self.coverage
                if c.scope == scope and c.covered_values is None
            )
            value_coverage = tuple(
                c
                for c in self.coverage
                if c.scope == scope
                and c.covered_values is not None
                and any(_lookup_value(scope, key) == value for key in c.covered_values)
            )
        global_complete = bool(coverage) and all(c.complete for c in coverage)
        global_conflict = any(c.complete for c in coverage) and not global_complete
        values_complete = bool(value_coverage) and all(
            c.complete for c in value_coverage
        )
        # A scope can be incomplete while a specific value is reviewed. A mixed
        # global claim or an explicit incomplete value claim still blocks it.
        complete = (
            not global_conflict
            and all(c.complete for c in value_coverage)
            and (global_complete or (bool(edges) and values_complete))
        )
        fingerprint = self.limits.fingerprint
        candidates = tuple(
            sorted(
                {e.target_id for e in edges}
                | {
                    e.target_id
                    for e in entries
                    if e.decision in {"accepted", "unresolved"}
                }
            )
        )
        if (
            len(edges) + len(entries) > self.limits.max_records
            or len(candidates) > self.limits.max_candidates
        ):
            return SearchResult(
                "resource_limit", candidates, entries, complete, fingerprint
            )
        status = _search_status(edges, entries, candidates, complete, stable_id)
        return SearchResult(status, candidates, entries, complete, fingerprint)


def _search_status(
    edges: tuple[IdentityEdge, ...],
    entries: tuple[LedgerEntry, ...],
    candidates: tuple[str, ...],
    complete: bool,
    stable_id: bool,
) -> SearchStatus:
    accepted = {e.target_id for e in edges}
    unresolved = {e.target_id for e in entries if e.decision == "unresolved"}
    rejected = {e.target_id for e in entries if e.decision == "rejected_with_proof"}
    # Contradictory decisions are retained and cannot prove uniqueness.
    missing_edges = any(
        e.decision == "accepted" and e.target_id not in accepted for e in entries
    )
    if unresolved or (accepted & rejected) or missing_edges:
        return "unknown" if len(candidates) <= 1 else "ambiguous"
    if len(accepted) > 1:
        return "ambiguous"
    if accepted:
        return "matched" if stable_id or complete else "unknown"
    if rejected:
        return "incompatible"
    return "no_hit" if complete else "unknown"
