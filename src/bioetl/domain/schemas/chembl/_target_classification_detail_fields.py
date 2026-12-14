"""Own the shared Pandera builders for additive target classification schemas."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

import pandas as pd
import pandera.pandas as pa

from bioetl.domain.config.target_classification import (
    TARGET_CLASSIFICATION_V34_FIELDS,
    TARGET_CLASSIFICATION_V35_FIELDS,
)
from bioetl.domain.normalization.target_classification_values import (
    detail_is_canonical,
)
from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    ENZYME_SUBCLASS_PROJECTION_VERSION,
)

Series = pa.typing.Series

DETAIL_FIELD_SPECS: tuple[tuple[str, str], ...] = (
    ("iuphar_type_raw", "Raw IUPHAR source type. Null means not computed."),
    (
        "iuphar_source_completeness",
        "typed, family_only, source_unavailable or unannotated.",
    ),
    ("iuphar_family_ids", "Canonical JSON set of IUPHAR family ids."),
    ("iuphar_subclasses", "Canonical JSON set of IUPHAR subclasses."),
    ("iuphar_family_paths", "Canonical JSON set of {family_id, root_to_leaf}."),
    ("local_status", "Local-rule status. Null means not computed."),
    ("local_subclasses", "Canonical JSON set of local subclasses."),
    ("local_rule_ids", "Canonical JSON set of local rule ids."),
    ("effective_subclasses", "Canonical JSON set of effective subclasses."),
    ("conflict_codes", "Canonical JSON set of conflict codes."),
    ("classification_evidence_refs", "Canonical JSON struct of evidence id sets."),
)

__all__ = [
    "DETAIL_FIELD_SPECS",
    "build_candidate_decision_model",
    "build_target_classification_detail_model",
    "build_target_classification_scalar_model",
    "build_target_classification_subclass_model",
    "build_target_ec_model",
    "build_target_enzyme_subclass_model",
    "register_canonical_classification_detail",
]


def register_canonical_classification_detail() -> None:
    """Register the 3.2.0 column check on the schema boundary, once."""
    if hasattr(pa.Check, "canonical_classification_detail"):
        return

    register = cast(
        Callable[[Callable[..., bool]], Callable[..., bool]],
        pa.extensions.register_check_method(
            statistics=["field_name"], check_type="element_wise"
        ),
    )

    @register
    def canonical_classification_detail(value: object, *, field_name: str) -> bool:
        return detail_is_canonical(field_name, value)


def _detail_field(name: str, description: str) -> object:
    return pa.Field(
        nullable=True,
        description=description,
        canonical_classification_detail=name,
    )


def build_target_classification_detail_model(
    base: type[pa.DataFrameModel],
    name: str,
    doc: str,
    module: str,
) -> type[pa.DataFrameModel]:
    """Add the shared detail columns after the columns of ``base``."""
    annotations: dict[str, object] = {}
    namespace: dict[str, object] = {
        "__annotations__": annotations,
        "__module__": module,
        "__doc__": doc,
    }
    for field_name, description in DETAIL_FIELD_SPECS:
        annotations[field_name] = Series[str]
        namespace[field_name] = _detail_field(field_name, description)
    model = type(name, (base,), namespace)
    if not issubclass(model, pa.DataFrameModel):
        raise TypeError("detail schema must be a Pandera model")
    return model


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


def build_target_effective_subclass_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
    *,
    gold_contract_version: str | None = None,
    projection_version: str | None = None,
) -> type[pa.DataFrameModel]:
    """Require a complete versioned effective Enzyme and Transporter decision."""
    from bioetl.domain.normalization.target_composite_gold_validation import (
        valid_projected_effective_subclasses,
    )
    from bioetl.domain.normalization.target_effective_subclass import (
        EFFECTIVE_SUBCLASS_MARKER,
        EFFECTIVE_SUBCLASS_VERSION,
        valid_effective_subclasses,
    )
    from bioetl.domain.normalization.target_effective_subclass_v4 import (
        EFFECTIVE_SUBCLASS_V4_POLICY_FIELD,
        EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
        EFFECTIVE_SUBCLASS_V4_VERSION,
    )

    version = projection_version or EFFECTIVE_SUBCLASS_VERSION
    validate = (
        valid_projected_effective_subclasses
        if gold_contract_version is not None
        else valid_effective_subclasses
    )

    @pa.dataframe_check
    def effective_subclass(_cls: type, frame: pd.DataFrame) -> pd.Series:
        return _check_target_rows(
            frame, lambda row: validate(row, projection_version=version)
        )

    descriptions = {EFFECTIVE_SUBCLASS_MARKER: Series[str]}
    namespace: dict[str, object] = {
        "__annotations__": descriptions,
        "__module__": module,
        "__doc__": "Versioned effective Enzyme and Transporter subclasses.",
        "effective_subclass": effective_subclass,
        EFFECTIVE_SUBCLASS_MARKER: pa.Field(
            nullable=True,
            isin=[version],
            description="Version of the effective target subclass projection.",
        ),
    }
    if version == EFFECTIVE_SUBCLASS_V4_VERSION:
        descriptions[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD] = Series[str]
        namespace[EFFECTIVE_SUBCLASS_V4_POLICY_FIELD] = pa.Field(
            nullable=False,
            isin=[EFFECTIVE_SUBCLASS_V4_POLICY_SHA256],
            description="SHA-256 of the pinned IUPHAR family catalog.",
        )
    if gold_contract_version is not None:
        # Keep the physical field order used by the Composite projection.
        namespace["__annotations__"] = {
            "effective_subclasses": Series[str],
            **descriptions,
        }
        namespace["effective_subclasses"] = _detail_field(
            "effective_subclasses", "Effective subclass as canonical JSON text."
        )
        namespace["_gold_contract_version"] = gold_contract_version
    return type(name, (base,), namespace)


def _check_target_rows(
    frame: pd.DataFrame, predicate: Callable[[Mapping[str, object]], bool]
) -> pd.Series:
    records = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
    return pd.Series((predicate(row) for row in records), index=frame.index, dtype=bool)


def build_candidate_decision_model(
    base: type[pa.DataFrameModel],
    accepted: Mapping[str, Mapping[str, str | None]],
) -> type[pa.DataFrameModel]:
    """Bind an isolated V37 Silver or Gold schema to a reference replay."""
    from bioetl.domain.normalization.target_effective_subclass import (
        valid_effective_subclasses,
    )

    expected = {target: dict(projection) for target, projection in accepted.items()}

    def matches(row: Mapping[str, object]) -> bool:
        decision = expected.get(str(row.get("target_id")))
        return decision is not None and valid_effective_subclasses(
            row, accepted=decision
        )

    @pa.dataframe_check
    def candidate_decision(_cls: type, frame: pd.DataFrame) -> pd.Series:
        return _check_target_rows(frame, matches)

    return type(
        f"{base.__name__}Candidate",
        (base,),
        {"__module__": __name__, "candidate_decision": candidate_decision},
    )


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


def build_target_enzyme_subclass_model(
    base: type[pa.DataFrameModel],
    name: str,
    module: str,
    *,
    gold_contract_version: str | None = None,
) -> type[pa.DataFrameModel]:
    """Enforce the EC-derived effective subclass only in the candidate contract."""

    @pa.dataframe_check
    def effective_enzyme_subclasses(_cls: type, frame: pd.DataFrame) -> pd.Series:
        from bioetl.domain.normalization.target_effective_enzyme_subclass import (
            valid_effective_enzyme_subclasses,
        )

        return _check_target_rows(frame, valid_effective_enzyme_subclasses)

    namespace: dict[str, object] = {
        "__annotations__": {"enzyme_subclass_projection_version": Series[str]},
        "__module__": module,
        "__doc__": "Versioned EC-derived effective subclasses for exact Enzyme rows.",
        "effective_enzyme_subclasses": effective_enzyme_subclasses,
        "enzyme_subclass_projection_version": pa.Field(
            nullable=True,
            isin=[ENZYME_SUBCLASS_PROJECTION_VERSION],
            description="Version of the EC-derived effective Enzyme subclass projection.",
        ),
    }
    if gold_contract_version is not None:
        namespace["__annotations__"] = {
            "effective_subclasses": Series[str],
            "enzyme_subclass_projection_version": Series[str],
        }
        namespace["effective_subclasses"] = _detail_field(
            "effective_subclasses", "Effective subclass as canonical JSON text."
        )
        namespace["_gold_contract_version"] = gold_contract_version
    return type(name, (base,), namespace)
