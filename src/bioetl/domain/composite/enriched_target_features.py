"""Explicit feature contract for classification after composite target joins.

Historical M columns named ``L1`` and ``L2`` are not the modern ChEMBL
protein-classification fields that share those tokens. Stage-0 records their
provenance as unestablished. ChEMBL ``target_protein_class_name_L*`` values
are release-scoped labels from the protein-classification tree. A shared
name is not a field mapping.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from bioetl.domain.config.composite_classification_features import (
    COMPOSITE_CLASSIFICATION_BATCH_ID,
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    OPTIONAL_ENRICHED_FEATURES,
    composite_classification_row_id,
    composite_classification_run_id,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    target_classification_fields_for_version,
)

HISTORICAL_M_HIERARCHY_COLUMNS: tuple[str, ...] = ("L1", "L2")
MODERN_CHEMBL_HIERARCHY_COLUMNS: Mapping[str, str] = {
    "L1": "chembl.target_protein_classification.target_protein_class_name_L1",
    "L2": "chembl.target_protein_classification.target_protein_class_name_L2",
}


def first_present(
    row: Mapping[str, object], columns: Sequence[str]
) -> tuple[str | None, object]:
    """Return the first populated column and its value."""
    for column in columns:
        if column not in row:
            continue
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


def composite_target_scope(row: Mapping[str, object]) -> dict[str, object]:
    """Select the joined ChEMBL scope fields used by classification and replay."""
    scope: dict[str, object] = {}
    for field in ("target_type", "organism"):
        _, value = first_text(row, (f"chembl.target.{field}", field))
        if value is not None:
            scope[field] = value
    _, taxon = first_present(row, ("chembl.target.taxonomy_id", "taxonomy_id"))
    if taxon is not None:
        scope["taxonomy_id"] = taxon
    return scope


def composite_classification_fields_for_version(version: str) -> tuple[str, ...]:
    """Select public classification fields for an exact Composite Gold version."""
    if version == "1.1.0":
        return TARGET_CLASSIFICATION_FIELDS
    if version == "1.2.0":
        return COMPOSITE_CLASSIFICATION_V12_FIELDS
    raise ValueError(f"unknown composite target contract: {version}")


def hierarchy_fields_are_equivalent(
    historical_column: str,
    modern_column: str,
    *,
    chembl_release: str | None,
) -> bool:
    """Return whether a historical M column is the named modern ChEMBL field.

    The answer stays false. Equivalence needs a release-bound mapping, and
    none is declared for the watched M columns.
    """
    del historical_column, modern_column, chembl_release
    return False


def hierarchy_mapping_records(
    *,
    chembl_release: str | None,
    release_status: str,
) -> tuple[dict[str, object], ...]:
    """Describe the checked M-to-ChEMBL columns without treating names as equal."""
    records: list[dict[str, object]] = []
    for historical in HISTORICAL_M_HIERARCHY_COLUMNS:
        modern = MODERN_CHEMBL_HIERARCHY_COLUMNS[historical]
        record: dict[str, object] = {
            "historical_column": historical,
            "modern_qualified_column": modern,
            "release_status": release_status,
            "equivalent_by_name": hierarchy_fields_are_equivalent(
                historical,
                modern,
                chembl_release=chembl_release,
            ),
        }
        if chembl_release is not None:
            record["chembl_release"] = chembl_release
        records.append(record)
    return tuple(records)


__all__ = [
    "COMPOSITE_CLASSIFICATION_BATCH_ID",
    "COMPOSITE_CLASSIFICATION_OWNER",
    "COMPOSITE_CLASSIFICATION_SCALAR_FIELDS",
    "COMPOSITE_CLASSIFICATION_V12_FIELDS",
    "HISTORICAL_M_HIERARCHY_COLUMNS",
    "MODERN_CHEMBL_HIERARCHY_COLUMNS",
    "OPTIONAL_ENRICHED_FEATURES",
    "TARGET_CLASSIFICATION_DETAIL_FIELDS",
    "TARGET_CLASSIFICATION_FIELDS",
    "TARGET_CLASSIFICATION_V33_FIELDS",
    "composite_classification_fields_for_version",
    "composite_classification_row_id",
    "composite_classification_run_id",
    "hierarchy_fields_are_equivalent",
    "hierarchy_mapping_records",
    "target_classification_fields_for_version",
]
