"""Load a pinned exact-scope reference dictionary for V33 projection overlays.

The artifact is computational input for ExactScopeReference validation. It is not
a production matching-policy admission and does not invent curator acceptance.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from iuphar_target_class.reference_annotations import ExactScopeReference, FamilyName
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)

from ._manifest import checked_document, header, referenced_path, text


def _optional_text(row: Mapping[str, object], key: str) -> str | None:
    value = row.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid exact-scope field: {key}")
    return value


def _provenance(value: object) -> Provenance:
    if not isinstance(value, Mapping):
        raise ValueError("exact-scope provenance must be an object")
    return Provenance(
        text(value, "origin_group"),
        text(value, "source_row"),
        text(value, "source_hash"),
        text(value, "decision_ref"),
    )


def _rows(document: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    values = document.get(key)
    if not isinstance(values, list) or any(
        not isinstance(row, Mapping) for row in values
    ):
        raise ValueError(f"exact-scope reference requires a list of objects: {key}")
    return values


def _limits(value: object) -> Limits:
    if not isinstance(value, Mapping):
        raise ValueError("exact-scope limits must be an object")
    records = value.get("max_records")
    candidates = value.get("max_candidates")
    if type(records) is not int or type(candidates) is not int:
        raise ValueError("exact-scope limits must be integers")
    return Limits(records, candidates)


def parse_exact_scope_reference(document: Mapping[str, object]) -> ExactScopeReference:
    """Parse one verified exact-scope dictionary without network or file writes."""
    header(document, "bioetl_iuphar_exact_scope_reference", versions=(1,))
    memberships = tuple(
        Membership(
            text(row, "target_id"),
            text(row, "family_id"),
            _optional_text(row, "taxon"),
            text(row, "entity"),
            _optional_text(row, "component"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "memberships")
    )
    types = tuple(
        TypeAssertion(
            text(row, "target_id"),
            text(row, "type_name"),
            _optional_text(row, "type_index"),
            _optional_text(row, "taxon"),
            text(row, "entity"),
            _optional_text(row, "component"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "type_assertions")
    )
    names = tuple(
        FamilyName(
            text(row, "family_id"),
            text(row, "name"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "family_names")
    )
    return ExactScopeReference(
        text(document, "snapshot_id"),
        text(document, "dictionary_version"),
        ReferenceCatalog(
            (), memberships, (), types, (), (), _limits(document.get("limits"))
        ),
        names,
    )


def load_exact_scope_reference(
    root: Path, reference: object, *, snapshot_id: str
) -> ExactScopeReference:
    """Resolve a pinned exact-scope dictionary and bind it to the loaded snapshot."""
    path, digest = referenced_path(root, reference)
    loaded = parse_exact_scope_reference(checked_document(path, digest))
    if loaded.snapshot_id != snapshot_id:
        raise ValueError("exact-scope reference belongs to a different IUPHAR snapshot")
    return loaded


__all__ = ["load_exact_scope_reference", "parse_exact_scope_reference"]
