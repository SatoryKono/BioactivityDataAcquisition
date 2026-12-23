"""Composite Gold contract for EC- and family-derived effective subclasses."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_target_v120 import (
    build_composite_target_channel_priority_model,
)
from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.schemas.chembl.target import build_target_effective_subclass_model

CompositeTargetGoldSchemaV200 = build_target_effective_subclass_model(
    build_composite_target_channel_priority_model(
        CompositeTargetGoldSchemaV150, __name__
    ),
    "CompositeTargetGoldSchemaV200",
    __name__,
    gold_contract_version="2.0.0",
    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
    owner_layer="composite_gold_classification_projection",
)
