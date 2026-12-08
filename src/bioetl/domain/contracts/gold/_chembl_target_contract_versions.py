"""Build the additive ChEMBL Gold target contracts and fingerprint their schemas."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import cast

from bioetl.domain.contracts.gold._strict_gold_contract_schema import (
    StrictGoldContractSchema,
)
from bioetl.domain.schemas.chembl.target import (
    build_target_classification_detail_model,
    build_target_classification_scalar_model,
    build_target_classification_subclass_model,
    build_target_ec_model,
    build_target_enzyme_subclass_model,
)
from bioetl.domain.transformations import canonical_json_dumps
from bioetl.domain.types import JsonDict


def build_gold_target_contract_versions(
    base: type[StrictGoldContractSchema], module: str
) -> tuple[type[StrictGoldContractSchema], ...]:
    """Build V32–V36 with the owning module identity and unchanged ancestry."""

    schema_v32 = build_target_classification_detail_model(
        base,
        "ChEMBLTargetGoldSchemaV32",
        "Additive 3.2.0 detail. Existing V31 columns stay nullable strings.",
        module,
    )

    schema_v33 = build_target_classification_scalar_model(
        schema_v32, "ChEMBLTargetGoldSchemaV33", module
    )

    schema_v34 = build_target_classification_subclass_model(
        schema_v33, "ChEMBLTargetGoldSchemaV34", module
    )

    schema_v35 = build_target_ec_model(schema_v34, "ChEMBLTargetGoldSchemaV35", module)

    schema_v36 = build_target_enzyme_subclass_model(
        schema_v35, "ChEMBLTargetGoldSchemaV36", module
    )
    # Every builder derives from the provided strict schema without changing its tail.
    return cast(
        tuple[type[StrictGoldContractSchema], ...],
        (schema_v32, schema_v33, schema_v34, schema_v35, schema_v36),
    )


def gold_target_contract_hash(schema: type[StrictGoldContractSchema]) -> str:
    """Fingerprint the exact JSON representation exposed by a Gold target contract."""
    rendered = cast(Callable[[], JsonDict], schema.to_json_schema)
    return hashlib.sha256(canonical_json_dumps(rendered()).encode("utf-8")).hexdigest()
