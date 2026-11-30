"""Shared target classification detail column specs and Pandera builders."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pandera.pandas as pa
from pandera.typing import Series

from bioetl.domain.normalization.target_classification_values import (
    detail_is_canonical,
)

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
    "build_target_classification_detail_model",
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
