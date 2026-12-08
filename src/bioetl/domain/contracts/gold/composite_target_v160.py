"""Prepared Composite Gold contract for versioned EC-derived Enzyme subclasses."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.schemas.chembl.target import build_target_enzyme_subclass_model

CompositeTargetGoldSchemaV160 = build_target_enzyme_subclass_model(
    CompositeTargetGoldSchemaV150,
    "CompositeTargetGoldSchemaV160",
    __name__,
    gold_contract_version="1.6.0",
)
