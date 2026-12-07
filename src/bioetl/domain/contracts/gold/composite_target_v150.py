"""Prepared Composite Gold contract for the independent EC catalytic axis."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_target_v140 import (
    CompositeTargetGoldSchemaV140,
)
from bioetl.domain.schemas.chembl.target import build_target_ec_model

CompositeTargetGoldSchemaV150 = build_target_ec_model(
    CompositeTargetGoldSchemaV140,
    "CompositeTargetGoldSchemaV150",
    __name__,
    gold_contract_version="1.5.0",
)
