"""Strict Gold contracts 3.1.0 and 3.2.0; the legacy 3.0.0 model remains available."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import cast

import pandera.pandas as pa
from pandera.typing import Series

from bioetl.domain.config.target_classification import TARGET_CLASSIFICATION_V33_FIELDS
from bioetl.domain.contracts.gold._chembl_target_lookup_schemas import (
    ChEMBLTargetGoldSchema,
    ChEMBLTargetGoldSchemaV31,
    ChEMBLTargetGoldSchemaV32,
    target_v31_schema_hash,
    target_v32_schema_hash,
)
from bioetl.domain.entities.chembl_structures_foundation import Target
from bioetl.domain.entities.chembl_target_classification import (
    TargetV31,
    TargetV32,
    TargetV33,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchema,
    TargetSchemaV31,
    TargetSchemaV32,
    TargetSchemaV33,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.domain.types import JsonDict

ChEMBLTargetGoldSchemaV33 = type(
    "ChEMBLTargetGoldSchemaV33",
    (ChEMBLTargetGoldSchemaV32,),
    {
        "__module__": "bioetl.domain.contracts.gold._chembl_target_lookup_schemas",
        "__annotations__": dict.fromkeys(TARGET_CLASSIFICATION_V33_FIELDS, Series[str]),
        **{name: pa.Field(nullable=True) for name in TARGET_CLASSIFICATION_V33_FIELDS},
    },
)


def target_v33_schema_hash() -> str:
    rendered = cast("Callable[[], JsonDict]", ChEMBLTargetGoldSchemaV33.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


__all__ = [
    "ChEMBLTargetGoldSchema",
    "ChEMBLTargetGoldSchemaV31",
    "ChEMBLTargetGoldSchemaV32",
    "ChEMBLTargetGoldSchemaV33",
    "Target",
    "TargetSchema",
    "TargetSchemaV31",
    "TargetSchemaV32",
    "TargetSchemaV33",
    "TargetV31",
    "TargetV32",
    "TargetV33",
    "target_v31_schema_hash",
    "target_v32_schema_hash",
    "target_v33_schema_hash",
]
