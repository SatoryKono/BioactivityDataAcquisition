"""Internal pipeline creation wiring extracted from service bundle facade."""

from __future__ import annotations

from bioetl.composition.bootstrap.assembly.target_classification_runtime import (
    resolve_target_runtime_config,
)
from bioetl.infrastructure.config.target_classification_profile import (
    resolve_target_classification_profile,
)

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import cast

from bioetl.application.core.wiring.factory import (
    BasePipeline,
    ShutdownSignal,
)
from bioetl.application.core.wiring.transformer import BaseTransformer
from bioetl.application.ports.pipeline import DomainConfigMapperPort
from bioetl.composition.factories.datasource.data_source_factory import (
    DataSourceCreatorProtocol,
)
from bioetl.composition.factories.pipeline._creation_metadata import (
    _build_metadata_coordinator,
    _create_silver_validator,
)
from bioetl.composition.factories.pipeline.control_plane_artifacts import (
    ControlPlaneArtifacts,
)
from bioetl.infrastructure.config.settings_api import (
    resolve_parent_execution_config,
)
from bioetl.infrastructure.config.stereochemistry_profile import (
    extend_stereochemistry_projection,
    resolve_stereochemistry_schema,
)
from bioetl.composition.factories.pipeline.transformer_builder import (
    TransformerBuilder,
)
from bioetl.domain.config import DQConfig, PipelineConfig, RuntimeConfig
from bioetl.domain.context import CachedBronzeContext
from bioetl.domain.filtering import InputFilterConfig
from bioetl.domain.ports import (
    AuditPort,
    DQMonitorPort,
    LoggerPort,
    MetricsPort,
    TracingPort,
)
from bioetl.domain.types import RunID
from bioetl.infrastructure.config.domain_config_resolver import (
    resolve_domain_pipeline_config,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.schemas.pipeline_config import PipelineYamlConfig

from bioetl.composition.contracts.factories import (
    BuildPipelineServicesFn,
    ServiceBundleDeps,
)

from bioetl.infrastructure.config.contract_policy_loader import (
    load_pipeline_contract_policy,
)
from bioetl.application.core.pipeline_service_protocols import (
    PipelineServicesProtocol,
)

_BuildPipelineServicesFn = BuildPipelineServicesFn
_ServiceBundleDeps = ServiceBundleDeps


@dataclass(frozen=True, slots=True, kw_only=True)
class _PipelineCreationRequest(ControlPlaneArtifacts):
    run_id: RunID
    runtime: RuntimeConfig
    started_at: datetime
    settings: Settings
    logger: LoggerPort
    audit: AuditPort | None = None
    config: PipelineYamlConfig | None = None
    filter_config: InputFilterConfig | None = None
    tracer: TracingPort | None = None
    dq_monitor: DQMonitorPort | None = None
    metrics: MetricsPort | None = None
    cached_bronze: CachedBronzeContext | None = None


@dataclass(frozen=True, slots=True)
class _PipelineCreationInputs:
    pipeline_name: str
    pipeline_class: type[BasePipeline]
    provider: str
    create_data_source_fn: DataSourceCreatorProtocol
    transformer_class: type[BaseTransformer] | None
    request: _PipelineCreationRequest
    pandera_silver_schema: object | None = None


def _resolve_yaml_config(
    *,
    inputs: _PipelineCreationInputs,
    deps: _ServiceBundleDeps,
) -> PipelineYamlConfig:
    """Resolve the effective pipeline YAML config for one creation request."""
    resolved = inputs.request.config or deps.load_pipeline_config(inputs.pipeline_name)
    resolved = cast("PipelineYamlConfig", resolved)
    if inputs.pipeline_name == "chembl_target":
        return resolve_target_runtime_config(
            resolved, exact_replay=inputs.request.runtime.exact_replay
        )
    return resolved


def _build_pipeline_transformer(
    *,
    inputs: _PipelineCreationInputs,
    yaml_config: PipelineYamlConfig,
    domain_config: PipelineConfig,
    extract_entity_type: Callable[[str], str | None],
    runtime_metrics: MetricsPort,
) -> BaseTransformer | None:
    """Build the runtime transformer while preserving the public factory seam."""

    request = inputs.request
    parent_execution = resolve_parent_execution_config(
        yaml_config=yaml_config.parent_structure,
    )
    return TransformerBuilder(
        provider=inputs.provider,
        pipeline_name=inputs.pipeline_name,
        entity_type_extractor=extract_entity_type,
        contract_policy_loader=load_pipeline_contract_policy,
        stereochemistry=request.runtime.stereochemistry,
        parent_execution=parent_execution,
    ).build(
        transformer_class=inputs.transformer_class,
        yaml_config=yaml_config,
        domain_config=domain_config,
        pandera_silver_schema=inputs.pandera_silver_schema,
        tracer=request.tracer,
        metrics=request.metrics,
        runtime_metrics=runtime_metrics,
        settings=request.settings,
    )


def _create_pipeline_with_services_impl(
    inputs: _PipelineCreationInputs,
    *,
    deps: _ServiceBundleDeps,
    extract_entity_type: Callable[[str], str | None],
    build_pipeline_services_fn: _BuildPipelineServicesFn,
) -> BasePipeline:
    """Create one fully wired pipeline from immutable inputs."""
    request = inputs.request
    yaml_config = _resolve_yaml_config(
        inputs=inputs,
        deps=deps,
    )
    stereo_output = resolve_stereochemistry_schema(yaml_config, request.runtime)
    metadata_coordinator = _build_metadata_coordinator(
        inputs=inputs,
        yaml_config=yaml_config,
        deps=deps,
        extract_entity_type=extract_entity_type,
    )
    domain_config = resolve_domain_pipeline_config(
        yaml_config,
        configs_root=resolve_configs_root(),
        relaxed_dq=request.settings.pipeline.relaxed_dq,
        domain_mapper=cast("DomainConfigMapperPort", deps.yaml_config_to_domain),
    )
    pandera_silver_schema = inputs.pandera_silver_schema
    if stereo_output is not None:
        domain_config = extend_stereochemistry_projection(domain_config)
        pandera_silver_schema = stereo_output.pandera_silver
        inputs = replace(inputs, pandera_silver_schema=pandera_silver_schema)
    if inputs.pipeline_name == "chembl_target":
        pandera_silver_schema = resolve_target_classification_profile(
            yaml_config
        ).pandera_silver_schema

    services = build_pipeline_services_fn(
        pipeline_name=inputs.pipeline_name,
        create_data_source_fn=inputs.create_data_source_fn,
        settings=request.settings,
        logger=request.logger,
        audit=request.audit,
        config=yaml_config,
        filter_config=request.filter_config,
        tracer=request.tracer,
        dq_monitor=request.dq_monitor,
        metadata_coordinator=metadata_coordinator,
        cached_bronze=request.cached_bronze,
        silver_validator=_create_silver_validator(
            pandera_silver_schema,
            cast("DQConfig | None", domain_config.dq),
        ),
    )
    pipeline_services = cast(PipelineServicesProtocol, services)  # pyright: ignore[reportInvalidCast]
    transformer = _build_pipeline_transformer(
        inputs=inputs,
        yaml_config=yaml_config,
        domain_config=domain_config,
        extract_entity_type=extract_entity_type,
        runtime_metrics=pipeline_services.metrics,
    )

    return inputs.pipeline_class.create(
        run_id=request.run_id,
        runtime=request.runtime,
        services=pipeline_services,
        config=domain_config,
        shutdown_signal=ShutdownSignal(),
        started_at=request.started_at,
        transformer=transformer,
    )
