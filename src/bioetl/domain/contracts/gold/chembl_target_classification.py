"""Strict Gold contracts 3.1.0–3.5.0; the legacy 3.0.0 model remains available."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import cast

from bioetl.domain.contracts.gold._chembl_target_lookup_schemas import (
    ChEMBLTargetGoldSchema,
    ChEMBLTargetGoldSchemaV31,
    ChEMBLTargetGoldSchemaV32,
    ChEMBLTargetGoldSchemaV33,
    ChEMBLTargetGoldSchemaV34,
    ChEMBLTargetGoldSchemaV35,
)
from bioetl.domain.entities.chembl_structures_foundation import Target
from bioetl.domain.entities.chembl_target_classification import (
    TargetV31,
    TargetV32,
    TargetV33,
    TargetV34,
    TargetV35,
)
from bioetl.domain.schemas.chembl.target import (
    TargetSchema,
    TargetSchemaV31,
    TargetSchemaV32,
    TargetSchemaV33,
    TargetSchemaV34,
    TargetSchemaV35,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.domain.types import JsonDict


def target_v31_schema_hash() -> str:
    """Return the semantic hash of the standalone target Gold 3.1.0 schema."""
    rendered = cast(Callable[[], JsonDict], ChEMBLTargetGoldSchemaV31.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


def target_v32_schema_hash() -> str:
    """Return the semantic hash of the standalone target Gold 3.2.0 schema."""
    rendered = cast(Callable[[], JsonDict], ChEMBLTargetGoldSchemaV32.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


def target_v33_schema_hash() -> str:
    """Return the semantic hash of the standalone target Gold 3.3.0 schema."""
    rendered = cast(Callable[[], JsonDict], ChEMBLTargetGoldSchemaV33.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


def target_v34_schema_hash() -> str:
    """Return the semantic hash of the standalone target Gold 3.4.0 schema."""
    rendered = cast(Callable[[], JsonDict], ChEMBLTargetGoldSchemaV34.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


def target_v35_schema_hash() -> str:
    """Return the semantic hash of the standalone target Gold 3.5.0 schema."""
    rendered = cast(Callable[[], JsonDict], ChEMBLTargetGoldSchemaV35.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()


__all__ = [
    "ChEMBLTargetGoldSchema",
    "ChEMBLTargetGoldSchemaV31",
    "ChEMBLTargetGoldSchemaV32",
    "ChEMBLTargetGoldSchemaV33",
    "ChEMBLTargetGoldSchemaV34",
    "ChEMBLTargetGoldSchemaV35",
    "Target",
    "TargetSchema",
    "TargetSchemaV31",
    "TargetSchemaV32",
    "TargetSchemaV33",
    "TargetSchemaV34",
    "TargetSchemaV35",
    "TargetV31",
    "TargetV32",
    "TargetV33",
    "TargetV34",
    "TargetV35",
    "target_v31_schema_hash",
    "target_v32_schema_hash",
    "target_v33_schema_hash",
    "target_v34_schema_hash",
    "target_v35_schema_hash",
]
