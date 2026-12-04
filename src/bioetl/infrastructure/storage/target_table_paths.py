"""Resolve physical target Silver/Gold table paths without composition imports."""

from __future__ import annotations

from pathlib import Path

from bioetl.infrastructure.config.converters import yaml_config_to_domain
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.schemas.pipeline_config import (
    PipelineYamlConfig,
    SinkLayerConfig,
)
from bioetl.infrastructure.storage.delta.path_layout import (
    has_provider_entity_suffix,
    resolve_delta_writer_base_path,
)
from bioetl.infrastructure.storage.delta.table_ops import resolve_delta_table_path


def _rebase_local_data_path(configured: Path, layer_root: Path) -> Path:
    prefix = ("data", "output", layer_root.name)
    if layer_root.parent.name == "output" and configured.parts[:3] == prefix:
        return layer_root.joinpath(*configured.parts[3:])
    return configured


def _resolve_layer_path(
    layer_config: SinkLayerConfig | None,
    default_path: Path,
    use_yaml_paths: bool,
) -> Path:
    if use_yaml_paths and layer_config and layer_config.path:
        return _rebase_local_data_path(Path(layer_config.path), default_path)
    return default_path


def _resolve_storage_paths(
    settings: Settings,
    bronze_config: SinkLayerConfig | None,
    silver_config: SinkLayerConfig | None,
    gold_config: SinkLayerConfig | None,
) -> tuple[bool, Path, Path, Path]:
    use_yaml_paths = not settings.test_mode
    return (
        use_yaml_paths,
        _resolve_layer_path(bronze_config, settings.bronze_path, use_yaml_paths),
        _resolve_layer_path(silver_config, settings.silver_path, use_yaml_paths),
        _resolve_layer_path(gold_config, settings.gold_path, use_yaml_paths),
    )


def _flat_structure_flags(
    *,
    bronze_config: SinkLayerConfig | None,
    silver_config: SinkLayerConfig | None,
    gold_config: SinkLayerConfig | None,
    use_yaml_paths: bool,
) -> tuple[bool, bool, bool]:
    return (
        (bronze_config.flat_structure if bronze_config else False) and use_yaml_paths,
        (silver_config.flat_structure if silver_config else False) and use_yaml_paths,
        (gold_config.flat_structure if gold_config else False) and use_yaml_paths,
    )


def _writer_flat_structure(
    resolved_path: Path,
    *,
    provider: str,
    entity_type: str,
    flat_structure: bool,
) -> bool:
    if not flat_structure:
        return False
    return not has_provider_entity_suffix(
        resolved_path, provider=provider, entity_type=entity_type
    )


def _physical_path(
    path: Path, flat: bool, table_name: str, config: PipelineYamlConfig
) -> Path:
    flat = _writer_flat_structure(
        path,
        provider=config.provider,
        entity_type=config.entity_type,
        flat_structure=flat,
    )
    base = resolve_delta_writer_base_path(
        path,
        provider=config.provider,
        entity_type=config.entity_type,
        flat_structure=flat,
    )
    return Path(
        resolve_delta_table_path(
            base_path=str(base), table_name=table_name, flat_structure=flat
        )
    )


def resolve_layer_storage_roots(
    settings: Settings, config: PipelineYamlConfig
) -> tuple[Path, Path, Path]:
    """Return bronze/silver/gold layer roots for overlap and path checks."""
    bronze = config.sink.get("bronze")
    silver = config.sink.get("silver")
    gold = config.sink.get("gold")
    _, bronze_path, silver_path, gold_path = _resolve_storage_paths(
        settings, bronze, silver, gold
    )
    return bronze_path, silver_path, gold_path


def resolve_target_table_paths(
    settings: Settings, config: PipelineYamlConfig
) -> tuple[Path, Path]:
    """Resolve both physical Delta tables without constructing or opening writers."""
    bronze = config.sink.get("bronze")
    silver = config.sink.get("silver")
    gold = config.sink.get("gold")
    use_yaml, _, silver_path, gold_path = _resolve_storage_paths(
        settings, bronze, silver, gold
    )
    _, silver_flat, gold_flat = _flat_structure_flags(
        bronze_config=bronze,
        silver_config=silver,
        gold_config=gold,
        use_yaml_paths=use_yaml,
    )
    domain = yaml_config_to_domain(config)
    return (
        _physical_path(silver_path, silver_flat, domain.effective_silver_table, config),
        _physical_path(gold_path, gold_flat, domain.effective_gold_table, config),
    )


__all__ = ["resolve_layer_storage_roots", "resolve_target_table_paths"]
