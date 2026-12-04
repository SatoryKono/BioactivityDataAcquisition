"""Composite classification feature helpers owned by domain.config.

Kept outside ``domain.composite`` so infrastructure.storage can import these
symbols without opening a new cross-layer group edge onto that package.
"""

from __future__ import annotations

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
)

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


__all__ = [
    "COMPOSITE_CLASSIFICATION_BATCH_ID",
    "COMPOSITE_CLASSIFICATION_OWNER",
    "COMPOSITE_CLASSIFICATION_SCALAR_FIELDS",
    "COMPOSITE_CLASSIFICATION_V12_FIELDS",
    "OPTIONAL_ENRICHED_FEATURES",
    "composite_classification_row_id",
    "composite_classification_run_id",
]
