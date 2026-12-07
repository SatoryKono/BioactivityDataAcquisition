"""Opt-in Composite Target Gold contract with official IUPHAR family paths."""

from __future__ import annotations

from typing import ClassVar

import pandera.pandas as pa

from bioetl.domain.contracts.gold.composite_target_v120 import (
    CompositeTargetGoldSchemaV120,
)
from bioetl.domain.schemas.chembl.target import (
    register_canonical_classification_detail,
)

Series = pa.typing.Series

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
        """Stamp the schema with its existing 1.4.0 contract identity."""
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": cls._gold_contract_version}
        return schema
