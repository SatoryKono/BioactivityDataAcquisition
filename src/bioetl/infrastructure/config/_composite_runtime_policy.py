"""Bind CompositeRuntimePolicy constants for storage validators."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from pandera.pandas import DataFrameModel

from bioetl.domain.composite.enriched_target_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
    COMPOSITE_CLASSIFICATION_V12_FIELDS,
    TARGET_CLASSIFICATION_V33_FIELDS,
    composite_classification_row_id,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    TARGET_ID_COLUMNS,
    composite_target_classification_hash,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.storage.target_migration_composite import (
        CompositeRuntimePolicy,
    )


def build_composite_runtime_policy() -> CompositeRuntimePolicy:
    """Bind trusted Composite classification constants for storage validators."""
    from bioetl.infrastructure.storage.target_migration_composite import (
        CompositeRuntimePolicy as runtime_policy_cls,
    )

    silver = target_classification_fields_for_version("3.3.0")
    gold = COMPOSITE_CLASSIFICATION_V12_FIELDS
    schema = cast(
        type[DataFrameModel], resolve_composite_target_gold_schema("1.2.0")
    ).to_schema()

    def source_fields(profile: str) -> frozenset[str]:
        version = "3.1.0" if profile == "V31" else "3.2.0"
        return frozenset(target_classification_fields_for_version(version))

    return runtime_policy_cls(
        SOURCE_HASH_FIELD,
        TARGET_ID_COLUMNS,
        composite_target_classification_hash,
        COMPOSITE_CLASSIFICATION_OWNER,
        silver,
        gold,
        TARGET_CLASSIFICATION_V33_FIELDS,
        source_fields,
        lambda frame: schema.validate(frame, lazy=True),
        lambda frame: schema.select_columns(list(gold)).validate(frame, lazy=True),
        composite_classification_row_id,
    )


__all__ = ["build_composite_runtime_policy"]
