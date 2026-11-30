"""Read independently curated additions to a frozen official projection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal

from iuphar_target_class.identifier_roles import normalize_hgnc_ids
from iuphar_target_class.matching import CatalogTarget
from iuphar_target_class.models import ProviderAnnotation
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
from iuphar_target_class.reviewed_classes import ReviewedClass, ReviewKey
from iuphar_target_class.stage0.io import canonical_json_bytes

from ._manifest import header, object_document, require_sha256, sha256, text
from ._snapshot_payloads import parse_target_species_payloads
from .supplemental_csv import parse_supplemental_csv

_SOURCE_NAMES = frozenset({"_IUPHAR_target.csv", "_IUPHAR_family.csv"})


def parse_draft_observations(
    raw: bytes, *, sources: Mapping[str, bytes], limits: Limits
) -> ReferenceCatalog:
    """Verify unapproved observations without turning them into reference facts."""
    doc = object_document(raw)
    header(doc, "bioetl_iuphar_draft_observations")
    if (
        set(doc)
        != {
            "artifact",
            "schema_version",
            "status",
            "source_sha256",
            "blanket_policy",
            "ledger",
        }
        or doc["status"] != "DRAFT"
    ):
        raise ValueError("invalid draft observations schema")
    if doc["blanket_policy"] != {
        "status": "unreviewed",
        "scope": "all source records, including records not in ledger",
        "effect": "No identity, membership, family edge, type, coverage or rejection is approved or inferred.",
    }:
        raise ValueError("invalid draft blanket policy")
    if set(sources) != _SOURCE_NAMES or doc["source_sha256"] != {
        name: sha256(data) for name, data in sources.items()
    }:
        raise ValueError("draft source digest mismatch")
    parsed = {
        name: parse_supplemental_csv(data, name) for name, data in sources.items()
    }
    seen: set[tuple[str, int]] = set()
    for row in _rows(doc, "ledger"):
        if set(row) != {
            "decision",
            "record_sha256",
            "rules",
            "source",
            "source_row",
            "source_sha256",
        }:
            raise ValueError("invalid draft observation fields")
        name, number, rules = row["source"], row["source_row"], row["rules"]
        if (
            not isinstance(name, str)
            or name not in parsed
            or type(number) is not int
            or not 1 <= number <= len(parsed[name].records)
            or not _valid_draft_rules(rules)
            or row["decision"] != "unresolved"
        ):
            raise ValueError("invalid draft observation")
        _record_draft_source(seen, name, number)
        if (
            row["source_sha256"] != parsed[name].sha256
            or row["record_sha256"] != parsed[name].records[number - 1].sha256
        ):
            raise ValueError("draft observation digest mismatch")
    return ReferenceCatalog((), (), (), (), (), (), limits)


def _record_draft_source(seen: set[tuple[str, int]], name: str, number: int) -> None:
    if (name, number) in seen:
        raise ValueError("duplicate draft source record")
    seen.add((name, number))


def _valid_draft_rules(rules: object) -> bool:
    return (
        isinstance(rules, list)
        and bool(rules)
        and all(isinstance(rule, str) and rule.strip() for rule in rules)
    )


@dataclass(frozen=True, slots=True)
class ReviewedInputs:
    catalog: tuple[CatalogTarget, ...]
    annotations: Mapping[tuple[str, str], ProviderAnnotation]
    local_classes: Mapping[ReviewKey, ReviewedClass]
    source_hashes: Mapping[str, str]


def _rows(document: Mapping[str, object], key: str) -> list[dict[str, object]]:
    values = document.get(key)
    if not isinstance(values, list) or any(
        not isinstance(value, dict) for value in values
    ):
        raise ValueError(f"reviewed inputs require a list of objects: {key}")
    return values


def _validate_source_hashes(value: object) -> dict[str, str]:
    if not isinstance(value, dict) or value.keys() - _SOURCE_NAMES:
        raise ValueError("invalid reviewed supplemental source names")
    return {name: require_sha256(digest) for name, digest in value.items()}


def _family_payload(
    row: Mapping[str, object], hashes: Mapping[str, str]
) -> dict[str, object]:
    if row.get("type") is not None:
        raise ValueError(
            "reviewed supplemental payload must use family-only annotation"
        )
    return {
        **row,
        "sourceSha256": dict(hashes),
        "reviewReference": text(row, "reviewReference"),
    }


def parse_reviewed_inputs(raw: bytes) -> ReviewedInputs:
    document = object_document(raw)
    header(document, "bioetl_iuphar_reviewed_inputs")
    hashes = _validate_source_hashes(document.get("supplemental_source_sha256"))
    supplemental = _rows(document, "supplemental_targets")
    if supplemental and set(hashes) != _SOURCE_NAMES:
        raise ValueError(
            "supplemental targets require both reviewed CSV source digests"
        )
    decisions: dict[ReviewKey, ReviewedClass] = {}
    for row in _rows(document, "local_classes"):
        decision = ReviewedClass(
            text(row, "target_chembl_id"),
            text(row, "taxon"),
            text(row, "primary_uniprot"),
            text(row, "effective_class"),
            text(row, "origin"),
            text(row, "review_reference"),
        )
        if decision.key in decisions:
            raise ValueError("duplicate identity in reviewed class register")
        decisions[decision.key] = decision
    if not supplemental:
        return ReviewedInputs((), {}, decisions, hashes)
    catalog, annotations = parse_target_species_payloads(
        canonical_json_bytes([_family_payload(row, hashes) for row in supplemental])
    )
    targets = tuple(
        replace(target, hgnc_ids=normalize_hgnc_ids(hgnc_id))
        if target.species == "9606" and isinstance(hgnc_id := row.get("hgncId"), str)
        else target
        for target, row in zip(catalog, supplemental, strict=True)
    )
    if any(not (target.uniprot_ids or target.hgnc_ids) for target in targets):
        raise ValueError("reviewed supplemental target has no exact identity anchor")
    return ReviewedInputs(targets, annotations, decisions, hashes)


def _fields(value: object, keys: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("invalid extended reviewed input fields")
    return value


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


def parse_extended_reviewed_inputs(
    raw: bytes, *, sources: Mapping[str, bytes]
) -> ReferenceCatalog:
    """Parse explicit v2 facts; source bytes prove provenance, never approval.

    The document has artifact/schema_version, source_sha256 (name to digest),
    limits, and arrays identity_edges, memberships, family_graph,
    type_assertions, coverage and ledger. Each record uses the corresponding
    reference_catalog field names; scope and provenance are nested objects.
    Provenance additionally names its pinned source and requires decision_ref.
    Nullable scope/taxon/component/type_index fields must be explicit. Sources
    are supplied as bytes, exactly matching the declared names and hashes.
    An identity edge is an explicit reviewed assertion, not inferred from CSV,
    ledger, coverage, or any annotation. Unknown fields are rejected.
    """
    doc = object_document(raw)
    header(doc, "bioetl_iuphar_reviewed_inputs", versions=(2,))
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
        },
    )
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
    limits_row = _fields(doc["limits"], {"max_records", "max_candidates"})
    max_records, max_candidates = (
        limits_row["max_records"],
        limits_row["max_candidates"],
    )
    if type(max_records) is not int or type(max_candidates) is not int:
        raise ValueError("limits must be integers")
    limits = Limits(max_records, max_candidates)

    def records(key: str, fields: set[str]) -> list[dict[str, object]]:
        return [_fields(row, fields | {"provenance"}) for row in _rows(doc, key)]

    edges = tuple(
        IdentityEdge(
            text(r, "target_id"),
            _scope(r["scope"]),
            text(r, "value"),
            _provenance(r["provenance"], hashes),
        )
        for r in records("identity_edges", {"target_id", "scope", "value"})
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
        for r in records(
            "memberships", {"target_id", "family_id", "taxon", "entity", "component"}
        )
    )
    graph = tuple(
        FamilyEdge(
            text(r, "child_family_id"),
            text(r, "parent_family_id"),
            _provenance(r["provenance"], hashes),
        )
        for r in records("family_graph", {"child_family_id", "parent_family_id"})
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
        for r in records(
            "type_assertions",
            {"target_id", "type_name", "type_index", "taxon", "entity", "component"},
        )
    )
    coverage = []
    for r in records("coverage", {"scope", "complete"}):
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
        for r in records(
            "ledger", {"scope", "value", "target_id", "decision", "reason"}
        )
    )
    return ReferenceCatalog(
        edges, memberships, graph, types, tuple(coverage), ledger, limits
    )
