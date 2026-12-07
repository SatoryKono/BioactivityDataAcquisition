"""Shared additive target schema factories for the writer and Gold contracts."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
)

Series = pa.typing.Series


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
        match = frame["iuphar_match_status"]
        identity = frame["iuphar_target_id"].notna()
        annotation = frame["iuphar_annotation_status"].notna()
        return (
            (family == family_id)
            & (type_name == type_index)
            & match.eq("matched").fillna(False).eq(identity)
            & (~annotation | (match.eq("matched") & identity))
        ).fillna(False)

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


def _check_target_rows(
    frame: pd.DataFrame, predicate: Callable[[Mapping[str, object]], bool]
) -> pd.Series:
    records = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
    return pd.Series((predicate(row) for row in records), index=frame.index, dtype=bool)


def build_target_classification_subclass_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
) -> type[pa.DataFrameModel]:
    """Share the same nullable fields and cross-column DQ across both writers."""

    @pa.dataframe_check
    def subclass_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        from bioetl.domain.normalization.target_subclass_decision import (
            valid_subclass_decision,
        )

        return _check_target_rows(frame, valid_subclass_decision)

    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(TARGET_CLASSIFICATION_V34_FIELDS, Series[str]),
        "__module__": module,
        "__doc__": "Nullable working subclass, subgroup, decision status and canonical provenance.",
        "subclass_decision": subclass_decision,
    }
    for field_name in TARGET_CLASSIFICATION_V34_FIELDS:
        namespace[field_name] = pa.Field(nullable=True)
    return type(name, (base,), namespace)


def build_target_ec_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
    *,
    gold_contract_version: str | None = None,
) -> type[pa.DataFrameModel]:
    """Add the independent nullable EC axis and validate its source-scoped evidence."""

    @pa.dataframe_check
    def ec_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        from bioetl.domain.normalization.target_ec_decision import valid_ec_decision

        return _check_target_rows(frame, valid_ec_decision)

    fields = TARGET_CLASSIFICATION_V35_FIELDS
    namespace: dict[str, object] = {
        "__annotations__": dict.fromkeys(fields, Series[str]),
        "__module__": module,
        "__doc__": "Scoped EC groups, assignment status and canonical source evidence.",
        "ec_decision": ec_decision,
        **{field: pa.Field(nullable=True) for field in fields},
    }
    if gold_contract_version is not None:
        namespace["_gold_contract_version"] = gold_contract_version
    return type(name, (base,), namespace)
