"""Gold contract for ChEMBL subcellular fractions."""

from __future__ import annotations

import pandera.pandas as pa
from pandera.typing import Series

from bioetl.domain.contracts.gold._strict_gold_contract_schema import (
    CONTENT_HASH_HEX64_PATTERN,
    StrictGoldContractSchema,
)


class ChEMBLSubcellularFractionGoldSchema(StrictGoldContractSchema):
    """Gold schema for ChEMBL Subcellular Fraction entity.

    Derived entity: unique subcellular fractions extracted from Assay records.
    Creates a lookup/reference table for biological context normalization.

    Validates:
    - entity_id: Required, 16-char SHA256 prefix
    - subcellular_fraction: Required, non-empty
    - assay_count: Optional, non-negative
    - example_assay_chembl_id: Optional, CHEMBL format
    """

    __module__ = "bioetl.domain.contracts.gold._chembl_target_lookup_schemas"

    entity_id: Series[str] = pa.Field(nullable=False, str_matches=r"^[0-9a-f]{16}$")
    content_hash: Series[str] = pa.Field(
        nullable=False, str_matches=CONTENT_HASH_HEX64_PATTERN
    )
    subcellular_fraction: Series[str] = pa.Field(
        nullable=False,
        str_length={"min_value": 1, "max_value": 200},
        description="Subcellular fraction name",
    )
    assay_count: Series[float] = pa.Field(
        nullable=True,
        coerce=True,
        ge=0,
        description="Number of assays using this fraction",
    )
    example_assay_id: Series[str] = pa.Field(
        nullable=True, str_matches=r"^CHEMBL\d+$", description="Example assay ChEMBL ID"
    )
