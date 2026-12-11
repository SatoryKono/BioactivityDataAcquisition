"""Explicit feature contract for classification after composite target joins.

Historical M columns named ``L1`` and ``L2`` are not the modern ChEMBL
protein-classification fields that share those tokens. Stage-0 records their
provenance as unestablished. ChEMBL ``target_protein_class_name_L*`` values
are release-scoped labels from the protein-classification tree. A shared
name is not a field mapping.
"""

from __future__ import annotations

from collections.abc import Mapping

from bioetl.domain.config.composite_classification_features import (
    COMPOSITE_CLASSIFICATION_BATCH_ID,
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_SCALAR_FIELDS,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    OPTIONAL_ENRICHED_FEATURES,
    composite_classification_row_id,
    composite_classification_run_id,
    composite_target_scope,
    first_present,
    first_text,
    text_value,
)
from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_DETAIL_FIELDS,
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
    TARGET_CLASSIFICATION_V36_FIELDS,
    TARGET_CLASSIFICATION_V37_FIELDS,
    TARGET_CLASSIFICATION_V40_FIELDS,
    target_classification_fields_for_version,
)

HISTORICAL_M_HIERARCHY_COLUMNS: tuple[str, ...] = ("L1", "L2")
MODERN_CHEMBL_HIERARCHY_COLUMNS: Mapping[str, str] = {
    "L1": "chembl.target_protein_classification.target_protein_class_name_L1",
    "L2": "chembl.target_protein_classification.target_protein_class_name_L2",
}


_COMPOSITE_V13 = (*COMPOSITE_CLASSIFICATION_V12_FIELDS, "iuphar_family_paths")
_COMPOSITE_V14 = (
    *_COMPOSITE_V13,
    "iuphar_family_ids",
    "iuphar_subclasses",
    *TARGET_CLASSIFICATION_V34_FIELDS,
)
_COMPOSITE_V15 = (*_COMPOSITE_V14, *TARGET_CLASSIFICATION_V35_FIELDS)
_COMPOSITE_FIELDS = {
    "1.1.0": TARGET_CLASSIFICATION_FIELDS,
    "1.2.0": COMPOSITE_CLASSIFICATION_V12_FIELDS,
    "1.3.0": _COMPOSITE_V13,
    "1.4.0": _COMPOSITE_V14,
    "1.5.0": _COMPOSITE_V15,
    "1.7.0": (
        *_COMPOSITE_V15,
        "effective_subclasses",
        *TARGET_CLASSIFICATION_V37_FIELDS,
    ),
    "2.0.0": (
        *_COMPOSITE_V15,
        "effective_subclasses",
        *TARGET_CLASSIFICATION_V37_FIELDS,
        *TARGET_CLASSIFICATION_V40_FIELDS,
    ),
    "1.6.0": (
        *_COMPOSITE_V15,
        "effective_subclasses",
        *TARGET_CLASSIFICATION_V36_FIELDS,
    ),
}


def composite_classification_fields_for_version(version: str) -> tuple[str, ...]:
    """Select public classification fields for an exact Composite Gold version."""
    try:
        return _COMPOSITE_FIELDS[version]
    except KeyError as exc:
        raise ValueError(f"unknown composite target contract: {version}") from exc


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
    "TARGET_CLASSIFICATION_V34_FIELDS",
    "TARGET_CLASSIFICATION_V35_FIELDS",
    "TARGET_CLASSIFICATION_V36_FIELDS",
    "TARGET_CLASSIFICATION_V37_FIELDS",
    "TARGET_CLASSIFICATION_V40_FIELDS",
    "composite_classification_fields_for_version",
    "composite_classification_row_id",
    "composite_classification_run_id",
    "composite_target_scope",
    "first_present",
    "first_text",
    "hierarchy_fields_are_equivalent",
    "hierarchy_mapping_records",
    "target_classification_fields_for_version",
    "text_value",
]
