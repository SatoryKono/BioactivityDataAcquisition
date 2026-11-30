"""Compatibility re-export for the ChEMBL subcellular fraction Gold schema."""

from __future__ import annotations

from bioetl.domain.contracts.gold._chembl_target_lookup_schemas import (
    ChEMBLSubcellularFractionGoldSchema as ChEMBLSubcellularFractionGoldSchema,
)

__all__ = ["ChEMBLSubcellularFractionGoldSchema"]
