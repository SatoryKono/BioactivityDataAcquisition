"""Sanctioned service-graph builders for CLI/admin bootstrap flows."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, cast

from bioetl.application.core.lifecycle import (
    CheckpointCompatibilityService,
    CheckpointRuntimeService,
)
from bioetl.application.services.ops.admin_runtime_api import QuarantineRuntimeService
from bioetl.application.services.export_lineage.audit_inspection_service import (
    AuditInspectionService,
)
from bioetl.application.services.checkpoint.checkpoint_service import CheckpointService
from bioetl.application.services.quality.config_dq_service import (
    ConfigDQService,
    DQConfigLoaderProtocol,
    PipelineYamlConfigGetterProtocol,
)
from bioetl.application.observability.control_plane_integrity_metrics import (
    ControlPlaneIntegrityMetricsService,
)
from bioetl.application.services.ops.config_service import ConfigService
from bioetl.application.services.ops.metrics_service import MetricsService
from bioetl.application.services.workflow.observability_workflow_service import (
    ObservabilityWorkflowService,
)
from bioetl.application.services.quality.quarantine_service import QuarantineService
from bioetl.composition.contracts.structural import ModelDumpProvider
from bioetl.composition.observability_resolution import resolve_tracing_port
from bioetl.composition.runtime_builders import control_plane_root
from bioetl.composition.runtime_builders.config_access import get_settings
from bioetl.composition.runtime_builders.effective_config_artifact_builder import (
    build_effective_config_source_refs,
)
from bioetl.domain.exceptions import BioETLError
from bioetl.domain.ports import DomainConfigMapperPort, SettingsLoaderPort
from bioetl.domain.types import JsonDict, RunID
from bioetl.infrastructure.checkpoint.local_checkpoint import LocalCheckpointAdapter
from bioetl.infrastructure.control_plane import FileRunLedgerStore, FileRunManifestStore
from bioetl.infrastructure.observability.metrics_publisher_adapter import (
    MetricsPublisherAdapter,
)
from bioetl.infrastructure.observability.metrics_server_adapter import (
    MetricsServerAdapter,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics
from bioetl.infrastructure.time import SystemClock

from bioetl.application.core.lifecycle import CheckpointRuntimeParams

if TYPE_CHECKING:
    from bioetl.application.services.control_plane.effective_config.service import (
        EffectiveConfigService,
    )
    from bioetl.application.services.control_plane.manifest.inspection_service import (
        RunManifestInspectionService,
    )
    from bioetl.application.services.lineage.lineage_inspection_service import (
        LineageInspectionService,
    )
    from bioetl.domain.ports import (
        AuditPort,
        CheckpointPort,
        DomainConfigMapperPort,
        LoggerPort,
        MetricsPort,
        PipelineConfigLoaderPort,
        PipelineRegistryPort,
        QuarantinePort,
        SettingsLoaderPort,
        TracingPort,
    )
    from bioetl.infrastructure.config.settings_api import Settings

__all__ = [
    "bootstrap_metrics_service",
    "build_cli_audit_inspection_service",
    "build_cli_checkpoint_runtime_service",
    "build_cli_checkpoint_service",
    "build_cli_config_service",
    "build_cli_observability_workflow_service",
    "build_cli_quarantine_runtime_service",
    "build_cli_quarantine_service",
    "create_metrics_service",
    "refresh_control_plane_integrity_metrics",
]


def build_cli_config_service(
    *,
    registry: PipelineRegistryPort | None,
    logger_factory: Callable[[], LoggerPort],
    settings_loader: SettingsLoaderPort,
    pipeline_config_loader: PipelineConfigLoaderPort,
    domain_config_mapper: DomainConfigMapperPort,
    pipeline_yaml_getter: PipelineYamlConfigGetterProtocol,
    dq_config_loader: DQConfigLoaderProtocol,
    effective_config_service_factory: Callable[[], EffectiveConfigService],
) -> ConfigService:
    """Build the CLI-facing ``ConfigService`` graph."""
    logger = logger_factory()
    effective_registry = registry
    if effective_registry is None:
        raise ValueError(
            "build_cli_config_service requires an explicit pipeline registry; "
            "construct it in the Composition Root before service assembly."
        )

    def _registry_accessor() -> PipelineRegistryPort:
        return effective_registry

    dq_service = ConfigDQService(
        logger=logger,
        _pipeline_yaml_getter=pipeline_yaml_getter,
        _dq_config_loader=dq_config_loader,
        _effective_config_service=effective_config_service_factory(),
        _config_source_ref_provider=build_effective_config_source_refs,
    )
    return ConfigService(
        logger=logger,
        _settings_loader=settings_loader,
        _pipeline_config_loader=pipeline_config_loader,
        _domain_config_mapper=domain_config_mapper,
        _registry_accessor=_registry_accessor,
        _dq_service=dq_service,
    )


def build_cli_quarantine_runtime_service(
    *,
    pipeline_name: str,
    quarantine_port_factory: Callable[[], QuarantinePort],
) -> QuarantineRuntimeService:
    """Build the CLI quarantine runtime-service graph."""
    return QuarantineRuntimeService(
        quarantine_port=quarantine_port_factory(),
        pipeline_name=pipeline_name,
    )


def build_cli_checkpoint_runtime_service(
    *,
    pipeline_name: str,
    run_id: RunID,
    checkpoint_port_factory: Callable[[str], CheckpointPort],
    logger_factory: Callable[[], LoggerPort],
    compatibility_service_factory: Callable[
        [LoggerPort], CheckpointCompatibilityService
    ],
) -> CheckpointRuntimeService:
    """Build the CLI checkpoint runtime-service graph."""

    logger = logger_factory()
    return CheckpointRuntimeService(
        checkpoint_port_factory(pipeline_name),
        logger,
        CheckpointRuntimeParams(
            pipeline_name=pipeline_name,
            run_id=run_id,
            resume=False,
        ),
        clock=SystemClock(),
        checkpoint_compatibility_service=compatibility_service_factory(logger),
    )


def build_cli_checkpoint_service(
    *,
    settings: Settings,
    logger_factory: Callable[[], LoggerPort],
    metrics_resolver: Callable[..., MetricsPort],
    tracing_resolver: Callable[..., TracingPort],
) -> CheckpointService:
    """Build the global CLI checkpoint administration service graph."""
    return CheckpointService(
        checkpoint_port=LocalCheckpointAdapter(
            base_path=settings.checkpoint_path,
            pipeline_name="",
        ),
        logger=logger_factory(),
        metrics=metrics_resolver(metrics=None, settings=settings),
        tracer=tracing_resolver(
            tracer=None,
            settings=settings,
            service_name="bioetl.checkpoint_admin",
        ),
    )


def build_cli_audit_inspection_service(
    *,
    settings: Settings,
    logger_factory: Callable[[], LoggerPort],
    metrics_resolver: Callable[..., MetricsPort],
    tracing_resolver: Callable[..., TracingPort],
    audit_port_factory: Callable[..., AuditPort],
) -> AuditInspectionService:
    """Build the CLI audit inspection service graph."""
    logger = logger_factory()
    audit_port = audit_port_factory(
        settings=settings,
        logger=logger,
        metrics=metrics_resolver(metrics=None, settings=settings),
        tracing=tracing_resolver(
            tracer=None,
            settings=settings,
            service_name="bioetl.audit_admin",
        ),
    )
    return AuditInspectionService(audit_port=audit_port)


def build_cli_observability_workflow_service(
    *,
    settings: Settings,
    checkpoint_service_factory: Callable[[], CheckpointService],
    audit_service_factory: Callable[[], AuditInspectionService],
    run_manifest_service_factory: Callable[[], RunManifestInspectionService],
    lineage_service_factory: Callable[[], LineageInspectionService],
    quarantine_service_factory: Callable[[], QuarantineService],
    tracing_resolver: Callable[..., TracingPort],
) -> ObservabilityWorkflowService:
    """Build the CLI diagnostics workflow service graph."""
    return ObservabilityWorkflowService(
        audit_service=audit_service_factory(),
        checkpoint_service=checkpoint_service_factory(),
        run_manifest_service=run_manifest_service_factory(),
        lineage_service=lineage_service_factory(),
        quarantine_service=quarantine_service_factory(),
        tracer=tracing_resolver(
            tracer=None,
            settings=settings,
            service_name="bioetl.diagnostics",
        ),
    )


def build_cli_quarantine_service(
    *,
    settings: Settings,
    quarantine_port_factory: Callable[[], QuarantinePort],
    logger_factory: Callable[[], LoggerPort],
    metrics_resolver: Callable[..., MetricsPort],
    tracing_resolver: Callable[..., TracingPort],
    run_manifest_service_factory: Callable[[], RunManifestInspectionService]
    | None = None,
    clock_factory: Callable[[], SystemClock] = SystemClock,
) -> QuarantineService:
    """Build the CLI quarantine administration service graph."""
    return QuarantineService(
        quarantine_port=quarantine_port_factory(),
        logger=logger_factory(),
        clock=clock_factory(),
        metrics=metrics_resolver(metrics=None, settings=settings),
        tracer=tracing_resolver(
            tracer=None,
            settings=settings,
            service_name="bioetl.quarantine_admin",
        ),
        run_manifest_service=(
            run_manifest_service_factory()
            if run_manifest_service_factory is not None
            else None
        ),
    )


def get_pipeline_yaml_for_dq(
    pipeline_name: str,
    *,
    pipeline_config_loader: Callable[[str], object],
) -> JsonDict:
    """Return pipeline config as mapping data for DQ config services."""
    config = pipeline_config_loader(pipeline_name)
    if isinstance(config, ModelDumpProvider):
        payload = config.model_dump()
        if not isinstance(payload, Mapping):
            raise TypeError("Pipeline model_dump() must return a mapping")
        return cast("JsonDict", dict(payload))
    if isinstance(config, Mapping):
        return dict(config)
    raise TypeError("Pipeline YAML config must provide model_dump() or be a mapping")


def create_metrics_service(
    *,
    logger: LoggerPort | None = None,
    tracer: TracingPort | None = None,
) -> MetricsService:
    resolved = logger if logger is not None else NoOpLogger()
    return MetricsService(
        logger=resolved,
        clock=SystemClock(),
        tracer=tracer,
        _server=MetricsServerAdapter(logger=resolved),
        _publisher=MetricsPublisherAdapter(logger=resolved),
    )


def refresh_control_plane_integrity_metrics(
    settings: Settings, *, logger: LoggerPort | None = None
) -> None:
    try:
        if not settings.observability.metrics_enabled:
            return
        ControlPlaneIntegrityMetricsService(
            manifest_port=FileRunManifestStore(
                base_path=control_plane_root(settings, "run_manifest")
            ),
            ledger_port=FileRunLedgerStore(
                base_path=control_plane_root(settings, "run_ledger")
            ),
            metrics=PrometheusMetrics(),
        ).refresh()
    except (
        BioETLError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        AttributeError,
    ) as exc:
        if logger is not None:
            logger.warning(
                "integrity_metrics_refresh_failed", error_type=type(exc).__name__
            )


def bootstrap_metrics_service(*, logger: LoggerPort | None = None) -> MetricsService:
    settings = get_settings()
    return create_metrics_service(
        logger=logger,
        tracer=resolve_tracing_port(
            tracer=None, settings=settings, service_name="bioetl.metrics_admin"
        ),
    )
