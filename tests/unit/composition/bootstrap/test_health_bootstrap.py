# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# pyright: reportUndefinedVariable=false
# pyright: reportPossiblyUnboundVariable=false
# pyright: reportTypedDictNotRequiredAccess=false
# pyright: reportOptionalSubscript=false
# pyright: reportOptionalOperand=false
# pyright: reportOptionalCall=false
# pyright: reportOptionalIterable=false
# pyright: reportIncompatibleMethodOverride=false
# pyright: reportIncompatibleVariableOverride=false
# pyright: reportUninitializedInstanceVariable=false
# pyright: reportReturnType=false
# pyright: reportInvalidCast=false
# pyright: reportAssignmentType=false
# pyright: reportImplicitAbstractClass=false
# pyright: reportFunctionMemberAccess=false
# pyright: reportConstantRedefinition=false
# pyright: reportInvalidTypeForm=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for bootstrap health functions.

Tests bootstrap functions for HealthService and health server dependencies.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bioetl.application.observability.control_plane_integrity_metrics import (
    ControlPlaneIntegrityMetricsService,
)
from bioetl.application.services.ops.health_service import HealthService
from bioetl.composition.bootstrap.cli.health import (
    HealthServerDependencies,
    bootstrap_health_server_dependencies,
    bootstrap_health_server_quarantine_service,
    bootstrap_health_service,
)
from bioetl.composition.bootstrap.assembly.health_server import (
    create_health_server_dependencies,
)
from bioetl.domain.ports import (
    CheckpointPort,
    HealthMonitorPort,
    MetricsPort,
    RunLedgerPort,
    RunManifestPort,
    WorkflowManifestPort,
)
from bioetl.domain.ports.health_check import HealthCheckResult, HealthStatePort
from bioetl.domain.types import HealthStatus
from bioetl.infrastructure.observability.noop_logger import NoOpLogger
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.control_plane import FileRunManifestStore
from bioetl.infrastructure.time import SystemClock
from tests.helpers.control_plane import InMemoryRunLedgerStore, InMemoryRunManifestStore


@dataclass(frozen=True, slots=True)
class _FakeHealthMonitor:
    metrics: MetricsPort

    def update_from_health_check_result(
        self,
        result: HealthCheckResult,
        logger: object | None = None,
    ) -> HealthStatus:
        return result.status

    def record_success(self, provider: str) -> HealthStatus:
        return HealthStatus.HEALTHY

    def record_error(self, provider: str) -> HealthStatus:
        return HealthStatus.DEGRADED

    def get_all_states(self) -> Mapping[str, HealthStatePort]:
        return {}


