"""Parse a pinned exact-scope reference dictionary for V33 projection overlays.

The artifact is computational input for ExactScopeReference validation. It is not
a production matching-policy admission and does not invent curator acceptance.
File I/O and digest checks stay in acceptance_receipt to avoid raising adapter
_manifest fan-in.
"""

from __future__ import annotations

from collections.abc import Mapping

from iuphar_target_class.reference_annotations import ExactScopeReference, FamilyName
from iuphar_target_class.reference_catalog import (
    Limits,
    Membership,
    Provenance,
    ReferenceCatalog,
    TypeAssertion,
)


def _text(document: Mapping[str, object], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing IUPHAR manifest field: {key}")
    return value


def _header(
    document: Mapping[str, object], artifact: str, *, versions: tuple[int, ...] = (1,)
) -> None:
    version = document.get("schema_version")
    if (
        document.get("artifact") != artifact
        or type(version) is not int
        or version not in versions
    ):
        raise ValueError("unsupported IUPHAR artifact schema")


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
        _text(value, "origin_group"),
        _text(value, "source_row"),
        _text(value, "source_hash"),
        _text(value, "decision_ref"),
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
    _header(document, "bioetl_iuphar_exact_scope_reference", versions=(1,))
    memberships = tuple(
        Membership(
            _text(row, "target_id"),
            _text(row, "family_id"),
            _optional_text(row, "taxon"),
            _text(row, "entity"),
            _optional_text(row, "component"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "memberships")
    )
    types = tuple(
        TypeAssertion(
            _text(row, "target_id"),
            _text(row, "type_name"),
            _optional_text(row, "type_index"),
            _optional_text(row, "taxon"),
            _text(row, "entity"),
            _optional_text(row, "component"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "type_assertions")
    )
    names = tuple(
        FamilyName(
            _text(row, "family_id"),
            _text(row, "name"),
            _provenance(row.get("provenance")),
        )
        for row in _rows(document, "family_names")
    )
    return ExactScopeReference(
        _text(document, "snapshot_id"),
        _text(document, "dictionary_version"),
        ReferenceCatalog(
            (), memberships, (), types, (), (), _limits(document.get("limits"))
        ),
        names,
    )


__all__ = ["parse_exact_scope_reference"]
