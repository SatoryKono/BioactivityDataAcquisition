"""Composite classification feature helpers owned by domain.config.

Kept outside ``domain.composite`` so infrastructure.storage can import these
symbols without opening a new cross-layer group edge onto that package.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
)
from bioetl.domain.normalization.reference_ids import normalize_target_taxon_id

COMPOSITE_CLASSIFICATION_OWNER = "composite.target_classification"
COMPOSITE_CLASSIFICATION_BATCH_ID = "composite-target-classification"

OPTIONAL_ENRICHED_FEATURES: tuple[str, ...] = (
    "ec",
    "protein_hierarchy",
    "keywords",
    "uniprot_accession",
)

COMPOSITE_CLASSIFICATION_SCALAR_FIELDS = TARGET_CLASSIFICATION_V33_FIELDS
COMPOSITE_CLASSIFICATION_V12_FIELDS = (
    *TARGET_CLASSIFICATION_FIELDS,
    *COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
)


def composite_classification_run_id(run_id: str) -> str:
    """Deterministic occurrence id for one composite classification stage."""
    if not run_id.strip():
        raise ValueError("composite classification requires a run id")
    return f"{run_id}.{COMPOSITE_CLASSIFICATION_BATCH_ID}"


def composite_classification_row_id(target_id: str) -> str:
    """Deterministic row occurrence id. The ChEMBL id is not an IUPHAR id."""
    if not target_id.strip():
        raise ValueError("composite classification row requires a target id")
    return f"composite.target:{target_id}"


def first_present(
    row: Mapping[str, object], columns: Sequence[str]
) -> tuple[str | None, object]:
    """Return the first populated column and its value."""
    for column in columns:
        value = row.get(column)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        return column, value
    return None, None


def text_value(value: object) -> str | None:
    """Return a stripped string, or none for a blank or non-string value."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def first_text(
    row: Mapping[str, object], columns: Sequence[str]
) -> tuple[str | None, str | None]:
    """Return the first populated text column."""
    column, value = first_present(row, columns)
    return column, text_value(value)


def composite_target_taxon(row: Mapping[str, object]) -> object:
    """Prefer the qualified taxonomy value when the join supplies it."""
    qualified = row.get("chembl.target.taxonomy_id")
    if normalize_target_taxon_id(qualified) is not None:
        return qualified
    return row.get("taxonomy_id")


def composite_target_scope(row: Mapping[str, object]) -> dict[str, object]:
    """Select the joined ChEMBL scope fields used by classification and replay."""
    scope: dict[str, object] = {}
    for field in ("target_type", "organism"):
        _, value = first_text(row, (f"chembl.target.{field}", field))
        if value is not None:
            scope[field] = value
    taxon = composite_target_taxon(row)
    if normalize_target_taxon_id(taxon) is not None:
        scope["taxonomy_id"] = taxon
    return scope


__all__ = [
    "COMPOSITE_CLASSIFICATION_BATCH_ID",
    "COMPOSITE_CLASSIFICATION_OWNER",
    "COMPOSITE_CLASSIFICATION_SCALAR_FIELDS",
    "COMPOSITE_CLASSIFICATION_V12_FIELDS",
    "OPTIONAL_ENRICHED_FEATURES",
    "composite_classification_row_id",
    "composite_classification_run_id",
    "composite_target_scope",
    "composite_target_taxon",
    "first_present",
    "first_text",
    "text_value",
]
