"""Prepared Composite Gold contract for scoped target subclass decisions."""

from __future__ import annotations

from typing import ClassVar

import pandera.pandas as pa

from bioetl.domain.contracts.gold.composite_target_v130 import (
    CompositeTargetGoldSchemaV130,
)
from bioetl.domain.schemas.chembl.target import (
    build_target_classification_subclass_model,
)

Series = pa.typing.Series


class _CompositeTargetOfficialSubclasses(CompositeTargetGoldSchemaV130):
    """Carry the two official arrays alongside the inherited set of paths."""

    _gold_contract_version: ClassVar[str] = "1.4.0"

    iuphar_family_ids: Series[str] = pa.Field(
        nullable=True, canonical_classification_detail="iuphar_family_ids"
    )
    iuphar_subclasses: Series[str] = pa.Field(
        nullable=True, canonical_classification_detail="iuphar_subclasses"
    )

    @classmethod
    def build_schema_(cls, **kwargs: object) -> pa.DataFrameSchema:
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": cls._gold_contract_version}
        return schema


CompositeTargetGoldSchemaV140 = build_target_classification_subclass_model(
    _CompositeTargetOfficialSubclasses, "CompositeTargetGoldSchemaV140", __name__
)
