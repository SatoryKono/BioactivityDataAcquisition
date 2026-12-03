"""Parse explicitly reviewed reference facts and validate their provenance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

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

from ._manifest import header, object_document, require_sha256, text
from ._snapshot_review_validation import _decision, _pinned_sources

if TYPE_CHECKING:
    from .snapshot_evidence import SourceEvidence

_MAX_REVIEW_BYTES = 32 * 1024 * 1024


def _validate_review_input_size(raw: bytes) -> None:
    # Schema is inside JSON, so bound the shared envelope before decoding it.
    if len(raw) > _MAX_REVIEW_BYTES:
        raise ValueError("review input resource_limit")


@dataclass(frozen=True, slots=True)
class ReviewedTypePair:
    """One source-bound reviewed dictionary pair, not a unique index mapping."""

    type_name: str
    type_index: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class ReviewedReferenceCatalog(ReferenceCatalog):
    """Schema 3/4 catalog carrying facts for offline qualification only."""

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
    version = doc["schema_version"]
    fields = {"scope", "complete"} | ({"covered_values"} if version == 4 else set())
    for r in _records(doc, "coverage", fields):
        if type(r["complete"]) is not bool:
            raise ValueError("coverage completeness must be boolean")
        values = r.get("covered_values")
        if values is not None and (
            not isinstance(values, list)
            or any(not isinstance(value, str) for value in values)
        ):
            raise ValueError("covered values must be a list of strings or null")
        coverage.append(
            Coverage(
                _scope(r["scope"]),
                r["complete"],
                _provenance(r["provenance"], hashes),
                tuple(values) if values is not None else None,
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
    raw: bytes,
    *,
    sources: Mapping[str, bytes],
    source_evidence: SourceEvidence | None = None,
) -> ReferenceCatalog:
    """Parse v2/v3 facts or source-verified v4 value claims, never admission.

    Unknown fields are rejected; provenance must refer to a pinned source.
    V4 additionally requires the complete acquisition and selection evidence;
    it never exposes an unverified value-completeness assertion to callers.
    """
    _validate_review_input_size(raw)
    doc = object_document(raw)
    header(doc, "bioetl_iuphar_reviewed_inputs", versions=(2, 3, 4))
    version = doc["schema_version"]
    if version == 4:
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("schema 4 review resource_limit")
        from ._snapshot_value_coverage import validate_value_coverage_bounds

        validate_value_coverage_bounds(doc, sources)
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
        | ({"family_definitions", "type_pairs"} if version in (3, 4) else set()),
    )
    hashes = _pinned_sources(doc, sources)
    limits = _limits(doc)
    edges, memberships = _identity_and_memberships(doc, hashes)
    graph, types = _graph_and_types(doc, hashes)
    coverage, ledger = _coverage_and_ledger(doc, hashes)
    if version in (3, 4):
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
            raise ValueError(
                f"schema {version} type assertions require an atomic type pair"
            )
        catalog = ReviewedReferenceCatalog(
            edges, memberships, graph, types, coverage, ledger, limits, families, pairs
        )
        if version == 4:
            if source_evidence is None:
                raise ValueError(
                    "schema 4 requires verified acquisition and scope evidence"
                )
            from ._snapshot_value_coverage import validate_value_coverage

            validate_value_coverage(doc, catalog, sources, source_evidence)
        return catalog
    return ReferenceCatalog(edges, memberships, graph, types, coverage, ledger, limits)
