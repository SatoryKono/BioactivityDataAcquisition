"""Composite runtime bootstrap planning helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from bioetl.application.services.target_runtime.scope import (
    bind_target_classification_dependency,
    reset_target_classification_dependency,
)
from bioetl.composition.bootstrap.runtime.composite_target_binding import (
    resolve_composite_target_binding,
)
from bioetl.composition.bootstrap.composite_infrastructure_context import (
    CompositeInfrastructureContext,
)
from bioetl.composition.bootstrap.runtime._composite_plan_runtime_support import (
    build_bootstrap_runtime_resources,
    build_bootstrap_support_services,
    create_composite_runner_from_plan_impl,
    load_runtime_composite_config_impl,
)

__all__ = [
    "CompositeBootstrapPlan",
    "bootstrap_runtime_basics_impl",
    "build_bootstrap_runner_factories",
    "build_bootstrap_runtime_resources",
    "build_bootstrap_support_services",
    "build_composite_bootstrap_plan_impl",
    "build_runner_factories_impl",
    "build_support_services_impl",
    "create_composite_runner_from_plan_impl",
    "load_composite_config_impl",
]

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from uuid import UUID

    import polars as pl

    from bioetl.application.composite.runtime_models import CompositeRuntimeConfig
    from bioetl.application.composite.runtime_wiring_api import PipelineRunner
    from bioetl.application.services.quality.dq_report_service import DQReportService
    from bioetl.application.services.execution.pipeline_runner_models import RunOptions
    from bioetl.composition.bootstrap.runtime.composite_filter_extraction_service import (
        CompositeFilterExtractor,
    )
    from bioetl.composition.factories.services.composite_support_services_factory import (
        CompositeSupportServices,
        CompositeSupportServicesFactory,
    )
    from bioetl.composition.bootstrap.runtime.runner_factory_builder_service import (
        BronzeRunOptions,
        RunnerFactoryBuilder,
    )
    from bioetl.composition.bootstrap.runtime.composite_merge_service_builder import (
        CompositeGoldSchemaResolver,
    )
    from bioetl.domain.composite import CompositeConfig
    from bioetl.domain.composite.field_groups import FieldGroupRegistry
    from bioetl.domain.ports import (
        LockPort,
        LoggerPort,
        MetricsPort,
        TracingPort,
    )
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.config.composite_config_api import (
        ConfigPayloadValidator,
    )

    type BootstrapRuntimeBasicsResult = CompositeInfrastructureContext
    type SeedRunnerFactory = Callable[[], PipelineRunner]
    type DataFrameRunnerFactory = Callable[[str, pl.DataFrame], PipelineRunner]
    type RunnerFactoryBundle = tuple[
        SeedRunnerFactory,
        DataFrameRunnerFactory,
        DataFrameRunnerFactory,
    ]


@dataclass(frozen=True, slots=True)
class CompositeBootstrapPlan:
    run_id: str
    logger: LoggerPort
    metrics: MetricsPort
    tracer: TracingPort
    lock: LockPort
    seed_runner_factory: SeedRunnerFactory
    dependencies_runner_factory: DataFrameRunnerFactory
    enricher_runner_factory: DataFrameRunnerFactory
    support_services: CompositeSupportServices
    target_classification_dependency: dict[str, object] | None = None


def build_bootstrap_runner_factories(
    *,
    build_runner_factories_fn: Callable[..., RunnerFactoryBundle],
    config: CompositeConfig,
    runtime: CompositeRuntimeConfig,
    logger: LoggerPort,
) -> RunnerFactoryBundle:
    """Resolve the canonical runner-factory bundle."""
    return build_runner_factories_fn(config=config, runtime=runtime, logger=logger)


def load_composite_config_impl(
    name: str,
    *,
    resolve_config_path_fn: Callable[[str], Path],
    validate_payload: ConfigPayloadValidator,
) -> CompositeConfig:
    return load_runtime_composite_config_impl(
        name,
        resolve_config_path_fn=resolve_config_path_fn,
        validate_payload=validate_payload,
    )


def bootstrap_runtime_basics_impl(
    *,
    config: CompositeConfig,
    run_id: str | None,
    log_level: str = "INFO",
    bootstrap_runtime_basics_builder_fn: Callable[..., CompositeInfrastructureContext],
    settings_provider: Callable[[], Settings],
    logger_bootstrapper: Callable[[str, UUID, str], LoggerPort],
    tracer_bootstrapper: Callable[[Settings], TracingPort],
    storage_bootstrapper: Callable[..., object],
    lock_factory: Callable[[], LockPort],
    uuid_factory: Callable[[], UUID],
) -> CompositeInfrastructureContext:
    return bootstrap_runtime_basics_builder_fn(
        config=config,
        run_id=run_id,
        log_level=log_level,
        settings_provider=settings_provider,
        logger_bootstrapper=logger_bootstrapper,
        tracer_bootstrapper=tracer_bootstrapper,
        storage_bootstrapper=storage_bootstrapper,
        lock_factory=lock_factory,
        uuid_factory=uuid_factory,
    )


def build_runner_factories_impl(
    *,
    config: CompositeConfig,
    runtime: CompositeRuntimeConfig,
    logger: LoggerPort,
    build_runner_factories_builder_fn: Callable[..., RunnerFactoryBundle],
    runner_factory_builder_cls: type[RunnerFactoryBuilder[RunOptions]],
    filter_extraction_service_cls: type[CompositeFilterExtractor],
    pipeline_runner_builder: Callable[..., PipelineRunner],
    resolve_bronze_opts_fn: Callable[
        [CompositeRuntimeConfig, bool | None],
        BronzeRunOptions,
    ],
) -> RunnerFactoryBundle:
    runner_factories: RunnerFactoryBundle = build_runner_factories_builder_fn(
        config=config,
        runtime=runtime,
        logger=logger,
        runner_factory_builder_cls=runner_factory_builder_cls,
        filter_extraction_service_cls=filter_extraction_service_cls,
        pipeline_runner_builder=pipeline_runner_builder,
        resolve_bronze_opts_fn=resolve_bronze_opts_fn,
    )
    return runner_factories


def build_support_services_impl(
    *,
    config: CompositeConfig,
    runtime: CompositeRuntimeConfig,
    infra_context: CompositeInfrastructureContext,
    build_support_services_builder_fn: Callable[..., CompositeSupportServices],
    support_services_factory_cls: type[CompositeSupportServicesFactory],
    resolve_gold_schema_fn: CompositeGoldSchemaResolver,
    load_field_group_registry_fn: Callable[
        [str, LoggerPort], FieldGroupRegistry | None
    ],
    create_dq_report_service_fn: Callable[
        [LoggerPort, Settings, MetricsPort],
        DQReportService,
    ],
) -> CompositeSupportServices:
    return build_support_services_builder_fn(
        config=config,
        runtime=runtime,
        infra_context=infra_context,
        support_services_factory_cls=support_services_factory_cls,
        resolve_gold_schema_fn=resolve_gold_schema_fn,
        load_field_group_registry_fn=load_field_group_registry_fn,
        create_dq_report_service_fn=create_dq_report_service_fn,
    )


def build_composite_bootstrap_plan_impl(
    *,
    config: CompositeConfig,
    runtime: CompositeRuntimeConfig,
    run_id: str | None,
    bootstrap_runtime_basics_fn: Callable[
        ...,
        BootstrapRuntimeBasicsResult,
    ],
    build_runner_factories_fn: Callable[..., RunnerFactoryBundle],
    build_support_services_fn: Callable[..., CompositeSupportServices],
) -> CompositeBootstrapPlan:
    runtime_resources = build_bootstrap_runtime_resources(
        bootstrap_runtime_basics_fn=bootstrap_runtime_basics_fn,
        config=config,
        run_id=run_id,
    )
    binding = resolve_composite_target_binding(config.name)
    token = (
        bind_target_classification_dependency(binding) if binding is not None else None
    )
    try:
        seed_runner_factory, dependencies_runner_factory, enricher_runner_factory = (
            build_bootstrap_runner_factories(
                build_runner_factories_fn=build_runner_factories_fn,
                config=config,
                runtime=runtime,
                logger=runtime_resources.logger,
            )
        )
        support_services = cast(
            "CompositeSupportServices",
            build_bootstrap_support_services(
                build_support_services_fn=build_support_services_fn,
                config=config,
                runtime=runtime,
                resources=runtime_resources,
            ),
        )
    finally:
        if token is not None:
            reset_target_classification_dependency(token)
    return CompositeBootstrapPlan(
        run_id=runtime_resources.run_id,
        logger=runtime_resources.logger,
        metrics=runtime_resources.metrics,
        tracer=runtime_resources.tracer,
        lock=runtime_resources.lock,
        seed_runner_factory=seed_runner_factory,
        dependencies_runner_factory=dependencies_runner_factory,
        enricher_runner_factory=enricher_runner_factory,
        support_services=support_services,
        target_classification_dependency=binding,
    )
