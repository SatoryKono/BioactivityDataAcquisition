"""Composite Gold contract for EC- and family-derived effective subclasses."""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.contracts.gold.composite_target_v150 import (
    CompositeTargetGoldSchemaV150,
)
from bioetl.domain.normalization.target_channel_priority import (
    CHANNEL_PRIORITY_SOURCE,
    V200_EFFECTIVE_SOURCES,
    valid_channel_priority,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.schemas.chembl.target import build_target_effective_subclass_model


def _priority_model(base: type[pa.DataFrameModel]) -> type[pa.DataFrameModel]:
    """Extend only the V200 base with the exact RF-117 source invariant."""

    @pa.dataframe_check
    def channel_priority(_cls: type, frame: pd.DataFrame) -> pd.Series:
        mask = frame["effective_source"].eq(CHANNEL_PRIORITY_SOURCE).fillna(False)
        result = pd.Series(True, index=frame.index, dtype=bool)
        if not mask.any():
            return result
        selected = frame.loc[mask].astype(object)
        records = selected.where(selected.notna(), None).to_dict(orient="records")
        result.loc[mask] = [valid_channel_priority(row) for row in records]
        return result

    return type(
        "_CompositeTargetGoldPriorityV200",
        (base,),
        {
            "__module__": __name__,
            "__annotations__": {"effective_source": pa.typing.Series[str]},
            "effective_source": pa.Field(
                nullable=True, isin=list(V200_EFFECTIVE_SOURCES)
            ),
            "channel_priority": channel_priority,
        },
    )


CompositeTargetGoldSchemaV200 = build_target_effective_subclass_model(
    _priority_model(CompositeTargetGoldSchemaV150),
    "CompositeTargetGoldSchemaV200",
    __name__,
    gold_contract_version="2.0.0",
    projection_version=EFFECTIVE_SUBCLASS_V4_VERSION,
    owner_layer="composite_gold_classification_projection",
)
