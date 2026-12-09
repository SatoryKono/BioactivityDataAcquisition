"""CLI metrics bootstrap and target deployment binding compatibility facade."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.application.composite.helpers.target_classification_replay import (
    CompositeTargetReplayRecorder,
)
from bioetl.application.observability.control_plane_integrity_metrics import (
    ControlPlaneIntegrityMetricsService,
)
from bioetl.application.services.ops.metrics_service import MetricsService
from bioetl.composition.bootstrap.assembly.target_classification_session import (
    load_target_runtime_profile,
)
from bioetl.composition.bootstrap.runtime.assay_replay import replay_assay
from bioetl.composition.factories.dq.composite_validation import (
    resolve_target_table_paths,
)
from bioetl.composition.observability_resolution import resolve_tracing_port
from bioetl.composition.runtime_builders.config_access import get_settings
from bioetl.composition.runtime_builders import control_plane_root
from bioetl.domain.exceptions import BioETLError
from bioetl.infrastructure.control_plane import FileRunLedgerStore, FileRunManifestStore
from bioetl.infrastructure.observability.metrics_publisher_adapter import (
    MetricsPublisherAdapter,
)
from bioetl.infrastructure.observability.metrics_server_adapter import (
    MetricsServerAdapter,
)
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics
from bioetl.infrastructure.storage.target_migration_binding import (
    _bind_target_deployment,
    _entity_document as _entity_document,
    build_target_rehearsal_from_replay as _build_target_rehearsal_from_replay,
)
from bioetl.infrastructure.storage.target_rehearsal_binding import (
    _bind_target_rehearsal,
    _protect_active_resources as _protect_active_resources_impl,
    _rehearsal_settings_digest as _rehearsal_settings_digest,
)
from bioetl.infrastructure.storage.target_rehearsal_recovery import (
    _bind_target_rehearsal_recovery,
)
from bioetl.infrastructure.time import SystemClock

if TYPE_CHECKING:
    from bioetl.domain.ports import LoggerPort, TracingPort
    from bioetl.infrastructure.config.settings_api import Settings
    from bioetl.infrastructure.storage.target_classification_migration import (
        TargetMigrationPaths,
    )
    from bioetl.infrastructure.storage.target_deployment_binding import (
        TargetDeploymentBinding,
    )

__all__ = [
    "bind_target_deployment",
    "bind_target_rehearsal",
    "bind_target_rehearsal_recovery",
    "bootstrap_metrics_service",
    "build_target_rehearsal_from_replay",
    "create_metrics_service",
    "refresh_control_plane_integrity_metrics",
]


def create_metrics_service(
    *,
    logger: LoggerPort | None = None,
    tracer: TracingPort | None = None,
) -> MetricsService:
    """Build a metrics service with a composition-owned server adapter."""
    resolved_logger = logger if logger is not None else NoOpLogger()
    return MetricsService(
        logger=resolved_logger,
        clock=SystemClock(),
        tracer=tracer,
        _server=MetricsServerAdapter(logger=resolved_logger),
        _publisher=MetricsPublisherAdapter(logger=resolved_logger),
    )


def refresh_control_plane_integrity_metrics(
    settings: Settings, *, logger: LoggerPort | None = None
) -> None:
    """Measure persisted manifest/ledger integrity before a terminal snapshot."""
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


def bootstrap_metrics_service(
    *,
    logger: LoggerPort | None = None,
) -> MetricsService:
    """Bootstrap metrics service for administrative operations.

    Creates a MetricsService with infrastructure dependencies injected.
    Used by CLI and other interfaces for metrics server management.

    Returns:
        MetricsService instance ready for use.

    """
    settings = get_settings()
    tracer = resolve_tracing_port(
        tracer=None,
        settings=settings,
        service_name="bioetl.metrics_admin",
    )
    return create_metrics_service(logger=logger, tracer=tracer)


def bind_target_deployment(
    paths: TargetMigrationPaths,
    *,
    settings: Settings | None = None,
    configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Permit a classification-only change at the canonical entity path."""
    return _bind_target_deployment(
        paths,
        settings=settings,
        configs_root=configs_root,
        load_profile=partial(
            load_target_runtime_profile, dependency_root=paths.workspace
        ),
        load_settings=get_settings,
        resolve_table_paths=resolve_target_table_paths,
    )


def _protect_active_resources(
    checked: dict[str, Path], active_configs_root: Path
) -> None:
    """Resolve active resources through the existing metrics patch points."""
    _protect_active_resources_impl(
        checked,
        active_configs_root,
        load_settings=get_settings,
        resolve_table_paths=resolve_target_table_paths,
    )


def bind_target_rehearsal(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Bind an isolated rehearsal through the real loader and admission."""
    return _bind_target_rehearsal(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        load_profile=partial(
            load_target_runtime_profile, dependency_root=paths.workspace
        ),
        resolve_table_paths=resolve_target_table_paths,
        protect_active_resources=_protect_active_resources,
    )


def bind_target_rehearsal_recovery(
    paths: TargetMigrationPaths,
    *,
    rehearsal_root: Path,
    configs_root: Path,
    settings: Settings,
    active_configs_root: Path | None = None,
) -> TargetDeploymentBinding:
    """Recover a binding for an already isolated, interrupted rehearsal."""
    return _bind_target_rehearsal_recovery(
        paths,
        rehearsal_root=rehearsal_root,
        configs_root=configs_root,
        settings=settings,
        active_configs_root=active_configs_root,
        protect_active_resources=_protect_active_resources,
        load_profile=partial(
            load_target_runtime_profile, dependency_root=paths.workspace
        ),
        resolve_table_paths=resolve_target_table_paths,
    )


async def build_target_rehearsal_from_replay(
    root: Path,
    envelope_hash: str,
    destination: Path,
    *,
    paths: TargetMigrationPaths,
    deployment: TargetDeploymentBinding,
    max_rows: int,
    logger: LoggerPort | None = None,
) -> dict[str, object]:
    """Replay and build Composite candidates within an isolated rehearsal."""
    return await _build_target_rehearsal_from_replay(
        root,
        envelope_hash,
        destination,
        paths=paths,
        deployment=deployment,
        max_rows=max_rows,
        replay_assay=replay_assay,
        capture_factory=lambda limit: CompositeTargetReplayRecorder(max_rows=limit),
        logger=logger,
    )
