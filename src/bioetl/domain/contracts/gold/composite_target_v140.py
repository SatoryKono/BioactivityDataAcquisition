"""Prepared Composite Gold contract for scoped target subclass decisions."""

from __future__ import annotations

from bioetl.domain.contracts.gold.composite_target_v130 import (
    _CompositeTargetOfficialSubclasses,
)
from bioetl.domain.schemas.chembl.target import (
    build_target_classification_subclass_model,
)

CompositeTargetGoldSchemaV140 = build_target_classification_subclass_model(
    _CompositeTargetOfficialSubclasses, "CompositeTargetGoldSchemaV140", __name__
)
