"""Protocol surface for HealthServer observability routing."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, cast

from bioetl.application.observability.control_plane_evidence import (
    ControlPlaneEvidenceService,
)
from bioetl.application.services.evidence_location.resolver import (
    EvidenceLocationResolver,
)
from bioetl.application.services.quality.quarantine_service import QuarantineService
from bioetl.domain.control_plane import RunLedgerEntry
from bioetl.domain.ports import (
    CheckpointPort,
    HealthMetricsExpositionPort,
    HealthMonitorPort,
    MetricsPort,
    RunLedgerPort,
    RunManifestPort,
    RunReportStorePort,
    WorkflowManifestPort,
)
from bioetl.domain.types import RunID
from bioetl.interfaces.http._health_server_control_plane_metrics_refresh import (
    ControlPlaneMetricsRefresher,
)
from bioetl.interfaces.http._selected_run_status_cache import SelectedRunStatusCache
from bioetl.interfaces.http._selector_catalog import SelectorCatalog


class _HealthResponseSupport(Protocol):
    async def _send_response(
        self,
        writer: asyncio.StreamWriter,
        status_code: int,
        message: str,
    ) -> None: ...

    async def _send_payload_response(
        self,
        writer: asyncio.StreamWriter,
        status_code: int,
        payload: dict[str, object],
    ) -> None: ...


class _RunLedgerLookup(Protocol):
    def list_entries_by_run_id(self, run_id: RunID) -> list[RunLedgerEntry]: ...


class _HealthObservabilityRoutingHost(_HealthResponseSupport, Protocol):
    async def _send_text_response(
        self,
        writer: asyncio.StreamWriter,
        status_code: int,
        body: str,
        *,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None: ...

    @property
    def _run_report_store(self) -> RunReportStorePort: ...

    @property
    def _run_manifest_port(self) -> RunManifestPort | None: ...

    @property
    def _forensic_endpoint_limiter(self) -> asyncio.Semaphore: ...

    @property
    def _selected_run_status_cache(self) -> SelectedRunStatusCache: ...

    @property
    def _prometheus_base_url(self) -> str: ...

    @property
    def _run_ledger_port(self) -> _RunLedgerLookup | None: ...

    def _read_required_param(self, query: dict[str, str], name: str) -> str: ...

    @staticmethod
    def _read_optional_param(query: dict[str, str], name: str) -> str | None: ...


class _HealthRoutingHost(_HealthResponseSupport, Protocol):
    @property
    def _run_report_store(self) -> RunReportStorePort: ...

    @property
    def _control_plane_evidence_service(
        self,
    ) -> ControlPlaneEvidenceService | None: ...

    @property
    def _evidence_location_resolver(self) -> EvidenceLocationResolver | None: ...

    @property
    def _forensic_endpoint_limiter(self) -> asyncio.Semaphore: ...

    @property
    def _selector_endpoint_limiter(self) -> asyncio.Semaphore: ...

    @property
    def _selector_catalog(self) -> SelectorCatalog: ...

    @property
    def _checkpoint_port(self) -> CheckpointPort | None: ...

    @property
    def _run_manifest_port(self) -> RunManifestPort | None: ...

    @property
    def _run_ledger_port(self) -> RunLedgerPort | None: ...

    @property
    def _workflow_manifest_port(self) -> WorkflowManifestPort | None: ...

    @property
    def _data_root(self) -> str | None: ...

    @property
    def _runtime_source_id(self) -> str | None: ...

    def _read_required_param(self, query: dict[str, str], name: str) -> str: ...

    @staticmethod
    def _read_optional_param(query: dict[str, str], name: str) -> str | None: ...

    @staticmethod
    def _is_all_scope_token(value: str | None) -> bool: ...

    def _read_int_param(
        self,
        query: dict[str, str],
        name: str,
        default: int,
        *,
        minimum: int,
    ) -> int: ...

    @classmethod
    def _read_scope_csv_param(
        cls,
        query: dict[str, str],
        name: str,
    ) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class HealthServerControlPlaneDeps:
    """Collaborator bag for optional health-server control-plane ports."""

    health_monitor: HealthMonitorPort | None = None
    quarantine_service: QuarantineService | None = None
    checkpoint_port: CheckpointPort | None = None
    run_manifest_port: RunManifestPort | None = None
    run_ledger_port: RunLedgerPort | None = None
    workflow_manifest_port: WorkflowManifestPort | None = None
    control_plane_evidence_service: ControlPlaneEvidenceService | None = None
    control_plane_integrity_refresher: ControlPlaneMetricsRefresher | None = None
    metrics_exposition: HealthMetricsExpositionPort | None = None
    metrics: MetricsPort | None = None
    runtime_source_id: str | None = None
    run_report_store: RunReportStorePort | None = None
    evidence_location_resolver: EvidenceLocationResolver | None = None
    checkpoint_port_for_selected_run: (
        Callable[[str, str, str | None], CheckpointPort | None] | None
    ) = None


def legacy_evidence_resolver(
    recognized: Mapping[str, object],
) -> EvidenceLocationResolver | None:
    """Cast a legacy kwarg without nesting the bag constructor."""
    return cast(
        EvidenceLocationResolver | None,
        recognized.get("evidence_location_resolver"),
    )


def build_legacy_control_plane_deps(
    recognized: Mapping[str, object],
) -> HealthServerControlPlaneDeps:
    """Build HealthServerControlPlaneDeps from validated legacy port kwargs."""
    return HealthServerControlPlaneDeps(
        health_monitor=cast(HealthMonitorPort | None, recognized.get("health_monitor")),
        quarantine_service=cast(
            QuarantineService | None, recognized.get("quarantine_service")
        ),
        checkpoint_port=cast(CheckpointPort | None, recognized.get("checkpoint_port")),
        run_manifest_port=cast(
            RunManifestPort | None, recognized.get("run_manifest_port")
        ),
        run_ledger_port=cast(RunLedgerPort | None, recognized.get("run_ledger_port")),
        workflow_manifest_port=cast(
            WorkflowManifestPort | None, recognized.get("workflow_manifest_port")
        ),
        control_plane_evidence_service=cast(
            ControlPlaneEvidenceService | None,
            recognized.get("control_plane_evidence_service"),
        ),
        control_plane_integrity_refresher=cast(
            ControlPlaneMetricsRefresher | None,
            recognized.get("control_plane_integrity_refresher"),
        ),
        metrics_exposition=cast(
            HealthMetricsExpositionPort | None, recognized.get("metrics_exposition")
        ),
        metrics=cast(MetricsPort | None, recognized.get("metrics")),
        runtime_source_id=cast(str | None, recognized.get("runtime_source_id")),
        run_report_store=cast(
            RunReportStorePort | None, recognized.get("run_report_store")
        ),
        evidence_location_resolver=legacy_evidence_resolver(recognized),
    )
