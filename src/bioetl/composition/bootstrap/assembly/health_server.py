"""Lightweight assembly helpers for health-listener dependencies."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from bioetl.composition.bootstrap.assembly.checkpoint import (
    bootstrap_checkpoint_adapter,
)
from bioetl.domain.control_plane.run_evidence_location import (
    EvidenceLocationLookupCode,
)

from bioetl.application.observability.control_plane_integrity_metrics import (
    ControlPlaneIntegrityMetricsService,
)
from bioetl.application.observability.control_plane_archive import (
    resolve_control_plane_archive_root,
)
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.application.services.run_reports.evidence_location_paths import (
    default_evidence_root_alias_registry,
)
from bioetl.application.services.run_reports.paths import resolve_report_root
from bioetl.composition.control_plane_paths import FileEvidenceReadContextFactory
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.control_plane.evidence_location_path_safety import (
    assert_path_within_trusted_base,
)
from bioetl.infrastructure.control_plane.file_evidence_location_store import (
    FileEvidenceLocationStore,
)
from bioetl.application.observability.control_plane_evidence import (
    ControlPlaneEvidenceService,
)
from bioetl.composition.runtime_builders.config_access import get_settings
from bioetl.composition.bootstrap.runtime.logger_bootstrap import bootstrap_logger
from bioetl.composition.observability_runtime import create_run_report_store
from bioetl.domain.ports import (
    CheckpointPort,
    HealthCheckResult,
    HealthMetricsExpositionPort,
    HealthMonitorPort,
    HealthStatePort,
    LineageStorePort,
    MetricsPort,
    RawRunManifestInspectionPort,
    RunLedgerPort,
    RunManifestPort,
    RunReportStorePort,
    WorkflowManifestPort,
)
from bioetl.domain.types import HealthStatus
from bioetl.infrastructure.control_plane.file_archive_store import FileArchiveStore
from bioetl.infrastructure.control_plane.file_artifact_lifecycle_store import (
    FileControlPlaneArtifactLifecycleStore,
)
from bioetl.infrastructure.control_plane.file_lineage_store import FileLineageStore
from bioetl.infrastructure.control_plane.file_run_ledger_store import (
    FileRunLedgerStore,
)
from bioetl.infrastructure.control_plane.file_run_manifest_store import (
    FileRunManifestStore,
)
from bioetl.infrastructure.control_plane.replay_object_verifier import (
    ReplayObjectVerifier,
)
from bioetl.infrastructure.control_plane.file_workflow_manifest_store import (
    FileWorkflowManifestStore,
)
from bioetl.infrastructure.observability.health_metrics_exposition import (
    HealthMetricsExpositionAdapter,
)
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics

from bioetl.infrastructure.adapters.http.health_monitor import ProviderHealthMonitor

if TYPE_CHECKING:
    from bioetl.domain.control_plane import RunManifest

__all__ = [
    "HealthServerDependencies",
    "create_health_server_dependencies",
]


@dataclass(frozen=True, slots=True)
class HealthServerDependencies:
    """Dependencies required by the HTTP health server."""

    health_monitor: HealthMonitorPort
    metrics: MetricsPort
    checkpoint_port: CheckpointPort
    run_manifest_port: RunManifestPort
    run_ledger_port: RunLedgerPort
    workflow_manifest_port: WorkflowManifestPort
    metrics_exposition: HealthMetricsExpositionPort
    control_plane_evidence_service: ControlPlaneEvidenceService | None = None
    evidence_location_resolver: EvidenceLocationResolver | None = None
    checkpoint_port_for_selected_run: (
        Callable[[str, str, str | None], CheckpointPort | None] | None
    ) = None
    control_plane_integrity_refresher: ControlPlaneIntegrityMetricsService | None = None
    data_root: Path = Path()
    run_report_store: RunReportStorePort = field(
        default_factory=create_run_report_store
    )


@dataclass(frozen=True, slots=True)
class _ReadOnlyHealthMonitor:
    """Minimal provider-health monitor for read-only dashboard helper backends."""

    metrics: MetricsPort

    def update_from_health_check_result(
        self,
        result: HealthCheckResult,
        logger: object | None = None,
    ) -> HealthStatus:
        _ = logger  # protocol-compatible optional logger for real monitors
        return result.status

    def record_success(self, provider: str) -> HealthStatus:
        _ = provider  # protocol-compatible provider identity
        return HealthStatus.HEALTHY

    def record_error(self, provider: str) -> HealthStatus:
        _ = provider  # protocol-compatible provider identity
        return HealthStatus.DEGRADED

    def get_all_states(self) -> Mapping[str, HealthStatePort]:
        return {}


@dataclass(frozen=True, slots=True)
class _RunManifestPorts:
    manifest_port: RunManifestPort
    ledger_port: RunLedgerPort
    workflow_manifest_port: WorkflowManifestPort
    lineage_port: LineageStorePort


def _ledger_port_for_evidence_root(
    *,
    data_root: Path,
    report_root: Path,
    fallback: RunLedgerPort,
    metrics: MetricsPort,
) -> Callable[[RunManifest], RunLedgerPort]:
    """Read the ledger from the run evidence root when the live catalog has only the manifest."""
    locations = FileEvidenceLocationStore(report_root=report_root)
    aliases = default_evidence_root_alias_registry(dashboard_data_root=data_root)
    cache: dict[Path, RunLedgerPort] = {}

    def _resolve(manifest: RunManifest) -> RunLedgerPort:
        pipeline_name = manifest.pipeline_name
        run_id = str(manifest.run_id)
        location = locations.get(kind="pipeline", owner=pipeline_name, run_id=run_id)
        if location is None:
            return fallback
        alias_base = aliases.absolute_base(location.root_alias)
        evidence_root = assert_path_within_trusted_base(
            aliases.resolve_data_root(
                root_alias=location.root_alias,
                relative_data_root=location.relative_data_root,
            ),
            trusted_base=alias_base,
            field_name="relative_data_root",
        )
        cached = cache.get(evidence_root)
        if cached is None:
            cached = FileRunLedgerStore(
                base_path=evidence_root / "output" / "control" / "run_ledger",
                metrics=metrics,
            )
            cache[evidence_root] = cached
        return cached

    return _resolve


def _create_control_plane_ports(
    metrics: MetricsPort,
    *,
    data_root: Path | None = None,
) -> _RunManifestPorts:
    """Create file-backed read ports without importing full pipeline runtime."""
    settings = get_settings()
    resolved_data_root = data_root if data_root is not None else Path(settings.data_dir)
    output_root = resolved_data_root / "output" / "control"
    return _RunManifestPorts(
        manifest_port=FileRunManifestStore(
            base_path=output_root / "run_manifest",
            catalog_index_path=(
                getattr(settings, "manifest_catalog_index_path", None)
                or output_root / "_manifest_catalog_index" / "validated.v1.jsonl.gz"
            ),
            catalog_logger=bootstrap_logger("manifest_catalog"),
            metrics=metrics,
            replay_object_verifier=ReplayObjectVerifier(
                config_root=output_root / "effective_config",
                lock_root=output_root / "dependency_locks",
                bronze_root=resolved_data_root / "output" / "bronze",
                iuphar_configs_root=resolve_configs_root(),
            ),
        ),
        ledger_port=FileRunLedgerStore(
            base_path=output_root / "run_ledger",
            metrics=metrics,
        ),
        workflow_manifest_port=FileWorkflowManifestStore(
            base_path=output_root / "workflow_manifest",
            metrics=metrics,
        ),
        lineage_port=FileLineageStore(
            base_path=output_root / "lineage",
            metrics=metrics,
        ),
    )


def _checkpoint_port_for_selected_run(
    resolver: EvidenceLocationResolver,
) -> Callable[[str, str, str | None], CheckpointPort | None]:
    """Open the checkpoint store that belongs to the selected run evidence root."""
    cache: dict[Path, CheckpointPort] = {}

    def _resolve(
        pipeline: str,
        run_id: str,
        runtime_source_id: str | None,
    ) -> CheckpointPort | None:
        result = resolver.resolve(
            kind="pipeline",
            owner=pipeline,
            run_id=run_id,
            expected_runtime_source_id=runtime_source_id,
        )
        if result.code in {
            EvidenceLocationLookupCode.LOCATION_INVALID,
            EvidenceLocationLookupCode.IDENTITY_CONFLICT,
        }:
            raise ValueError("Selected checkpoint evidence location is unavailable")
        if not result.is_open or result.data_root is None:
            return None
        cached = cache.get(result.data_root)
        if cached is None:
            cached = bootstrap_checkpoint_adapter("", data_root=result.data_root)
            cache[result.data_root] = cached
        return cached

    return _resolve


def _build_evidence_location_resolver(
    *,
    metrics: MetricsPort,
    data_root: Path,
    report_root: Path,
) -> EvidenceLocationResolver:
    """Read locators from the report catalog and open the recorded data root."""
    settings = get_settings()
    return EvidenceLocationResolver(
        locations=FileEvidenceLocationStore(report_root=report_root),
        aliases=default_evidence_root_alias_registry(dashboard_data_root=data_root),
        opener=FileEvidenceReadContextFactory(
            metrics=metrics,
            archive_root=resolve_control_plane_archive_root(
                Path(settings.archive_root)
                if settings.archive_root is not None
                else None
            ),
            report_root=report_root,
        ),
    )


def create_health_server_dependencies(
    *,
    metrics: MetricsPort | None = None,
    checkpoint_port_factory: Callable[[str], CheckpointPort],
    data_root: Path | None = None,
) -> HealthServerDependencies:
    """Build listener dependencies without provider/pipeline factory imports."""
    resolved_metrics = metrics or PrometheusMetrics()
    settings = get_settings()
    resolved_data_root = (
        data_root if data_root is not None else Path(settings.data_dir)
    ).resolve()
    control_plane_ports = _create_control_plane_ports(
        resolved_metrics,
        data_root=resolved_data_root,
    )
    report_root = (
        Path(settings.report_root)
        if settings.report_root is not None
        else Path("reports") / "run-reports"
    )
    evidence_location_resolver = _build_evidence_location_resolver(
        metrics=resolved_metrics,
        data_root=resolved_data_root,
        report_root=report_root,
    )
    return HealthServerDependencies(
        health_monitor=ProviderHealthMonitor(metrics=resolved_metrics),
        metrics=resolved_metrics,
        checkpoint_port=checkpoint_port_factory(""),
        run_manifest_port=control_plane_ports.manifest_port,
        run_ledger_port=control_plane_ports.ledger_port,
        workflow_manifest_port=control_plane_ports.workflow_manifest_port,
        control_plane_evidence_service=ControlPlaneEvidenceService(
            archive_verifier=FileArchiveStore(
                resolved_data_root,
                resolve_control_plane_archive_root(
                    Path(settings.archive_root)
                    if settings.archive_root is not None
                    else None
                ),
                resolve_report_root(root=settings.report_root),
            ),
            ledger_port=control_plane_ports.ledger_port,
            lineage_store=control_plane_ports.lineage_port,
            manifest_inspector=(
                control_plane_ports.manifest_port
                if isinstance(
                    control_plane_ports.manifest_port,
                    RawRunManifestInspectionPort,
                )
                else None
            ),
            lifecycle_planner=FileControlPlaneArtifactLifecycleStore(
                base_path=resolved_data_root / "output" / "control",
                metrics=resolved_metrics,
            ),
        ),
        control_plane_integrity_refresher=ControlPlaneIntegrityMetricsService(
            manifest_port=control_plane_ports.manifest_port,
            ledger_port=control_plane_ports.ledger_port,
            metrics=resolved_metrics,
            ledger_port_for_manifest=_ledger_port_for_evidence_root(
                data_root=resolved_data_root,
                report_root=report_root,
                fallback=control_plane_ports.ledger_port,
                metrics=resolved_metrics,
            ),
        ),
        metrics_exposition=HealthMetricsExpositionAdapter(),
        data_root=resolved_data_root,
        run_report_store=create_run_report_store(),
        evidence_location_resolver=evidence_location_resolver,
        checkpoint_port_for_selected_run=_checkpoint_port_for_selected_run(
            evidence_location_resolver
        ),
    )
