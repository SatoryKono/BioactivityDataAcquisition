"""Bind CompositeRuntimePolicy constants for storage validators."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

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
    TARGET_GOLD_PAIRS,
    target_classification_fields_for_version,
)
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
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


def _composite_target_section(payload: JsonDict) -> JsonDict | None:
    composite = payload.get("composite")
    if not isinstance(composite, dict) or composite.get("name") != "composite_target":
        return None
    return composite


def _is_legacy_gold_declaration(declared: object) -> bool:
    return declared not in (None, "1.7.0", "2.0.0")


def _expected_paired_gold_contract(
    classification: Any,  # Any: classification object is loaded from pipeline config
) -> object | None:
    if classification.mode == "enrich" and classification.table_contract in {
        "3.7.0",
        "4.0.0",
    }:
        return TARGET_GOLD_PAIRS[classification.table_contract]
    return None


def bind_target_gold_contract(payload: JsonDict, path: Path) -> None:
    """Derive the paired target Gold contract from the same configuration root."""
    composite = _composite_target_section(payload)
    if composite is None:
        return
    declared = composite.get("gold_contract_version")
    root = path.parent.parent
    target_config_path = root / "entities/chembl/target.yaml"
    legacy = _is_legacy_gold_declaration(declared)
    if legacy and not target_config_path.is_file():
        return
    if not target_config_path.is_file():
        raise ValueError(
            "composite_target requires entities/chembl/target.yaml in the same "
            f"configuration root for the derived or declared Gold contract: {target_config_path}"
        )
    classification = load_pipeline_config_from_root(
        "chembl_target", configs_root=root
    ).target_classification
    if legacy and classification.table_contract != "4.0.0":
        return
    expected = _expected_paired_gold_contract(classification)
    if declared is not None and declared != expected:
        raise ValueError(
            "declared Composite Gold contract disagrees with the paired chembl_target"
        )
    if expected is not None:
        composite["gold_contract_version"] = expected


__all__ = ["bind_target_gold_contract", "build_composite_runtime_policy"]
