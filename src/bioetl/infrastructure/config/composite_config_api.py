"""Canonical composite-config loading flow owned by infrastructure/config."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import yaml
from pandera.pandas import DataFrameModel
from pydantic import ValidationError

from bioetl.domain.composite import CompositeConfig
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
from bioetl.domain.types import JsonDict
from bioetl.infrastructure.config._composite_config_paths import (
    DEFAULT_COMPOSITE_CONFIG_DIR,
    list_composite_config_names,
    resolve_composite_config_dir,
    resolve_composite_config_path,
)
from bioetl.infrastructure.config._composite_dq_externalization import (
    merge_external_dq_overrides,
)
from bioetl.infrastructure.config._composite_gold_schema_registry import (
    DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY,
    resolve_composite_target_gold_schema,
)
from bioetl.infrastructure.config._composite_shared_policy_externalization import (
    merge_external_shared_policy,
)
from bioetl.infrastructure.schemas.composite_config import (
    validate_composite_config_payload,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.storage.target_migration_composite import (
        CompositeRuntimePolicy,
    )

__all__ = [
    "DEFAULT_COMPOSITE_CONFIG_DIR",
    "DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY",
    "build_composite_runtime_policy",
    "list_composite_config_names",
    "load_composite_config",
    "resolve_composite_config_dir",
    "resolve_composite_config_path",
    "resolve_composite_gold_schema",
]


class _CompositeConfigSchema(Protocol):
    def to_domain(self) -> CompositeConfig: ...


ConfigPayloadValidator = Callable[[JsonDict], _CompositeConfigSchema]
DQOverrideMerger = Callable[[dict[str, object], Path], None]
SharedPolicyMerger = Callable[[dict[str, object], Path], None]


def resolve_composite_gold_schema(
    composite_name: str,
    *,
    schema_registry: Mapping[str, type] | None = None,
    version: str | None = None,
) -> type | None:
    """Resolve by name, or select an explicit target contract version.

    Custom unversioned registries cannot safely resolve a versioned request.
    """
    key = composite_name.removeprefix("composite_")
    if version is not None:
        if key != "target":
            raise ValueError(f"versioned composite Gold schema unsupported: {key}")
        if (
            schema_registry is not None
            and schema_registry is not DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY
        ):
            raise ValueError("custom composite Gold registries are not version-aware")
        return resolve_composite_target_gold_schema(version)
    registry = schema_registry or DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY
    return registry.get(key)


def build_composite_runtime_policy() -> CompositeRuntimePolicy:
    """Bind trusted Composite classification constants for storage validators."""
    # Local import keeps config free of a storage module edge at import time.
    from bioetl.infrastructure.storage.target_migration_composite import (
        CompositeRuntimePolicy as runtime_policy_cls,
    )

    silver = target_classification_fields_for_version("3.3.0")
    gold = COMPOSITE_CLASSIFICATION_V12_FIELDS
    schema_cls = resolve_composite_gold_schema("target", version="1.2.0")
    if schema_cls is None:
        raise ValueError("composite target Gold schema 1.2.0 is required")
    schema = cast(type[DataFrameModel], schema_cls).to_schema()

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


def load_composite_config(
    name: str,
    *,
    config_dir: Path | None = None,
    configs_root: Path | None = None,
    validate_payload: ConfigPayloadValidator = validate_composite_config_payload,
    dq_override_merger: DQOverrideMerger = merge_external_dq_overrides,
    shared_policy_merger: SharedPolicyMerger = merge_external_shared_policy,
) -> CompositeConfig:
    """Load, merge, and validate composite pipeline configuration from YAML."""
    config_path = resolve_composite_config_path(
        name,
        config_dir=config_dir,
        configs_root=configs_root,
    )

    with config_path.open(encoding="utf-8") as config_file:
        raw_payload = yaml.safe_load(config_file)

    if not isinstance(raw_payload, dict):
        raise ValueError(
            f"Invalid composite config '{name}': expected top-level mapping in YAML"
        )

    mutable_payload = cast(JsonDict, raw_payload)
    shared_policy_merger(mutable_payload, config_path)
    dq_override_merger(mutable_payload, config_path)

    try:
        schema = validate_payload(mutable_payload)
        return schema.to_domain()
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid composite config '{name}': {error}") from error
