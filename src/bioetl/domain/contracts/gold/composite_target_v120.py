"""Opt-in version 1.2 composite target Gold contract."""

from __future__ import annotations

from typing import cast

import pandera.pandas as pa

from bioetl.domain.contracts.gold.composite_bioassay import CompositeTargetGoldSchema

DataFrame = pa.typing.DataFrame
Series = pa.typing.Series

_NONBLANK_PATTERN = r".*\S.*"


class CompositeTargetGoldSchemaV120(CompositeTargetGoldSchema):
    """Opt-in 1.2 contract; all classification columns are explicitly present."""

    iuphar_target_id: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_class: Series[str] = pa.Field(nullable=True)
    iuphar_match_status: Series[str] = pa.Field(
        nullable=True,
        isin=[
            "matched",
            "ambiguous",
            "identity_conflict",
            "insufficient_input",
            "source_unavailable",
            "not_found",
            "contract_error",
        ],
    )
    iuphar_annotation_status: Series[str] = pa.Field(
        nullable=True,
        isin=["available", "partial", "unmapped_type", "conflicting", "not_available"],
    )
    local_class: Series[str] = pa.Field(nullable=True)
    effective_class: Series[str] = pa.Field(nullable=True)
    effective_source: Series[str] = pa.Field(
        nullable=True,
        isin=["iuphar_normalized", "local_rule", "ec_rule", "keyword_rule", "none"],
    )
    decision_status: Series[str] = pa.Field(
        nullable=True, isin=["resolved", "requires_review", "unresolved"]
    )
    target_class_profile_sha256: Series[str] = pa.Field(
        nullable=True, str_matches=r"^[0-9a-f]{64}$"
    )
    iuphar_family_name: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_family_id: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_type_name: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )
    iuphar_type_index: Series[str] = pa.Field(
        nullable=True, str_matches=_NONBLANK_PATTERN
    )

    @classmethod
    def build_schema_(cls, **kwargs: object) -> pa.DataFrameSchema:
        schema = super().build_schema_(**kwargs)
        schema.metadata = {"contract_version": "1.2.0"}
        return schema

    @pa.dataframe_check
    @classmethod
    def paired_reference_annotations(
        cls, frame: DataFrame[CompositeTargetGoldSchemaV120]
    ) -> Series[bool]:
        """Require atomic pairs independently of identity and direct annotation."""
        family = frame.iuphar_family_name.notna()
        kind = frame.iuphar_type_name.notna()
        matched = frame.iuphar_match_status.eq("matched").fillna(False)
        return cast(
            Series[bool],
            (family == frame.iuphar_family_id.notna())
            & (kind == frame.iuphar_type_index.notna())
            & (matched == frame.iuphar_target_id.notna())
            & (frame.iuphar_annotation_status.isna() | matched)
            & (frame.iuphar_class.isna() | matched),
        )


def build_composite_target_channel_priority_model(
    base: type[pa.DataFrameModel], module: str
) -> type[pa.DataFrameModel]:
    """Extend only the V200 base with the exact RF-117 source invariant."""
    from bioetl.domain.normalization.target_channel_priority import (
        CHANNEL_PRIORITY_SOURCE,
        V200_EFFECTIVE_SOURCES,
        valid_channel_priority,
    )

    @pa.dataframe_check
    def channel_priority(
        _cls: type, frame: DataFrame[CompositeTargetGoldSchemaV120]
    ) -> Series[bool]:
        mask = frame["effective_source"].eq(CHANNEL_PRIORITY_SOURCE).fillna(False)
        result = mask.astype(bool).rename(None)
        result[:] = True
        if mask.any():
            selected = frame.loc[mask].astype(object)
            records = selected.where(selected.notna(), None).to_dict(orient="records")
            result.loc[mask] = [valid_channel_priority(row) for row in records]
        return cast("Series[bool]", result)

    return type(
        "_CompositeTargetGoldPriorityV200",
        (base,),
        {
            "__module__": module,
            "__annotations__": {"effective_source": Series[str]},
            "effective_source": pa.Field(
                nullable=True, isin=list(V200_EFFECTIVE_SOURCES)
            ),
            "channel_priority": channel_priority,
        },
    )
