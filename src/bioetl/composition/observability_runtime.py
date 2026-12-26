"""Canonical public observability composition API."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.composition import _services
from bioetl.composition.bootstrap.cli.metrics import (
    bootstrap_metrics_service,
    refresh_control_plane_integrity_metrics,
)
from bioetl.composition.bootstrap.runtime.logger_bootstrap import bootstrap_logger
from bioetl.composition.bootstrap.composite_infrastructure_context import (
    load_repository_source_environment as load_repository_source_environment,
)
from bioetl.composition.bootstrap.runtime_public_exports import (
    AuditInspectionServiceProtocol,
    CheckpointServiceProtocol,
    HealthServiceProtocol,
    LineageInspectionServiceProtocol,
    MetricsService,
    ObservabilityWorkflowServiceProtocol,
    RunManifestInspectionServiceProtocol,
)
from bioetl.composition.observability_metrics_profile import (
    MetricsOperatorProfile,
    get_metrics_operator_profile,
)
from bioetl.composition.runtime_builders import config_access as _config_access
from bioetl.domain.exceptions import MetricsServerError
from bioetl.domain.runtime.composition_boundary_policy import resolve_seed_run_type
from bioetl.infrastructure.observability.required_publication_series import (
    ensure_required_control_plane_publication_series,
)
from bioetl.infrastructure.observability.metric_inventory import (
    collect_metric_inventory,
)
from bioetl.infrastructure.observability.live_counter_forward import (
    disable_live_counter_forward as disable_live_counter_forward,
)
from bioetl.infrastructure.observability.live_counter_ingest import (
    apply_live_counter_ingest as apply_live_counter_ingest,
    peer_is_allowed as live_counter_peer_is_allowed,
)
from bioetl.infrastructure.observability.metric_inventory_policy import (
    validate_metric_inventory,
)
from bioetl.infrastructure.storage.run_report_store_adapter import (
    FileRunReportStoreAdapter,
)

_PUSHGATEWAY_FALLBACK = "localhost:9091"

if TYPE_CHECKING:
    from bioetl.application.services.quality.quarantine_service import QuarantineService
    from bioetl.application.services.workflow.observability_workflow_service import (
        RunForensicDossierResult,
    )
    from bioetl.domain.ports import LoggerPort, RunReportStorePort
    from bioetl.infrastructure.config.settings_api import Settings

__all__ = [
    "MetricsOperatorProfile",
    "ObservabilityDiagnosticsBundle",
    "apply_live_counter_ingest",
    "check_metric_inventory",
    "create_run_report_store",
    "delete_metrics_from_gateway",
    "disable_live_counter_forward",
    "get_audit_service",
    "get_checkpoint_service",
    "get_health_service",
    "get_lineage_service",
    "get_metrics_operator_profile",
    "get_metrics_service",
    "get_observability_diagnostics_bundle",
    "get_observability_workflow_service",
    "get_quarantine_service",
    "get_run_manifest_service",
    "inspect_run_dossier",
    "live_counter_peer_is_allowed",
    "load_repository_source_environment",
    "push_metrics_to_gateway",
    "start_metrics_server",
]


@dataclass(frozen=True, slots=True)
class ObservabilityDiagnosticsBundle:
    """Unified operator-facing observability diagnostics surface."""

    health_service: HealthServiceProtocol
    checkpoint_service: CheckpointServiceProtocol
    audit_service: AuditInspectionServiceProtocol
    metrics_service: MetricsService
    quarantine_service: QuarantineService
    run_manifest_service: RunManifestInspectionServiceProtocol
    lineage_service: LineageInspectionServiceProtocol
    workflow_service: ObservabilityWorkflowServiceProtocol


def check_metric_inventory(
    repo_root: Path,
    allowlist: dict[str, set[str]],
) -> tuple[Mapping[str, object], dict[str, list[str]]]:
    """Collect and validate metric inventory through the runtime package seam."""
    report = collect_metric_inventory(repo_root)
    violations = validate_metric_inventory(report, allowlist=allowlist)
    return report, violations


def start_metrics_server(
    port: int = 8000,
    addr: str = "127.0.0.1",
    *,
    fail_fast: bool = False,
    retry_count: int = 3,
    retry_delay: float = 1.0,
    logger: LoggerPort | None = None,
) -> bool:
    """Start the metrics server through the canonical metrics service seam."""
    metrics_service = get_metrics_service()
    if logger is not None:
        metrics_service.logger = logger
    result = metrics_service.start(
        port=port,
        addr=addr,
        fail_fast=fail_fast,
        retry_count=retry_count,
        retry_delay=retry_delay,
    )
    if fail_fast and not result.success and result.error is not None:
        raise MetricsServerError(port=port, reason=result.error)
    return bool(result.success)


def push_metrics_to_gateway(
    run_label: str = "bioetl",
    *,
    pipeline_name: str | None = None,
    run_type: str | None = None,
    grouping_key_extra: Mapping[str, str] | None = None,
    metric_names: tuple[str, ...] | None = None,
    workflow_name: str | None = None,
    pipeline_names: tuple[str, ...] = (),
    logger: LoggerPort | None = None,
) -> bool:
    """Push metrics through the canonical composition-owned observability seam."""

    settings = _config_access.get_settings()
    observability = getattr(settings, "observability", None)
    if not getattr(observability, "metrics_enabled", True):
        return False
    gateway = getattr(settings, "pushgateway_url", None) or _PUSHGATEWAY_FALLBACK
    grouping_key = _publication_grouping_key(
        pipeline_name, run_type, grouping_key_extra
    )
    if metric_names is None:
        grouping_key = _ensure_publication_seeds(
            settings=settings,
            pipeline_name=pipeline_name,
            run_type=run_type,
            pipeline_names=pipeline_names,
            workflow_name=workflow_name,
            logger=logger,
        )
    if workflow_name is not None:
        publication_logger = logger or bootstrap_logger(
            pipeline=pipeline_name or "unknown"
        )
        publication_logger = publication_logger.bind(
            workflow_name=workflow_name,
            pipeline_names=pipeline_names,
            run_type=run_type,
        )
        result = bootstrap_metrics_service(logger=publication_logger).push_to_gateway(
            gateway=gateway,
            run_label=run_label,
            grouping_key=grouping_key,
            metric_names=metric_names,
        )
    else:
        metrics_service = get_metrics_service()
        if logger is not None:
            metrics_service.logger = logger
        result = metrics_service.push_to_gateway(
            gateway=gateway,
            run_label=run_label,
            grouping_key=grouping_key,
            metric_names=metric_names,
        )
    return bool(result.success)


def _publication_grouping_key(
    pipeline_name: str | None, run_type: str | None, extra: Mapping[str, str] | None
) -> dict[str, str]:
    """Build explicit publication labels with caller overrides applied last."""
    grouping_key: dict[str, str] = {}
    if pipeline_name:
        grouping_key["pipeline"] = pipeline_name
    if run_type:
        grouping_key["run_type"] = run_type
    if extra:
        grouping_key.update(extra)
    return grouping_key


def _seed_run_type(run_type: str | None, workflow_name: str | None) -> str:
    return resolve_seed_run_type(run_type, workflow_name)


def _ensure_publication_seeds(
    *,
    settings: Settings,
    pipeline_name: str | None,
    run_type: str | None,
    pipeline_names: tuple[str, ...],
    workflow_name: str | None,
    logger: LoggerPort | None,
) -> dict[str, str]:
    seed_pipelines = tuple(
        name
        for name in ((pipeline_name,) if pipeline_name else pipeline_names)
        if isinstance(name, str) and name.strip()
    )
    seed_run_type = _seed_run_type(run_type, workflow_name)
    for seed_pipeline in seed_pipelines:
        if not seed_run_type:
            continue
        ensure_required_control_plane_publication_series(
            pipeline=seed_pipeline,
            run_type=seed_run_type,
        )
    refresh_control_plane_integrity_metrics(settings, logger=logger)
    # Let the infrastructure partition samples by their own bounded scope.
    # Applying the caller scope to a full multi-pipeline registry either
    # relabels unrelated samples or duplicates them across gateway groups.
    return {}


def delete_metrics_from_gateway(
    run_label: str = "bioetl",
    *,
    pipeline_name: str | None = None,
    run_type: str | None = None,
    logger: LoggerPort | None = None,
) -> bool:
    """Delete metrics through the canonical composition-owned observability seam."""

    settings = _config_access.get_settings()
    gateway = getattr(settings, "pushgateway_url", None) or _PUSHGATEWAY_FALLBACK
    grouping_key: dict[str, str] = {}
    if pipeline_name:
        grouping_key["pipeline"] = pipeline_name
    if run_type:
        grouping_key["run_type"] = run_type
    metrics_service = get_metrics_service()
    if logger is not None:
        metrics_service.logger = logger
    result = metrics_service.delete_from_gateway(
        gateway=gateway,
        run_label=run_label,
        grouping_key=grouping_key,
    )
    return bool(result.success)


def get_audit_service() -> AuditInspectionServiceProtocol:
    """Load the audit diagnostics service through composition on demand."""

    return _services.get_audit_service()


def get_checkpoint_service() -> CheckpointServiceProtocol:
    """Load the checkpoint diagnostics service through composition on demand."""

    return _services.get_checkpoint_service()


def get_metrics_service() -> MetricsService:
    """Load the metrics diagnostics service through composition on demand."""

    return _services.get_metrics_service()


def get_observability_workflow_service() -> ObservabilityWorkflowServiceProtocol:
    """Load the canonical observability workflow service on demand."""

    return _services.get_observability_workflow_service()


async def inspect_run_dossier(
    run_id: str,
    *,
    audit_limit: int = 100,
) -> RunForensicDossierResult:
    """Inspect one run through the canonical observability workflow seam."""
    workflow_service = get_observability_workflow_service()
    return await workflow_service.inspect_run_dossier(
        run_id,
        audit_limit=audit_limit,
    )


def get_health_service() -> HealthServiceProtocol:
    """Load the health diagnostics service through composition on demand."""

    return _services.get_health_service()


def get_quarantine_service() -> QuarantineService:
    """Load the quarantine diagnostics service through composition on demand."""

    return _services.get_quarantine_service()


def get_run_manifest_service() -> RunManifestInspectionServiceProtocol:
    """Load the run-manifest diagnostics service through composition on demand."""

    return _services.get_run_manifest_service()


def get_lineage_service() -> LineageInspectionServiceProtocol:
    """Load the lineage diagnostics service through composition on demand."""

    return _services.get_lineage_service()


def get_observability_diagnostics_bundle() -> ObservabilityDiagnosticsBundle:
    """Return the canonical unified observability diagnostics bundle."""

    return ObservabilityDiagnosticsBundle(
        health_service=get_health_service(),
        checkpoint_service=get_checkpoint_service(),
        audit_service=get_audit_service(),
        metrics_service=get_metrics_service(),
        quarantine_service=get_quarantine_service(),
        run_manifest_service=get_run_manifest_service(),
        lineage_service=get_lineage_service(),
        workflow_service=get_observability_workflow_service(),
    )


def create_run_report_store() -> RunReportStorePort:
    """Create a report store for one explicit bootstrap or CLI invocation."""
    return FileRunReportStoreAdapter()