@pytest.mark.unit
class TestHealthServerDependencies:
    """Tests for HealthServerDependencies dataclass."""

    def test_health_server_dependencies_is_frozen(self):
        """Test that HealthServerDependencies is immutable."""
        metrics = PrometheusMetrics()
        monitor = _FakeHealthMonitor(metrics=metrics)
        checkpoint_port = MagicMock()
        manifest_store = InMemoryRunManifestStore()
        ledger_store = InMemoryRunLedgerStore()
        workflow_manifest_store = MagicMock()

        exposition = MagicMock(name="metrics_exposition")
        deps = HealthServerDependencies(
            health_monitor=monitor,
            metrics=metrics,
            checkpoint_port=checkpoint_port,
            run_manifest_port=manifest_store,
            run_ledger_port=ledger_store,
            workflow_manifest_port=workflow_manifest_store,
            metrics_exposition=exposition,
        )

        with pytest.raises(AttributeError):
            deps.metrics = PrometheusMetrics()  # type: ignore

    def test_health_server_dependencies_has_slots(self):
        """Test that HealthServerDependencies uses slots for efficiency."""
        assert hasattr(HealthServerDependencies, "__slots__")

    def test_health_server_dependencies_stores_components(self):
        """Test that HealthServerDependencies stores components correctly."""
        metrics = PrometheusMetrics()
        monitor = _FakeHealthMonitor(metrics=metrics)
        checkpoint_port = MagicMock()
        manifest_store = InMemoryRunManifestStore()
        ledger_store = InMemoryRunLedgerStore()
        workflow_manifest_store = MagicMock()

        exposition = MagicMock(name="metrics_exposition")
        deps = HealthServerDependencies(
            health_monitor=monitor,
            metrics=metrics,
            checkpoint_port=checkpoint_port,
            run_manifest_port=manifest_store,
            run_ledger_port=ledger_store,
            workflow_manifest_port=workflow_manifest_store,
            metrics_exposition=exposition,
        )

        assert deps.health_monitor is monitor
        assert deps.metrics is metrics
        assert deps.checkpoint_port is checkpoint_port
        assert deps.run_manifest_port is manifest_store
        assert deps.run_ledger_port is ledger_store
        assert deps.workflow_manifest_port is workflow_manifest_store
        assert deps.metrics_exposition is exposition

    def test_explicit_data_root_owns_all_control_plane_read_ports(
        self,
        tmp_path: Path,
    ) -> None:
        checkpoint_port = MagicMock()
        deps = create_health_server_dependencies(
            checkpoint_port_factory=lambda _pipeline: checkpoint_port,
            data_root=tmp_path,
        )

        assert deps.data_root == tmp_path.resolve()
        assert deps.checkpoint_port is checkpoint_port
        control_root = tmp_path.resolve() / "output" / "control"
        assert deps.run_manifest_port.base_path == control_root / "run_manifest"
        assert deps.run_ledger_port.base_path == control_root / "run_ledger"
        assert deps.workflow_manifest_port.base_path == (
            control_root / "workflow_manifest"
        )
        assert isinstance(
            deps.control_plane_integrity_refresher,
            ControlPlaneIntegrityMetricsService,
        )
        assert (
            deps.control_plane_integrity_refresher.manifest_port
            is deps.run_manifest_port
        )
        assert (
            deps.control_plane_integrity_refresher.ledger_port is deps.run_ledger_port
        )

    def test_integrity_refresh_reads_ledger_from_evidence_data_root(
        self,
        tmp_path: Path,
    ) -> None:
        from types import SimpleNamespace

        from bioetl.composition.bootstrap.assembly import health_server
        from bioetl.domain.control_plane.run_evidence_location import (
            EvidenceLocationKind,
            build_run_evidence_location,
        )
        from bioetl.infrastructure.control_plane.file_evidence_location_store import (
            FileEvidenceLocationStore,
        )

        report_root = tmp_path / "reports"
        report_root.mkdir()
        run_id = "7c414bc9-bce5-5d5a-bd70-11250f5b7532"
        FileEvidenceLocationStore(report_root=report_root).register(
            build_run_evidence_location(
                kind=EvidenceLocationKind.PIPELINE,
                owner="chembl_target",
                run_id=run_id,
                runtime_source_id="a" * 64,
                root_alias="dashboard_data",
                relative_data_root="campaigns/gd35-seed-01",
            )
        )
        settings = health_server.get_settings()
        patched = SimpleNamespace(
            data_dir=settings.data_dir,
            report_root=report_root,
            archive_root=settings.archive_root,
            manifest_catalog_index_path=getattr(
                settings, "manifest_catalog_index_path", None
            ),
        )
        with patch.object(health_server, "get_settings", return_value=patched):
            deps = create_health_server_dependencies(
                checkpoint_port_factory=lambda _pipeline: MagicMock(),
                data_root=tmp_path,
            )
        resolver = deps.control_plane_integrity_refresher.ledger_port_for_manifest
        assert resolver is not None
        ledger = resolver(SimpleNamespace(pipeline_name="chembl_target", run_id=run_id))
        assert ledger.base_path == (
            tmp_path.resolve()
            / "campaigns"
            / "gd35-seed-01"
            / "output"
            / "control"
            / "run_ledger"
        )


@pytest.mark.unit
class TestBootstrapHealthService:
    """Tests for bootstrap_health_service function."""

    def test_bootstrap_health_service_returns_health_service(self):
        """Test that bootstrap_health_service returns HealthService."""
        result = bootstrap_health_service()

        assert isinstance(result, HealthService)

    def test_bootstrap_health_service_wires_noop_logger(self):
        """Test that bootstrap_health_service wires NoOpLogger."""
        result = bootstrap_health_service()

        # HealthService uses logger attribute (dataclass)
        assert isinstance(result.logger, NoOpLogger)

    def test_bootstrap_health_service_wires_composition_aware_factory(self):
        """Test that bootstrap_health_service wires provider-aware factory wrapper."""
        result = bootstrap_health_service()

        factory = result._factory
        assert hasattr(factory, "create")
        assert hasattr(factory, "list_providers")
        assert callable(factory.create)
        assert callable(factory.list_providers)

    def test_bootstrap_health_service_wires_system_clock(self):
        """Test that bootstrap_health_service wires SystemClock."""
        result = bootstrap_health_service()

        assert isinstance(result.clock, SystemClock)

    def test_bootstrap_health_service_delegates_to_canonical_assembly(self):
        """CLI health bootstrap should delegate service construction to assembly."""
        expected_service = MagicMock(spec=HealthService)

        with patch(
            "bioetl.composition.bootstrap.cli.health.create_health_service",
            return_value=expected_service,
        ) as mock_create:
            result = bootstrap_health_service()

        assert result is expected_service
        mock_create.assert_called_once()


