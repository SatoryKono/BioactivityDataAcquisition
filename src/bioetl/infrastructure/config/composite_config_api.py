"""Canonical composite-config loading flow owned by infrastructure/config."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol, cast

import yaml
from pydantic import ValidationError

from bioetl.domain.composite import CompositeConfig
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
from bioetl.infrastructure.config._composite_runtime_policy import (
    build_composite_runtime_policy,
)
from bioetl.infrastructure.config._composite_shared_policy_externalization import (
    merge_external_shared_policy,
)
from bioetl.infrastructure.config.pipeline_config_api import (
    load_pipeline_config_from_root,
)
from bioetl.infrastructure.schemas.composite_config import (
    validate_composite_config_payload,
)

__all__ = [
    "DEFAULT_COMPOSITE_CONFIG_DIR",
    "DEFAULT_COMPOSITE_GOLD_SCHEMA_REGISTRY",
    "build_composite_runtime_policy",
    "list_composite_config_names",
    "load_composite_config",
    "merge_external_dq_overrides",
    "merge_external_shared_policy",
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
    _bind_target_gold_contract(mutable_payload, config_path)

    try:
        return validate_payload(mutable_payload).to_domain()
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid composite config '{name}': {error}") from error


def _bind_target_gold_contract(payload: JsonDict, path: Path) -> None:
    """Derive the paired target Gold contract from the same configuration root."""
    composite = payload.get("composite")
    if not isinstance(composite, dict) or composite.get("name") != "composite_target":
        return
    if "gold_contract_version" in composite:
        return
    root = path.parent.parent
    if not (root / "entities/chembl/target.yaml").is_file():
        return
    classification = load_pipeline_config_from_root(
        "chembl_target", configs_root=root
    ).target_classification
    if (classification.mode, classification.table_contract) == ("enrich", "3.7.0"):
        composite["gold_contract_version"] = "1.7.0"
