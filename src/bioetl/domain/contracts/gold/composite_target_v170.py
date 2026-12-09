"""Composite Gold contract for complete effective target subclasses."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.schemas.chembl.target import build_target_effective_subclass_model

CompositeTargetGoldSchemaV170 = build_target_effective_subclass_model(
    CompositeTargetGoldSchemaV150,
    "CompositeTargetGoldSchemaV170",
    __name__,
    gold_contract_version="1.7.0",
)
