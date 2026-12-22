"""Strict Gold contracts 3.1.0–3.6.0; the legacy 3.0.0 model remains available."""

from __future__ import annotations

from typing import cast

from bioetl.domain.contracts.gold._chembl_target_contract_versions import (
    gold_target_contract_hash,
)
from bioetl.domain.contracts.gold._chembl_target_lookup_schemas import (
    ChEMBLTargetGoldSchema,
    ChEMBLTargetGoldSchemaV31,
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    ChEMBLTargetGoldSchemaV34,
    ChEMBLTargetGoldSchemaV35,
    target_v31_schema_hash,
    target_v32_schema_hash,
    target_v33_schema_hash,
    target_v34_schema_hash,
    target_v35_schema_hash,
)
from bioetl.domain.entities.chembl_structures_foundation import Target
from bioetl.domain.entities.chembl_target_classification import (
    TargetV31,
    TargetV32,
    TargetV33,
    TargetV34,
    TargetV35,
    TargetV36,
    TargetV37,
    TargetV40,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchema,
    TargetSchemaV31,
    TargetSchemaV32,
    TargetSchemaV33,
    TargetSchemaV34,
    TargetSchemaV35,
    TargetSchemaV36,
    TargetSchemaV37,
    TargetSchemaV40,
    build_target_effective_subclass_model,
    build_target_enzyme_subclass_model,
)

ChEMBLTargetGoldSchemaV36 = cast(
    type[ChEMBLTargetGoldSchema],
    build_target_enzyme_subclass_model(
        ChEMBLTargetGoldSchemaV35, "ChEMBLTargetGoldSchemaV36", __name__
    ),
)


def target_v36_schema_hash() -> str:
    """Fingerprint the ChEMBL Target Gold 3.6.0 contract."""
    return gold_target_contract_hash(ChEMBLTargetGoldSchemaV36)


ChEMBLTargetGoldSchemaV37 = cast(
    type[ChEMBLTargetGoldSchema],
    build_target_effective_subclass_model(
        ChEMBLTargetGoldSchemaV35, "ChEMBLTargetGoldSchemaV37", __name__
    ),
)


def target_v37_schema_hash() -> str:
    """Fingerprint the ChEMBL Target Gold 3.7.0 contract."""
    return gold_target_contract_hash(ChEMBLTargetGoldSchemaV37)


ChEMBLTargetGoldSchemaV40 = cast(
    type[ChEMBLTargetGoldSchema],
    build_target_effective_subclass_model(
        ChEMBLTargetGoldSchemaV35,
        "ChEMBLTargetGoldSchemaV40",
        __name__,
        projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
        owner_layer="target_gold",
    ),
)


def target_v40_schema_hash() -> str:
    """Fingerprint the ChEMBL Target Gold 4.0.0 contract."""
    return gold_target_contract_hash(ChEMBLTargetGoldSchemaV40)


__all__ = [
    "ChEMBLTargetGoldSchema",
    "ChEMBLTargetGoldSchemaV31",
    "ChEMBLTargetGoldSchemaV32",
    "ChEMBLTargetGoldSchemaV33",
    "ChEMBLTargetGoldSchemaV34",
    "ChEMBLTargetGoldSchemaV35",
    "ChEMBLTargetGoldSchemaV36",
    "ChEMBLTargetGoldSchemaV37",
    "ChEMBLTargetGoldSchemaV40",
    "Target",
    "TargetSchema",
    "TargetSchemaV31",
    "TargetSchemaV32",
    "TargetSchemaV33",
    "TargetSchemaV34",
    "TargetSchemaV35",
    "TargetSchemaV36",
    "TargetSchemaV37",
    "TargetSchemaV40",
    "TargetV31",
    "TargetV32",
    "TargetV33",
    "TargetV34",
    "TargetV35",
    "TargetV36",
    "TargetV37",
    "TargetV40",
    "target_v31_schema_hash",
    "target_v32_schema_hash",
    "target_v33_schema_hash",
    "target_v34_schema_hash",
    "target_v35_schema_hash",
    "target_v36_schema_hash",
    "target_v37_schema_hash",
    "target_v40_schema_hash",
]
