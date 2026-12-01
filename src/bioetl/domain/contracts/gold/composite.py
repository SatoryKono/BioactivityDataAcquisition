"""Composite Gold layer data contracts facade."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_bioassay import (
    CompositeActivityGoldSchema,
    CompositeAssayGoldSchema,
    CompositeTargetGoldSchema,
    CompositeTargetGoldSchemaV12,
)
from bioetl.domain.contracts.gold.composite_molecule import CompositeMoleculeGoldSchema
from bioetl.domain.contracts.gold.composite_publication import (
    CompositePublicationGoldSchema,
)
from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)

__all__ = [
    "CompositeActivityGoldSchema",
    "CompositeAssayGoldSchema",
    "CompositeMoleculeGoldSchema",
    "CompositePublicationGoldSchema",
    "CompositeTargetGoldSchema",
    "CompositeTargetGoldSchemaV12",
    "CompositeTargetGoldSchemaV120",
]
