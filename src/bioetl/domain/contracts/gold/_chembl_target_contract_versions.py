"""Build the additive ChEMBL Gold target contracts and fingerprint their schemas."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import cast

import pandera.pandas as pa

from bioetl.domain.schemas.chembl.target import (
    build_target_classification_detail_model,
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.domain.types import JsonDict


def build_gold_target_contract_versions(
    base: type[pa.DataFrameModel], module: str
) -> tuple[type[pa.DataFrameModel], ...]:
    """Build V32–V35 with the owning module identity and unchanged ancestry."""

    ChEMBLTargetGoldSchemaV32 = build_target_classification_detail_model(
        base,
        "ChEMBLTargetGoldSchemaV32",
        "Additive 3.2.0 detail. Existing V31 columns stay nullable strings.",
        module,
    )

    ChEMBLTargetGoldSchemaV33 = build_target_classification_scalar_model(
        ChEMBLTargetGoldSchemaV32, "ChEMBLTargetGoldSchemaV33", module
    )

    ChEMBLTargetGoldSchemaV34 = build_target_classification_subclass_model(
        ChEMBLTargetGoldSchemaV33, "ChEMBLTargetGoldSchemaV34", module
    )

    ChEMBLTargetGoldSchemaV35 = build_target_ec_model(
        ChEMBLTargetGoldSchemaV34, "ChEMBLTargetGoldSchemaV35", module
    )

    return (
        ChEMBLTargetGoldSchemaV32,
        ChEMBLTargetGoldSchemaV33,
        ChEMBLTargetGoldSchemaV34,
        ChEMBLTargetGoldSchemaV35,
    )


def gold_target_contract_hash(schema: type[pa.DataFrameModel]) -> str:
    """Fingerprint the exact JSON representation exposed by a Gold target contract."""
    rendered = cast(Callable[[], JsonDict], schema.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()
