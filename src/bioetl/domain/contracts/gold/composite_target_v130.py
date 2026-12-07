"""Opt-in Composite Target Gold contract with official IUPHAR family paths."""

from __future__ import annotations

import pandera.pandas as pa
from pandera.typing import Series

from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
from bioetl.domain.schemas.chembl._target_classification_detail_fields import (
    register_canonical_classification_detail,
)

register_canonical_classification_detail()


class CompositeTargetGoldSchemaV130(CompositeTargetGoldSchemaV120):
    """Retain canonical provider paths without expanding scalar family scope."""

    iuphar_family_paths: Series[str] = pa.Field(
        nullable=True,
        description="Canonical JSON set of {family_id, root_to_leaf}.",
        canonical_classification_detail="iuphar_family_paths",
    )

    @classmethod
    def build_schema_(cls, **kwargs: object) -> pa.DataFrameSchema:
        """Bind the prepared 1.3.0 identity to the inherited Gold schema."""
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": "1.3.0"}
        return schema
