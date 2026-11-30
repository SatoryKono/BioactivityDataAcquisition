"""V33 scalar Pandera builder for IUPHAR family/type column pairs."""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
from pandera.typing import Series

__all__ = ["build_target_classification_scalar_model"]


def build_target_classification_scalar_model(
    base: type[pa.DataFrameModel], name: str, module: str
) -> type[pa.DataFrameModel]:
    """Add V33 scalar columns and enforce atomic family/type pairs."""

    @pa.dataframe_check
    def scalar_pairs(_cls: type, frame: pd.DataFrame) -> pd.Series:
        family = frame["iuphar_family_name"].notna()
        family_id = frame["iuphar_family_id"].notna()
        type_name = frame["iuphar_type_name"].notna()
        type_index = frame["iuphar_type_index"].notna()
        return (family == family_id) & (type_name == type_index)

    fields = (
        "iuphar_family_name",
        "iuphar_family_id",
        "iuphar_type_name",
        "iuphar_type_index",
    )
    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(fields, Series[str]),
        "__module__": module,
        "scalar_pairs": scalar_pairs,
    }
    for field in fields:
        namespace[field] = pa.Field(nullable=True, str_matches=r"^\S(?:.*\S)?$")
    return type(name, (base,), namespace)
