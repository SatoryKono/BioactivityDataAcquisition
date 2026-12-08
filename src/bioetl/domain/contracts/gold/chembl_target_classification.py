"""Strict Gold contracts 3.1.0–3.6.0; the legacy 3.0.0 model remains available."""

from __future__ import annotations

from bioetl.domain.contracts.gold._chembl_target_lookup_schemas import (
    ChEMBLTargetGoldSchema,
    ChEMBLTargetGoldSchemaV31,
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    ChEMBLTargetGoldSchemaV34,
    ChEMBLTargetGoldSchemaV35,
    ChEMBLTargetGoldSchemaV36,
    target_v31_schema_hash,
    target_v32_schema_hash,
    target_v33_schema_hash,
    target_v34_schema_hash,
    target_v35_schema_hash,
    target_v36_schema_hash,
)
from bioetl.domain.entities.chembl_structures_foundation import Target
from bioetl.domain.entities.chembl_target_classification import (
    TargetV31,
    TargetV32,
    TargetV33,
    TargetV34,
    TargetV35,
    TargetV36,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchema,
    TargetSchemaV31,
    TargetSchemaV32,
    TargetSchemaV33,
    TargetSchemaV34,
    TargetSchemaV35,
    TargetSchemaV36,
)

__all__ = [
    "ChEMBLTargetGoldSchema",
    "ChEMBLTargetGoldSchemaV31",
    "ChEMBLTargetGoldSchemaV32",
    "ChEMBLTargetGoldSchemaV33",
    "ChEMBLTargetGoldSchemaV34",
    "ChEMBLTargetGoldSchemaV35",
    "ChEMBLTargetGoldSchemaV36",
    "Target",
    "TargetSchema",
    "TargetSchemaV31",
    "TargetSchemaV32",
    "TargetSchemaV33",
    "TargetSchemaV34",
    "TargetSchemaV35",
    "TargetSchemaV36",
    "TargetV31",
    "TargetV32",
    "TargetV33",
    "TargetV34",
    "TargetV35",
    "TargetV36",
    "target_v31_schema_hash",
    "target_v32_schema_hash",
    "target_v33_schema_hash",
    "target_v34_schema_hash",
    "target_v35_schema_hash",
    "target_v36_schema_hash",
]
