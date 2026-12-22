"""Compose provider health and actual resolved Medallion destinations."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from bioetl.application.core.base import BasePipeline
from bioetl.application.core.preflight import (
    HealthAggregator,
    MedallionConfigValidator,
    PreflightService,
)
from bioetl.application.core.preflight.medallion_validator import PreflightLayerConfig
from bioetl.infrastructure.config.stereochemistry_profile import (
    resolve_stereochemistry_schema,
)
from bioetl.domain.medallion import WriteModePolicy
from bioetl.domain.ports import HealthMonitorPort, LoggerPort
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig
from bioetl.infrastructure.time import SystemClock
from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    validate_target_runtime_dependency,
)
from bioetl.infrastructure.storage.stereochemistry_guard import (
    assert_stereochemistry_table_migrated,
)
from bioetl.infrastructure.storage.target_classification_guard import (
    assert_target_table_compatibility,
)


def _resolves_table_path(value: object) -> bool:
    return callable(getattr(value, "_resolve_table_path", None))


def _table_path(writer: object, table_name: str) -> str:
    resolver_name = "_resolve_table_path"
    return str(getattr(writer, resolver_name)(table_name))


def build_preflight_service(
    *,
    pipeline: BasePipeline,
    logger: LoggerPort,
    yaml_config: PipelineYamlConfig | None,
    health_monitor: HealthMonitorPort,
) -> PreflightService:
    """Build startup validation without importing another factory's private modules."""
    return PreflightService(
        config=pipeline.config,
        context=pipeline.context,
        logger=logger,
        metrics=pipeline.services.metrics,
        health_aggregator=HealthAggregator(
            logger=logger,
            health_monitor=health_monitor,
            health_check_mode=pipeline.runtime.health_check_mode,
            clock=SystemClock(),
        ),
        medallion_validator=MedallionConfigValidator(
            config=pipeline.config,
            logger=logger,
            write_mode_policy=WriteModePolicy(),
        ),
        layer_config=_build_preflight_layer_config(
            pipeline.services.storage, yaml_config
        ),
        dependency_validator=_dependency_validator(pipeline, yaml_config),
    )


def _dependency_validator(
    pipeline: BasePipeline, config: PipelineYamlConfig | None
) -> Callable[[], None] | None:
    if config is None:
        return None
    if pipeline.config.pipeline_name == "chembl_target":
        return partial(_validate_target_dependencies, pipeline, config)
    if config.stereochemistry_output_schema == "v1":
        return partial(_validate_stereochemistry_dependencies, pipeline, config)
    return None


def _validate_stereochemistry_dependencies(
    pipeline: BasePipeline, config: PipelineYamlConfig
) -> None:
    if pipeline.runtime.dry_run:
        return
    if pipeline.runtime.run_type.value in {"backfill", "rebuild"}:
        raise ValueError(
            "The stereochemistry v1 profile uses pre-migrated tables and requires an incremental run"
        )
    profile = resolve_stereochemistry_schema(config, pipeline.runtime)
    if profile is None:
        return
    storage = pipeline.services.storage
    for layer, name in (
        ("silver", pipeline.config.effective_silver_table),
        ("gold", pipeline.config.effective_gold_table),
    ):
        writer = getattr(storage, layer, None)
        if not _resolves_table_path(writer):
            raise TypeError(
                f"Stereochemistry preflight requires an actual {layer} table path resolver"
            )
        assert_stereochemistry_table_migrated(
            _table_path(writer, name),
            gold_contract=profile.gold if layer == "gold" else None,
        )


def _validate_target_dependencies(
    pipeline: BasePipeline, config: PipelineYamlConfig
) -> None:
    exact_replay = bool(getattr(pipeline.runtime, "exact_replay", False))
    validate_target_runtime_dependency(
        config,
        exact_replay=exact_replay,
        dry_run=pipeline.runtime.dry_run,
    )
    if pipeline.runtime.dry_run:
        return
    storage = pipeline.services.storage
    silver = getattr(storage, "silver", None)
    gold = getattr(storage, "gold", None)
    if not _resolves_table_path(silver) or not _resolves_table_path(gold):
        raise TypeError(
            "target preflight requires actual Silver and Gold table path resolvers"
        )
    assert_target_table_compatibility(
        silver_path=Path(_table_path(silver, pipeline.config.effective_silver_table)),
        gold_path=Path(_table_path(gold, pipeline.config.effective_gold_table)),
        mode=config.target_classification.mode,
        destructive=pipeline.runtime.run_type.value in {"backfill", "rebuild"},
        table_contract=config.target_classification.to_domain().contract_version,
        require_isolated=exact_replay,
    )


def _build_preflight_layer_config(
    storage: object, yaml_config: PipelineYamlConfig | None
) -> PreflightLayerConfig:
    """Bind preflight to actual writer destinations, including YAML defaulted paths."""
    sink = yaml_config.sink if yaml_config is not None else {}
    silver, gold = sink.get("silver"), sink.get("gold")
    bronze_writer = getattr(storage, "bronze", None)
    silver_writer = getattr(storage, "silver", None)
    gold_writer = getattr(storage, "gold", None)
    return PreflightLayerConfig(
        bronze_path=str(bronze_writer.base_path) if bronze_writer is not None else None,
        silver_path=str(silver_writer.base_path) if silver_writer is not None else None,
        gold_path=str(gold_writer.base_path) if gold_writer is not None else None,
        silver_format=silver.format if silver is not None else None,
        gold_format=gold.format if gold is not None else None,
    )
