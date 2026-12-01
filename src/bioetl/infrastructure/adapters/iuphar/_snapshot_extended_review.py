"""Parse explicitly reviewed reference facts and validate their provenance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from iuphar_target_class.reference_annotations import FamilyDefinition
from iuphar_target_class.reference_catalog import (
    Coverage,
    FamilyEdge,
    IdentityEdge,
    LedgerEntry,
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    Scope,
    TypeAssertion,
)

from ._manifest import header, object_document, require_sha256, sha256, text


@dataclass(frozen=True, slots=True)
class ReviewedTypePair:
    """One source-bound reviewed dictionary pair, not a unique index mapping."""

    type_name: str
    type_index: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class ReviewedReferenceCatalog(ReferenceCatalog):
    """Schema 3 catalog carrying facts for offline qualification only."""

    family_definitions: tuple[FamilyDefinition, ...]
    type_pairs: tuple[ReviewedTypePair, ...]


def _fields(value: object, keys: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("invalid extended reviewed input fields")
    return value


def _rows(document: Mapping[str, object], key: str) -> list[dict[str, object]]:
    values = document.get(key)
    if not isinstance(values, list) or any(
        not isinstance(value, dict) for value in values
    ):
        raise ValueError(f"reviewed inputs require a list of objects: {key}")
    return values


def _optional_text(row: Mapping[str, object], key: str) -> str | None:
    if row[key] is None:
        return None
    return text(row, key)


def _scope(value: object) -> Scope:
    row = _fields(value, {"namespace", "field", "taxon", "entity", "component"})
    return Scope(
        text(row, "namespace"),
        text(row, "field"),
        _optional_text(row, "taxon"),
        text(row, "entity"),
        _optional_text(row, "component"),
    )


def _provenance(value: object, hashes: Mapping[str, str]) -> Provenance:
    row = _fields(
        value, {"source", "origin_group", "source_row", "source_hash", "decision_ref"}
    )
    source = text(row, "source")
    digest = require_sha256(row["source_hash"])
    if hashes.get(source) != digest:
        raise ValueError("provenance references an unpinned source")
    return Provenance(
        text(row, "origin_group"),
        text(row, "source_row"),
        digest,
        text(row, "decision_ref"),
    )


def _decision(
    row: Mapping[str, object],
) -> Literal["accepted", "rejected_with_proof", "unresolved"]:
    decision = row["decision"]
    if decision == "accepted":
        return "accepted"
    if decision == "rejected_with_proof":
        return "rejected_with_proof"
    if decision == "unresolved":
        return "unresolved"
    raise ValueError("invalid admission decision")


def _pinned_sources(
    doc: dict[str, object], sources: Mapping[str, bytes]
) -> dict[str, str]:
    pins = doc["source_sha256"]
    if (
        not isinstance(pins, dict)
        or not pins
        or any(not isinstance(k, str) or not k.strip() for k in pins)
    ):
        raise ValueError("extended reviewed inputs require named source digests")
    hashes = {name: require_sha256(digest) for name, digest in pins.items()}
    if set(sources) != set(hashes) or any(
        not isinstance(sources[name], bytes) or sha256(sources[name]) != digest
        for name, digest in hashes.items()
    ):
        raise ValueError("extended reviewed source digest mismatch")
    return hashes


def _limits(doc: dict[str, object]) -> Limits:
    row = _fields(doc["limits"], {"max_records", "max_candidates"})
    max_records, max_candidates = row["max_records"], row["max_candidates"]
    if type(max_records) is not int or type(max_candidates) is not int:
        raise ValueError("limits must be integers")
    return Limits(max_records, max_candidates)


def _records(
    doc: dict[str, object], key: str, fields: set[str]
) -> list[dict[str, object]]:
    return [_fields(row, fields | {"provenance"}) for row in _rows(doc, key)]


def _identity_and_memberships(
    doc: dict[str, object], hashes: Mapping[str, str]
) -> tuple[tuple[IdentityEdge, ...], tuple[Membership, ...]]:
    edges = tuple(
        IdentityEdge(
            text(r, "target_id"),
            _scope(r["scope"]),
            text(r, "value"),
            _provenance(r["provenance"], hashes),
        )
        for r in _records(doc, "identity_edges", {"target_id", "scope", "value"})
    )
    memberships = tuple(
        Membership(
            text(r, "target_id"),
            text(r, "family_id"),
            _optional_text(r, "taxon"),
            text(r, "entity"),
            _optional_text(r, "component"),
            _provenance(r["provenance"], hashes),
        )
        for r in _records(
            doc,
            "memberships",
            {"target_id", "family_id", "taxon", "entity", "component"},
        )
    )
    return edges, memberships


def _graph_and_types(
    doc: dict[str, object], hashes: Mapping[str, str]
) -> tuple[tuple[FamilyEdge, ...], tuple[TypeAssertion, ...]]:
    graph = tuple(
        FamilyEdge(
            text(r, "child_family_id"),
            text(r, "parent_family_id"),
            _provenance(r["provenance"], hashes),
        )
        for r in _records(doc, "family_graph", {"child_family_id", "parent_family_id"})
    )
    types = tuple(
        TypeAssertion(
            text(r, "target_id"),
            text(r, "type_name"),
            _optional_text(r, "type_index"),
            _optional_text(r, "taxon"),
            text(r, "entity"),
            _optional_text(r, "component"),
            _provenance(r["provenance"], hashes),
        )
        for r in _records(
            doc,
            "type_assertions",
            {"target_id", "type_name", "type_index", "taxon", "entity", "component"},
        )
    )
    return graph, types


def _coverage_and_ledger(
    doc: dict[str, object], hashes: Mapping[str, str]
) -> tuple[tuple[Coverage, ...], tuple[LedgerEntry, ...]]:
    coverage = []
    for r in _records(doc, "coverage", {"scope", "complete"}):
        if type(r["complete"]) is not bool:
            raise ValueError("coverage completeness must be boolean")
        coverage.append(
            Coverage(
                _scope(r["scope"]), r["complete"], _provenance(r["provenance"], hashes)
            )
        )
    ledger = tuple(
        LedgerEntry(
            _scope(r["scope"]),
            text(r, "value"),
            text(r, "target_id"),
            _decision(r),
            _provenance(r["provenance"], hashes),
            text(r, "reason"),
        )
        for r in _records(
            doc, "ledger", {"scope", "value", "target_id", "decision", "reason"}
        )
    )
    return tuple(coverage), ledger


def parse_extended_reviewed_inputs(
    raw: bytes, *, sources: Mapping[str, bytes]
) -> ReferenceCatalog:
    """Parse explicit v2/v3 facts; source bytes prove provenance, never approval.

    Unknown fields are rejected; provenance must refer to a pinned source.
    Identity edges are reviewed assertions, not inferred from other records.
    """
    doc = object_document(raw)
    header(doc, "bioetl_iuphar_reviewed_inputs", versions=(2, 3))
    version = doc["schema_version"]
    _fields(
        doc,
        {
            "artifact",
            "schema_version",
            "source_sha256",
            "limits",
            "identity_edges",
            "memberships",
            "family_graph",
            "type_assertions",
            "coverage",
            "ledger",
        }
        | ({"family_definitions", "type_pairs"} if version == 3 else set()),
    )
    hashes = _pinned_sources(doc, sources)
    limits = _limits(doc)
    edges, memberships = _identity_and_memberships(doc, hashes)
    graph, types = _graph_and_types(doc, hashes)
    coverage, ledger = _coverage_and_ledger(doc, hashes)
    if version == 3:
        families = tuple(
            FamilyDefinition(
                text(r, "family_id"),
                text(r, "name"),
                _provenance(r["provenance"], hashes),
            )
            for r in _records(doc, "family_definitions", {"family_id", "name"})
        )
        pairs = tuple(
            ReviewedTypePair(
                text(r, "type_name"),
                text(r, "type_index"),
                _provenance(r["provenance"], hashes),
            )
            for r in _records(doc, "type_pairs", {"type_name", "type_index"})
        )
        if any(not item.type_index or not item.type_index.strip() for item in types):
            raise ValueError("schema 3 type assertions require an atomic type pair")
        return ReviewedReferenceCatalog(
            edges, memberships, graph, types, coverage, ledger, limits, families, pairs
        )
    return ReferenceCatalog(edges, memberships, graph, types, coverage, ledger, limits)