@pytest.mark.unit
class TestBootstrapHealthServerDependencies:
    """Tests for bootstrap_health_server_dependencies function."""

    def test_bootstrap_returns_health_server_dependencies(self):
        """Test that bootstrap_health_server_dependencies returns HealthServerDependencies."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result, HealthServerDependencies)

    def test_bootstrap_creates_prometheus_metrics(self):
        """Test that bootstrap_health_server_dependencies creates PrometheusMetrics."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.metrics, MetricsPort)
        assert isinstance(result.metrics, PrometheusMetrics)

    def test_bootstrap_creates_provider_health_monitor(self):
        """Test that bootstrap_health_server_dependencies creates a health monitor."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.health_monitor, HealthMonitorPort)

    def test_bootstrap_wires_run_manifest_port(self):
        """Test that bootstrap_health_server_dependencies exposes a manifest catalog."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.run_manifest_port, RunManifestPort)

    @pytest.mark.parametrize("external_index", (False, True))
    def test_bootstrap_wires_writable_catalog_index(self, tmp_path, external_index):
        data_root = tmp_path / "data"
        override = tmp_path / "state" / "catalog.jsonl.gz" if external_index else None
        settings = Settings(data_dir=data_root, manifest_catalog_index_path=override)
        with patch(
            "bioetl.composition.bootstrap.assembly.health_server.get_settings",
            return_value=settings,
        ):
            result = bootstrap_health_server_dependencies()
        store = result.run_manifest_port
        assert isinstance(store, FileRunManifestStore)
        assert store.base_path == data_root / "output" / "control" / "run_manifest"
        assert store.catalog_index_path == (
            override
            or data_root
            / "output/control/_manifest_catalog_index/validated.v1.jsonl.gz"
        )

    def test_bootstrap_wires_checkpoint_port(self):
        """Test that bootstrap_health_server_dependencies exposes checkpoint reads."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.checkpoint_port, CheckpointPort)

    def test_bootstrap_wires_run_ledger_port(self):
        """Test that bootstrap_health_server_dependencies exposes a run ledger."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.run_ledger_port, RunLedgerPort)

    def test_bootstrap_wires_workflow_manifest_port(self):
        """Test that bootstrap exposes workflow manifests for selector aliases."""
        result = bootstrap_health_server_dependencies()

        assert isinstance(result.workflow_manifest_port, WorkflowManifestPort)

    def test_bootstrap_wires_metrics_to_health_monitor(self):
        """Test that the metrics are wired to the health monitor."""
        result = bootstrap_health_server_dependencies()

        # ProviderHealthMonitor uses metrics attribute (dataclass)
        assert result.health_monitor.metrics is result.metrics

    def test_bootstrap_creates_new_instances_each_call(self):
        """Test that each call creates new instances."""
        result1 = bootstrap_health_server_dependencies()
        result2 = bootstrap_health_server_dependencies()

        assert result1 is not result2
        assert result1.metrics is not result2.metrics
        assert result1.health_monitor is not result2.health_monitor
        assert result1.checkpoint_port is not result2.checkpoint_port
        assert result1.run_manifest_port is not result2.run_manifest_port
        assert result1.run_ledger_port is not result2.run_ledger_port

    def test_bootstrap_dependencies_delegate_to_canonical_assembly(self):
        """Health listener dependency wiring should delegate to assembly."""
        expected_dependencies = MagicMock(spec=HealthServerDependencies)

        with patch(
            "bioetl.composition.bootstrap.cli.health.create_health_server_dependencies",
            return_value=expected_dependencies,
        ) as mock_create:
            result = bootstrap_health_server_dependencies()

        assert result is expected_dependencies
        mock_create.assert_called_once()

    def test_quarantine_service_delegates_to_cli_service_builder(self):
        """Health-server quarantine wiring should reuse canonical CLI assembly."""
        expected_service = MagicMock()

        with patch(
            "bioetl.composition.bootstrap.cli.health.build_cli_quarantine_service",
            return_value=expected_service,
        ) as mock_build:
            result = bootstrap_health_server_quarantine_service()

        assert result is expected_service
        mock_build.assert_called_once()
        kwargs = mock_build.call_args.kwargs
        assert kwargs["run_manifest_service_factory"] is None
        assert kwargs["clock_factory"] is SystemClock


@pytest.mark.unit
@pytest.mark.parametrize(
    "status,value", [("healthy", 2), ("degraded", 1), ("unhealthy", 0)]
)
def test_diagnostic_probe_persists_measured_health_without_recounting(
    tmp_path, status, value
):
    from bioetl.application.services.ops.health_service import HealthResult
    from bioetl.composition.bootstrap.assembly.health_service import (
        _HealthCheckDataSourceFactory,
    )
    from bioetl.infrastructure.control_plane.file_provider_health_evidence import (
        FileProviderHealthEvidenceStore,
    )
    from tests.fakes.metrics_fake import RecordingMetrics
    from tests.helpers.clock import FIXED_TEST_TIME, FixedClock

    now = FIXED_TEST_TIME
    metrics = RecordingMetrics()
    factory = _HealthCheckDataSourceFactory(
        logger=NoOpLogger(), metrics=metrics, settings=MagicMock()
    )
    with (
        patch(
            "bioetl.composition.bootstrap.assembly.health_service.control_plane_root",
            return_value=tmp_path,
        ),
        patch(
            "bioetl.composition.bootstrap.assembly.health_service.SystemClock",
            return_value=FixedClock(now),
        ),
    ):
        factory.record_health_result(
            HealthResult(
                provider="chembl", status=status, checked_at=now, endpoint="/status"
            )
        )
    record = FileProviderHealthEvidenceStore(tmp_path).load("chembl")
    assert record.status == value
    assert record.observed_at == now.isoformat()
    assert metrics.counter_names() == []
    assert any(
        call.name == "bioetl_provider_health_status" and call.value == value
        for call in metrics.calls
    )
