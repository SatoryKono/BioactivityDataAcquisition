# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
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
# PD6 residual test mock/fixture surface — product NewTypes/Ports stay strict (#7048).
"""Pure unit coverage for HealthServer routing and HTTP mixin branches."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from threading import get_ident
from unittest.mock import Mock

import pytest

from bioetl.domain.control_plane import RunManifest
from bioetl.domain.types import HealthStatus
from bioetl.interfaces.http import (
    _health_server_checkpoint_freshness as checkpoint_freshness,
)
from bioetl.interfaces.http import (
    _health_server_observability_routing as observability_routing,
)
from bioetl.interfaces.http import (
    _health_server_quarantine_routing as quarantine_routing,
)
from bioetl.interfaces.http import (
    _health_server_records_table as records_table_routing,
)
from bioetl.interfaces.http import _health_server_routing_support as routing_support
from bioetl.interfaces.http import health_server_routing_mixin as routing_mixin_module
from bioetl.interfaces.http._forensic_request_budget import (
    ForensicEndpointUnavailable,
)
from bioetl.interfaces.http._health_server_control_plane_scope import _IdentityScope
from bioetl.interfaces.http._selector_catalog import SelectorCatalog
from bioetl.interfaces.http.health_server_http_mixin import HealthServerHTTPMixin
from bioetl.interfaces.http.health_server_routing_mixin import HealthServerRoutingMixin
from bioetl.interfaces.http.types import HealthResponse
from tests.conftest import _is_wsl

pytestmark = pytest.mark.unit


class _Clock:
    def now(self) -> datetime:
        return datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


class _Logger:
    def __init__(self) -> None:
        self.errors: list[dict[str, object]] = []
        self.debugs: list[dict[str, object]] = []

    def error(self, event: str, **context: object) -> None:
        self.errors.append({"event": event, **context})

    def debug(self, event: str, **context: object) -> None:
        self.debugs.append({"event": event, **context})


class _Writer:
    def __init__(self, *, close_error: BaseException | None = None) -> None:
        self.data = b""
        self.closed = False
        self.close_error = close_error

    def write(self, data: bytes) -> None:
        self.data += data

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        if self.close_error is not None:
            raise self.close_error


class _Reader:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines

    async def readline(self) -> bytes:
        await asyncio.sleep(0)
        if not self._lines:
            return b""
        return self._lines.pop(0)


class _ManifestPort:
    def __init__(self) -> None:
        self.list_all_calls = 0

    def list_all(self) -> tuple[object, ...]:
        self.list_all_calls += 1
        return ("manifest",)


class _StaticMetricsExposition:
    def build_exposition(self) -> str:
        return (
            "# HELP bioetl_health_server_scrape_up Health server /metrics scrape "
            "liveness (1=serving).\n"
            "# TYPE bioetl_health_server_scrape_up gauge\n"
            "bioetl_health_server_scrape_up 1\n"
        )


class _RoutingHost(HealthServerRoutingMixin):
    def __init__(self) -> None:
        self.sent: list[tuple[str, object, object | None]] = []
        self._health_monitor: object | None = None
        self._quarantine_service = object()
        self._checkpoint_port: object | None = object()
        self._run_manifest_port: object | None = _ManifestPort()
        self._run_ledger_port: object | None = object()
        self._workflow_manifest_port: object | None = object()
        self._metrics_exposition = _StaticMetricsExposition()
        self._run_report_store = Mock(iterdir=Mock(return_value=[]))
        self._clock: object | None = _Clock()
        self._prometheus_base_url = "http://prometheus.test"
        self._forensic_endpoint_limiter = asyncio.Semaphore(4)
        self._selector_endpoint_limiter = asyncio.Semaphore(4)
        self._selector_catalog = SelectorCatalog()
        self.provider_statuses: dict[str, dict[str, object]] = {}
        self.overall_status = HealthStatus.HEALTHY

    @property
    def uptime_seconds(self) -> float:
        return 12.345

    async def _send_json_response(
        self,
        writer: _Writer,
        response: HealthResponse,
    ) -> None:
        self.sent.append(("json", response, None))

    async def _send_response(
        self,
        writer: _Writer,
        status_code: int,
        message: str,
    ) -> None:
        self.sent.append(("text", status_code, message))

    async def _send_payload_response(
        self,
        writer: _Writer,
        status_code: int,
        payload: dict[str, object],
    ) -> None:
        self.sent.append(("payload", status_code, payload))

    async def _send_text_response(
        self,
        writer: _Writer,
        status_code: int,
        body: str,
        *,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        self.sent.append(("text_response", status_code, (body, content_type)))

    async def _handle_request_error(
        self,
        writer: _Writer,
        error: BaseException,
    ) -> None:
        self.sent.append(("error", type(error).__name__, str(error)))

    def _get_overall_status(self) -> HealthStatus:
        return self.overall_status

    def _get_provider_statuses(self) -> dict[str, dict[str, object]]:
        return self.provider_statuses


class _HTTPHost(HealthServerHTTPMixin):
    def __init__(self) -> None:
        self.sent: list[tuple[int, str] | tuple[str, str]] = []
        self.routes: list[str] = []
        self._logger: _Logger | None = _Logger()
        self._request_error_allowlist = (RuntimeError,)
        self._writer_close_allowlist = (OSError,)
        self._request_line_timeout_seconds = 0.1
        self._header_line_timeout_seconds = 0.1
        self._writer_close_timeout_seconds = 0.1
        self._max_header_lines = 3

    async def _route_request(
        self,
        writer: _Writer,
        path: str,
        *,
        method: str = "GET",
        body: bytes = b"",
    ) -> None:
        del method, body
        self.routes.append(path)

    async def _send_response(
        self,
        writer: _Writer,
        status_code: int,
        message: str,
    ) -> None:
        self.sent.append((status_code, message))


class _QuarantineService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.detail_payload: dict[str, object] | None = {"payload_hash": "hash-1"}

    async def list_filtered_records(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(("list", kwargs))
        return {"items": [], "kwargs": kwargs}

    async def get_filtered_stats(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(("stats", kwargs))
        return {"total": 0, "kwargs": kwargs}

    async def get_filtered_timeseries(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(("timeseries", kwargs))
        return {"rows": [], "kwargs": kwargs}

    async def get_filtered_filter_options(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(("options", kwargs))
        return {"pipelines": [], "kwargs": kwargs}

    async def get_filtered_record(self, **kwargs: object) -> dict[str, object] | None:
        self.calls.append(("detail", kwargs))
        return self.detail_payload


async def _inline_to_thread(
    function: object, /, *args: object, **kwargs: object
) -> object:
    assert callable(function)
    return function(*args, **kwargs)


@pytest.mark.asyncio
async def test_routing_mixin_parses_queries_and_routes_without_sockets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    routed: list[tuple[str, str, dict[str, str]]] = []

    async def fake_quarantine(
        server: object,
        *,
        writer: _Writer,
        path: str,
        query: dict[str, str],
    ) -> None:
        routed.append(("quarantine", path, query))

    async def fake_control(
        server: object,
        *,
        writer: _Writer,
        path: str,
        query: dict[str, str],
    ) -> None:
        routed.append(("control", path, query))

    async def fake_observability(
        server: object,
        *,
        writer: _Writer,
        path: str,
        query: dict[str, str],
    ) -> None:
        routed.append(("observability", path, query))

    monkeypatch.setattr(
        routing_mixin_module,
        "dispatch_quarantine_request",
        fake_quarantine,
    )
    monkeypatch.setattr(
        routing_mixin_module,
        "dispatch_control_plane_request",
        fake_control,
    )
    monkeypatch.setattr(
        routing_mixin_module,
        "dispatch_observability_request",
        fake_observability,
    )

    assert host._response_timestamp() == "2026-07-06T12:00:00+00:00"
    assert host._parse_query_params("a=1&a=2&empty=&b=x") == {"a": "2", "b": "x"}
    assert host._read_required_param({"pipeline": " chembl "}, "pipeline") == "chembl"
    with pytest.raises(ValueError, match="Missing required query parameter"):
        host._read_required_param({"pipeline": " "}, "pipeline")
    assert host._read_optional_param({"run_id": " "}, "run_id") is None
    assert host._read_optional_scope_param({"pipeline": "$__all"}, "pipeline") is None
    assert host._read_int_param({}, "limit", 50, minimum=1) == 50
    assert host._read_int_param({"limit": " 5 "}, "limit", 50, minimum=1) == 5
    with pytest.raises(ValueError, match="must be >= 1"):
        host._read_int_param({"limit": "0"}, "limit", 50, minimum=1)
    assert host._read_csv_param({"pipeline": "{a, b, a, }"}, "pipeline") == ("a", "b")
    assert host._read_scope_csv_param({"pipeline": "a,$__all"}, "pipeline") == ()

    await host._route_request(writer, "/health")
    await host._route_request(writer, "/ops/quarantine/list?pipeline=chembl")
    await host._route_request(writer, "/ops/control-plane/ready")
    await host._route_request(writer, "/ops/observability/metrics")
    await host._route_request(writer, "/metrics")
    await host._route_request(writer, "/missing")

    assert isinstance(host.sent[0][1], HealthResponse)
    metrics_payload = host.sent[-2]
    assert metrics_payload[0] == "text_response"
    assert metrics_payload[1] == 200
    body, content_type = metrics_payload[2]
    assert content_type == "text/plain; version=0.0.4; charset=utf-8"
    assert "bioetl_health_server_scrape_up 1" in body
    assert routed == [
        ("quarantine", "/ops/quarantine/list", {"pipeline": "chembl"}),
        ("control", "/ops/control-plane/ready", {}),
        ("observability", "/ops/observability/metrics", {}),
    ]
    assert host.sent[-1] == ("text", 404, "Not Found")


@pytest.mark.asyncio
async def test_metrics_collection_runs_outside_http_event_loop(monkeypatch) -> None:
    if _is_wsl():
        pytest.skip("WSL inline to_thread - skipping thread identity check")
    host = _RoutingHost()
    loop_thread = get_ident()
    worker_threads = []

    def collect():
        worker_threads.append(get_ident())
        return "metric 1\n"

    monkeypatch.setattr(host._metrics_exposition, "build_exposition", collect)
    await host._route_request(_Writer(), "/metrics")
    assert worker_threads and worker_threads[0] != loop_thread
    assert host.sent[-1][1] == 200


@pytest.mark.asyncio
async def test_routing_mixin_health_handlers_cover_monitor_states() -> None:
    host = _RoutingHost()

    health = await host._handle_health()
    assert health.status == "healthy"
    assert health.checks["server"]["uptime_seconds"] == 12.35

    ready_without_monitor = await host._handle_readiness()
    assert ready_without_monitor.status == "healthy"
    assert ready_without_monitor.checks["message"] == "No health monitor configured"
    assert "report_root" in ready_without_monitor.checks
    providers_without_monitor = await host._handle_providers()
    assert providers_without_monitor.checks == {
        "message": "No health monitor configured"
    }

    host._health_monitor = object()
    host.provider_statuses = {
        "chembl": {"status": "healthy"},
        "pubchem": {"status": "unhealthy"},
    }
    ready_unhealthy = await host._handle_readiness()
    assert ready_unhealthy.status == "unhealthy"
    assert "report_root" in ready_unhealthy.checks
    host.provider_statuses = {"chembl": {"status": "healthy"}}
    ready_healthy = await host._handle_readiness()
    assert ready_healthy.status == "healthy"
    host.overall_status = HealthStatus.DEGRADED
    providers = await host._handle_providers()
    assert providers.status == "degraded"
    health_with_monitor = await host._handle_health()
    assert "providers" in health_with_monitor.checks


@pytest.mark.asyncio
async def test_readiness_fails_closed_when_report_root_marker_enforced(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Docker fail-closed: missing bind marker makes /health/ready unhealthy."""
    from bioetl.interfaces.http.report_root_config import (
        ENFORCE_REPORT_ROOT_MARKER_ENV,
        REPORT_ROOT_ENV,
    )

    empty_root = tmp_path / "run-reports"
    empty_root.mkdir()
    monkeypatch.setenv(REPORT_ROOT_ENV, str(empty_root))
    monkeypatch.setenv(ENFORCE_REPORT_ROOT_MARKER_ENV, "1")
    host = _RoutingHost()
    ready = await host._handle_readiness()
    assert ready.status == "unhealthy"
    assert ready.checks["report_root"]["marker"] == "missing"


@pytest.mark.asyncio
async def test_readiness_fails_closed_for_valid_layout_from_foreign_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A valid generic layout marker cannot hide a foreign report source."""
    from bioetl.application.services.run_reports.paths import (
        REPORT_ROOT_MARKER_NAME,
        REPORT_ROOT_MARKER_VALUE,
        write_report_root_source_identity,
    )
    from bioetl.composition.observability_runtime import create_run_report_store
    from bioetl.interfaces.http.report_root_config import (
        ENFORCE_REPORT_ROOT_MARKER_ENV,
        REPORT_ROOT_ENV,
        RUNTIME_SOURCE_ID_ENV,
    )

    report_root = tmp_path / "run-reports"
    report_root.mkdir()
    (tmp_path / REPORT_ROOT_MARKER_NAME).write_text(
        REPORT_ROOT_MARKER_VALUE + "\n",
        encoding="utf-8",
    )
    write_report_root_source_identity(
        report_root=report_root,
        source_id="a" * 64,
        store=create_run_report_store(),
    )
    monkeypatch.setenv(REPORT_ROOT_ENV, str(report_root))
    monkeypatch.setenv(ENFORCE_REPORT_ROOT_MARKER_ENV, "1")
    monkeypatch.setenv(RUNTIME_SOURCE_ID_ENV, "b" * 64)

    ready = await _RoutingHost()._handle_readiness()

    assert ready.status == "unhealthy"
    assert ready.checks["report_root"]["layout_status"] == "healthy"
    assert ready.checks["report_root"]["source_identity"] == "mismatch"


@pytest.mark.asyncio
async def test_routing_support_dispatches_control_plane_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()

    host._run_manifest_port = None
    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/ready",
        query={},
    )
    assert host.sent[-1] == (
        "text",
        503,
        "Control-plane selector catalog unavailable",
    )

    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/filter-options",
        query={
            "dimension": "pipeline",
            "response_shape": "options",
            "allow_stale": "1",
            "dashboard_snapshot": "1",
        },
    )
    dispatch_kind, status, snapshot = host.sent[-1]
    assert (dispatch_kind, status) == ("payload", 200)
    assert snapshot["catalog"]["state"] == "unavailable"
    assert snapshot["source_http_status"] == 503
    assert snapshot["reason"] == "manifest_port_unavailable"

    host._run_manifest_port = _ManifestPort()
    host._data_root = "/audit-root"
    host._runtime_source_id = "a" * 64
    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/ready",
        query={},
    )
    assert host.sent[-1] == (
        "payload",
        200,
        {
            "run_manifest_port": True,
            "run_ledger_port": True,
            "workflow_manifest_port": True,
            "checkpoint_port": True,
            "validation_evidence_service": False,
            "data_root": "/audit-root",
            "runtime_source_id": "a" * 64,
            "catalog_prepared": False,
            "catalog_preparation_state": "pending",
            "catalog_preparation_seconds": None,
        },
    )

    async def fake_identity_table(*_args: object, **_kwargs: object) -> None:
        host.sent.append(("identity_table", None, None))

    async def fake_identity_evidence(*_args: object, **_kwargs: object) -> None:
        host.sent.append(("identity_evidence", None, None))

    monkeypatch.setattr(
        routing_support,
        "handle_control_plane_identity_table",
        fake_identity_table,
    )
    monkeypatch.setattr(
        routing_support,
        "handle_control_plane_identity_evidence",
        fake_identity_evidence,
    )

    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/identity-table",
        query={},
    )
    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/identity-evidence",
        query={},
    )
    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/missing",
        query={},
    )
    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/filter-options",
        query={},
    )

    assert ("identity_table", None, None) in host.sent
    assert ("identity_evidence", None, None) in host.sent
    assert host.sent[-2] == ("text", 404, "Not Found")
    assert host.sent[-1] == (
        "text",
        400,
        "Missing required query parameter: pipeline",
    )


@pytest.mark.asyncio
async def test_missing_evidence_service_keeps_unknown_table_contract() -> None:
    host = _RoutingHost()
    writer = _Writer()

    await routing_support.dispatch_control_plane_request(
        host,
        writer=writer,
        path="/ops/control-plane/manifest-validation",
        query={"pipeline": "chembl_activity"},
    )

    response_type, status_code, payload = host.sent[-1]
    assert response_type == "payload"
    assert status_code == 503
    assert payload["contract"] == "control_plane_validation_evidence_v1"
    assert payload["status"] == "UNKNOWN"
    assert payload["rows"][0]["reason"] == (
        "control_plane_evidence_service_unavailable"
    )


@pytest.mark.asyncio
async def test_filter_options_deadline_does_not_send_late_success(monkeypatch) -> None:
    """Return a timeout instead of publishing a response after its deadline."""
    from functools import partial

    host = _RoutingHost()
    release = asyncio.Event()
    completed = asyncio.Event()

    async def slow_options(_host, _query, **_kwargs):
        """Delay the filter payload beyond the patched response deadline."""
        await release.wait()
        completed.set()
        return {"items": []}

    monkeypatch.setattr(routing_support, "_filter_options_payload", slow_options)
    monkeypatch.setattr(routing_support, "_FILTER_OPTIONS_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(
        routing_support,
        "run_bounded_forensic_operation",
        partial(routing_support.run_bounded_forensic_operation, timeout_seconds=0.01),
    )
    await routing_support.handle_control_plane_filter_options(host, _Writer(), {})
    assert host.sent[-1][1] == 504
    assert host.sent[-1][2]["reason"] == "deadline_exceeded"
    count = len(host.sent)
    release.set()
    await completed.wait()
    await asyncio.sleep(0)
    assert len(host.sent) == count


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "source_http_status"),
    [("capacity_exhausted", 503), ("deadline_exceeded", 504)],
)
@pytest.mark.parametrize("dimension", ["workflow", "pipeline", "run_type", "run_id"])
async def test_dashboard_catalog_returns_explicit_unavailable_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
    source_http_status: int,
    dimension: str,
) -> None:
    host = _RoutingHost()
    received = []
    freshness_deadlines = []

    async def unavailable(_cache, query, *_args, **kwargs):
        received.append(query)
        freshness_deadlines.append(kwargs["freshness_deadline"])
        raise ForensicEndpointUnavailable(reason=reason, status_code=source_http_status)

    monkeypatch.setattr(type(host._selector_catalog.options), "read", unavailable)
    scope = {
        "allow_stale": "1",
        "dimension": dimension,
        "response_shape": "options",
        "workflow": "example-workflow",
        "pipeline": "chembl_activity",
        "run_type": "incremental",
        "timezone": "UTC",
    }
    await routing_support.handle_control_plane_filter_options(host, _Writer(), scope)
    assert host.sent[-1][1] == source_http_status
    strict_payload = host.sent[-1][2]
    assert strict_payload["status"] == "unavailable"
    assert strict_payload["reason"] == reason

    dashboard_started = routing_support.time.monotonic()
    await routing_support.handle_control_plane_filter_options(
        host, _Writer(), {**scope, "dashboard_snapshot": "1"}
    )
    assert host.sent[-1][1] == 200
    assert host.sent[-1][2] == {
        **strict_payload,
        "catalog": host._selector_catalog.options.status(scope),
        "source_http_status": source_http_status,
    }

    unsupported = {**scope, "dimension": "run_status"}
    await routing_support.handle_control_plane_filter_options(
        host, _Writer(), {**unsupported, "dashboard_snapshot": "1"}
    )
    assert host.sent[-1][1] == source_http_status
    assert host.sent[-1][2] == strict_payload
    assert received == [scope, scope, unsupported]
    assert freshness_deadlines[0] is None and freshness_deadlines[2] is None
    assert (
        dashboard_started
        <= freshness_deadlines[1] - 20.0
        <= routing_support.time.monotonic()
    )


@pytest.mark.asyncio
async def test_selector_context_deadline_returns_typed_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Selector-context shares the filter-options forensic unavailable path."""
    host = _RoutingHost()
    writer = _Writer()

    async def deadline(**_kwargs: object) -> object:
        raise ForensicEndpointUnavailable(
            reason="capacity_exhausted",
            status_code=503,
        )

    monkeypatch.setattr(
        routing_support,
        "run_bounded_forensic_operation",
        deadline,
    )
    await routing_support.handle_control_plane_selector_context(
        host,
        writer,
        {"pipeline": "chembl_activity", "run_id": "-"},
    )
    assert host.sent[-1] == (
        "payload",
        503,
        {
            "contract": "forensic_endpoint_error_v1",
            "status": "unavailable",
            "endpoint": "/ops/control-plane/selector-context",
            "reason": "capacity_exhausted",
            "retryable": True,
        },
    )


@pytest.mark.asyncio
async def test_routing_support_filter_options_and_selector_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    host._workflow_manifest_port = None
    monkeypatch.setattr(routing_support.asyncio, "to_thread", _inline_to_thread)

    def fake_filter_payload(**kwargs: object) -> dict[str, object]:
        return {"items": ["-", "run-2"], "kwargs": kwargs}

    def fake_context_payload(**kwargs: object) -> dict[str, object]:
        return {"context_kwargs": kwargs}

    monkeypatch.setattr(
        routing_support,
        "build_selector_filter_options_payload",
        fake_filter_payload,
    )
    monkeypatch.setattr(
        routing_support,
        "build_selector_context_payload",
        fake_context_payload,
    )
    monkeypatch.setattr(
        routing_support,
        "resolve_a2_latest_run_id",
        lambda **_kwargs: None,
    )

    await routing_support.handle_control_plane_filter_options(
        host,
        writer,
        {
            "pipeline": "chembl_activity",
            "workflow": "wf-a",
            "run_type": "incremental",
            "run_status": "success",
            "exact_run_only": "yes",
            "fallback_value": "run-fallback",
        },
    )
    payload = host.sent[-1][2]
    assert isinstance(payload, dict)
    assert payload["run_ids"] == ["run-2"]
    assert payload["kwargs"]["requested_pipeline"] == "chembl_activity"
    assert payload["kwargs"]["run_id_policy"].exact_run_only is True
    assert payload["kwargs"]["run_id_policy"].fallback_value == "run-fallback"
    assert routing_support._read_truthy_query_param({}, "exact_run_only") is False
    assert (
        routing_support._read_truthy_query_param(
            {"exact_run_only": " false "},
            "exact_run_only",
        )
        is False
    )

    await routing_support.handle_control_plane_filter_options(
        host,
        writer,
        {
            "dimension": "pipeline",
            "pipeline": "$__all",
            "response_shape": "list",
        },
    )
    list_payload = host.sent[-1][2]
    assert isinstance(list_payload, dict)
    assert "run_ids" not in list_payload
    assert list_payload["kwargs"]["requested_pipeline"] == "$__all"

    await routing_support.handle_control_plane_selector_context(
        host,
        writer,
        {"pipeline": "chembl_activity", "run_id": "-"},
    )
    context_payload = host.sent[-1][2]
    assert isinstance(context_payload, dict)
    assert context_payload["context_kwargs"]["selected_run_id"] is None


@pytest.mark.asyncio
async def test_routing_support_checkpoint_freshness_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    monkeypatch.setattr(checkpoint_freshness.asyncio, "to_thread", _inline_to_thread)
    host._checkpoint_port = None

    await checkpoint_freshness.handle_control_plane_checkpoint_freshness(
        host,
        writer,
        {"pipeline": "chembl_activity"},
    )
    assert host.sent[-1][1] == 200
    assert host.sent[-1][2]["evidence_source"] == "checkpoint_port_missing"

    host._checkpoint_port = object()
    scope = _IdentityScope(
        requested_pipeline="chembl_activity",
        selected_pipelines=("chembl_activity",),
        selected_run_types=(),
        selected_run_id=None,
        resolved_manifest=None,
        resolved_via="selected_run_id",
    )
    monkeypatch.setattr(
        checkpoint_freshness,
        "resolve_control_plane_identity_scope",
        lambda *_args, **_kwargs: scope,
    )

    for evidence, expected_source in (
        ((None, "scope", None, True), "aggregate_scope_requires_exact_pipeline"),
        ((None, "missing", "manifest-1", False), "missing"),
        (
            (("run-1", {"manifest_id": "manifest-2"}), "metadata", None, False),
            "metadata",
        ),
        (
            (
                ("run-1", {"checkpoint_saved_at_epoch_seconds": 1_786_000_000}),
                "checkpoint",
                "manifest-3",
                False,
            ),
            "checkpoint",
        ),
    ):

        async def fake_load_checkpoint_freshness_evidence(
            *_args: object,
            _evidence: object = evidence,
            **_kwargs: object,
        ) -> object:
            return _evidence

        monkeypatch.setattr(
            checkpoint_freshness,
            "load_checkpoint_freshness_evidence",
            fake_load_checkpoint_freshness_evidence,
        )
        await checkpoint_freshness.handle_control_plane_checkpoint_freshness(
            host,
            writer,
            {"pipeline": "chembl_activity"},
        )
        assert host.sent[-1][1] == 200
        assert host.sent[-1][2]["evidence_source"] == expected_source

    resolved_scope = _IdentityScope(
        requested_pipeline="ignored",
        selected_pipelines=("ignored",),
        selected_run_types=(),
        selected_run_id=None,
        resolved_manifest=RunManifest(pipeline_name="pubchem_compound"),
        resolved_via="latest_manifest",
    )
    assert checkpoint_freshness._resolved_scope_pipeline(scope) == "chembl_activity"
    assert (
        checkpoint_freshness._resolved_scope_pipeline(resolved_scope)
        == "pubchem_compound"
    )


@pytest.mark.asyncio
async def test_checkpoint_freshness_timeouts_fail_closed_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    host._checkpoint_port = object()

    async def timeout_wait_for(_awaitable: object, timeout: float) -> object:
        del timeout
        if asyncio.iscoroutine(_awaitable):
            _awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(checkpoint_freshness.asyncio, "wait_for", timeout_wait_for)
    await checkpoint_freshness.handle_control_plane_checkpoint_freshness(
        host,
        writer,
        {"pipeline": "chembl_activity"},
    )
    assert host.sent[-1][1] == 200
    assert host.sent[-1][2]["evidence_source"] == "scope_resolve_timeout"
    assert host.sent[-1][2]["status"] == "UNKNOWN"

    call_count = {"n": 0}

    async def timeout_after_resolve(awaitable: object, timeout: float) -> object:
        del timeout
        call_count["n"] += 1
        if call_count["n"] == 1:
            return await awaitable  # type: ignore[misc]
        if asyncio.iscoroutine(awaitable):
            awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(
        checkpoint_freshness,
        "resolve_control_plane_identity_scope",
        lambda *_args, **_kwargs: _IdentityScope(
            requested_pipeline="chembl_activity",
            selected_pipelines=("chembl_activity",),
            selected_run_types=(),
            selected_run_id=None,
            resolved_manifest=None,
            resolved_via="selected_run_id",
        ),
    )
    monkeypatch.setattr(checkpoint_freshness.asyncio, "to_thread", _inline_to_thread)
    monkeypatch.setattr(checkpoint_freshness.asyncio, "wait_for", timeout_after_resolve)
    await checkpoint_freshness.handle_control_plane_checkpoint_freshness(
        host,
        writer,
        {"pipeline": "chembl_activity"},
    )
    assert host.sent[-1][2]["evidence_source"] == "scope_resolve_timeout"
    assert host.sent[-1][2]["pipeline"] == "chembl_activity"


@pytest.mark.asyncio
async def test_quarantine_routing_dispatches_filtered_explorer_branches() -> None:
    host = _RoutingHost()
    writer = _Writer()

    host._quarantine_service = None
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-records",
        query={"pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == (
        "payload",
        503,
        {
            "contract": "forensic_endpoint_error_v1",
            "status": "unavailable",
            "endpoint": "filtered-records",
            "reason": "backend_unavailable",
            "retryable": True,
        },
    )

    service = _QuarantineService()
    host._quarantine_service = service
    common_query = {
        "pipeline": "chembl_activity",
        "run_type": "incremental",
        "reason_code": "missing",
        "field": "canonical_smiles",
        "run_id": "run-1",
        "payload_hash": "hash-1",
        "from": "2026-07-06T00:00:00Z",
        "to": "2026-07-06T01:00:00Z",
    }
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-records",
        query={**common_query, "limit": "5", "offset": "2", "sort": "ingestion_ts_asc"},
    )
    assert service.calls[-1] == (
        "list",
        {
            "pipeline": "chembl_activity",
            "run_type": "incremental",
            "reason_code": "missing",
            "field": "canonical_smiles",
            "run_id": "run-1",
            "payload_hash": "hash-1",
            "from_ts": "2026-07-06T00:00:00Z",
            "to_ts": "2026-07-06T01:00:00Z",
            "limit": 5,
            "offset": 2,
            "sort": "ingestion_ts_asc",
        },
    )

    for path, expected_call in (
        ("/ops/quarantine/filtered-stats", "stats"),
        ("/ops/quarantine/filtered-timeseries", "timeseries"),
        ("/ops/quarantine/filter-options", "options"),
    ):
        await quarantine_routing.dispatch_quarantine_request(
            host,
            writer=writer,
            path=path,
            query=common_query,
        )
        assert service.calls[-1][0] == expected_call
        assert host.sent[-1][0] == "payload"
        assert host.sent[-1][1] == 200

    assert service.calls[-2][1]["bucket"] == "1h"
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-timeseries",
        query={**common_query, "bucket": "1d"},
    )
    assert service.calls[-1][1]["bucket"] == "1d"

    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-record/hash%201",
        query={"pipeline": "chembl_activity"},
    )
    assert service.calls[-1] == (
        "detail",
        {"payload_hash": "hash 1", "pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == ("payload", 200, {"payload_hash": "hash-1"})

    service.detail_payload = None
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-record/hash-2",
        query={"pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == ("text", 404, "Not Found")

    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-record/",
        query={"pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == ("text", 400, "Missing payload_hash in path")
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/missing",
        query={"pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == ("text", 404, "Not Found")
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-stats",
        query={},
    )
    assert host.sent[-1] == (
        "text",
        400,
        "Missing required query parameter: pipeline",
    )


@pytest.mark.asyncio
async def test_quarantine_dispatch_maps_backend_errors_to_503() -> None:
    host = _RoutingHost()
    writer = _Writer()

    class _FailingService:
        async def list_filtered_records(self, **_kwargs: object) -> dict[str, object]:
            raise ConnectionError("quarantine store offline")

    host._quarantine_service = _FailingService()
    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-records",
        query={"pipeline": "chembl_activity"},
    )
    assert host.sent[-1] == (
        "payload",
        503,
        {
            "contract": "forensic_endpoint_error_v1",
            "status": "unavailable",
            "endpoint": "filtered-records",
            "reason": "backend_unavailable",
            "retryable": True,
        },
    )


@pytest.mark.asyncio
async def test_filtered_stats_deadline_returns_typed_504(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    host._quarantine_service = _QuarantineService()
    writer = _Writer()

    async def deadline(**_kwargs: object) -> object:
        raise ForensicEndpointUnavailable(
            reason="deadline_exceeded",
            status_code=504,
        )

    monkeypatch.setattr(
        quarantine_routing,
        "run_bounded_forensic_operation",
        deadline,
    )

    await quarantine_routing.dispatch_quarantine_request(
        host,
        writer=writer,
        path="/ops/quarantine/filtered-stats",
        query={"pipeline": "chembl_activity"},
    )

    assert host.sent[-1] == (
        "payload",
        504,
        {
            "contract": "forensic_endpoint_error_v1",
            "status": "unavailable",
            "endpoint": "filtered-stats",
            "reason": "deadline_exceeded",
            "retryable": True,
        },
    )


@pytest.mark.asyncio
async def test_processed_records_requires_run_id_before_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    host._run_ledger_port = None
    writer = _Writer()
    backend_calls: list[dict[str, object]] = []

    def unexpected_backend(**kwargs: object) -> dict[str, object]:
        backend_calls.append(kwargs)
        return {"contract": "processed_records_table_v1", "rows": [1]}

    monkeypatch.setattr(
        records_table_routing,
        "build_processed_records_table_payload_from_prometheus",
        unexpected_backend,
    )

    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/processed-records",
        query={"pipeline": "chembl_activity", "run_type": "backfill"},
    )

    assert backend_calls == []
    assert host.sent[-1] == (
        "payload",
        200,
        {
            "contract": "processed_records_table_v1",
            "pipeline": "chembl_activity",
            "run_type": ["backfill"],
            "selection": "required",
            "rows": [],
        },
    )


@pytest.mark.asyncio
async def test_processed_records_distinguishes_empty_and_backend_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    # Force the Prometheus-backed branch: no ledger port and an explicit run_id
    # selector (absent run_id yields the selection-required contract instead).
    host._run_ledger_port = None
    writer = _Writer()
    query = {
        "pipeline": "chembl_activity",
        "run_id": "00000000-0000-0000-0000-000000000001",
    }
    empty_payload = {"contract": "processed_records_table_v1", "rows": []}
    backend_calls: list[str] = []

    def empty(**_kwargs: object) -> dict[str, object]:
        backend_calls.append("empty")
        return empty_payload

    monkeypatch.setattr(
        records_table_routing,
        "build_processed_records_table_payload_from_prometheus",
        empty,
    )

    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/processed-records",
        query=query,
    )
    assert host.sent[-1] == ("payload", 200, empty_payload)
    assert backend_calls == ["empty"]

    def unavailable(**_kwargs: object) -> dict[str, object]:
        backend_calls.append("unavailable")
        raise RuntimeError("Prometheus unavailable")

    monkeypatch.setattr(
        records_table_routing,
        "build_processed_records_table_payload_from_prometheus",
        unavailable,
    )
    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/processed-records",
        query=query,
    )
    assert host.sent[-1] == (
        "payload",
        503,
        {
            "contract": "forensic_endpoint_error_v1",
            "status": "unavailable",
            "endpoint": "processed-records",
            "reason": "backend_unavailable",
            "retryable": True,
        },
    )
    assert backend_calls == ["empty", "unavailable"]


@pytest.mark.asyncio
async def test_pipeline_run_report_route_returns_versioned_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    payload = {"schema_version": "pipeline_run_report_v1", "identity": {}}
    monkeypatch.setattr(
        observability_routing,
        "load_pipeline_run_report_payload",
        lambda **_kwargs: payload,
    )

    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/pipeline-run-report",
        query={"pipeline": "chembl_activity", "run_id": "run-1"},
    )

    assert host.sent[-1] == (
        "payload",
        200,
        {
            "schema_version": "pipeline_run_report_v1",
            "identity": {},
            "layers": [],
            "failure": [],
            "stage_timings": [],
            "identity_rows": [],
            "funnel": [],
            "funnel_display": [{"stage_id": "VALID EMPTY"}],
            "reasons_top_n_display": [{"reason_code": "VALID EMPTY"}],
            "artifacts_display": [{"state": "VALID EMPTY"}],
            "rejection_details_display": [],
            "timings_and_failure": [],
        },
    )


@pytest.mark.asyncio
async def test_pipeline_run_report_route_summary_view_projects_compact_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _RoutingHost()
    writer = _Writer()
    payload = {
        "schema_version": "pipeline_run_report_v1",
        "identity": {
            "run_id": "run-1",
            "status": "success",
            "started_at": "2026-07-24T00:00:00+00:00",
            "completed_at": "2026-07-24T00:01:00+00:00",
        },
        "funnel": [
            {
                "stage_id": "gold",
                "records_out": 12,
                "removals": [{"outcome": "excluded_by_contract", "count": 3}],
            }
        ],
    }
    monkeypatch.setattr(
        observability_routing,
        "load_pipeline_run_report_payload",
        lambda **_kwargs: payload,
    )

    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/pipeline-run-report",
        query={
            "pipeline": "chembl_activity",
            "run_id": "run-1",
            "view": "summary",
            "from": "1784851200000",
            "to": "1784851260000",
        },
    )

    status_code = host.sent[-1][1]
    body = host.sent[-1][2]
    assert status_code == 200
    assert body["view"] == "summary"
    assert body["summary"][0]["gold_records_out"] == "12"
    assert body["summary"][0]["excluded_by_contract"] == "3"
    assert body["summary"][0]["covers_selected_run"] == "yes"


@pytest.mark.asyncio
async def test_pipeline_run_report_route_requires_pipeline_selector() -> None:
    host = _RoutingHost()
    writer = _Writer()

    await observability_routing.dispatch_observability_request(
        host,
        writer=writer,
        path="/ops/observability/pipeline-run-report",
        query={"run_id": "run-1"},
    )

    assert host.sent[-1] == (
        "text",
        400,
        "Missing required query parameter: pipeline",
    )


@pytest.mark.asyncio
async def test_http_mixin_processes_requests_responses_and_close_errors() -> None:
    host = _HTTPHost()
    writer = _Writer()

    assert host._parse_request_line(b"GET /health HTTP/1.1\r\n") == ("GET", "/health")
    assert host._parse_request_line(b"GET\r\n") == (None, None)

    await host._process_request(_Reader([]), writer)
    await host._process_request(_Reader([b"BAD\r\n"]), writer)
    await host._process_request(
        _Reader([b"POST /health HTTP/1.1\r\n", b"\r\n"]), writer
    )
    await host._process_request(_Reader([b"GET /health HTTP/1.1\r\n", b"\r\n"]), writer)
    assert host.sent == [(400, "Bad Request"), (405, "Method Not Allowed")]
    assert host.routes == ["/health"]

    with pytest.raises(ValueError, match="Too many request headers"):
        await host._consume_headers(
            _Reader(
                [
                    b"Header-1: value\r\n",
                    b"Header-2: value\r\n",
                    b"Header-3: value\r\n",
                ]
            )
        )

    await host._handle_request_error(writer, RuntimeError("boom"))
    assert host.sent[-1] == (500, "Internal Server Error")
    assert host._logger is not None
    assert host._logger.errors[-1]["reason_code"] == "HEALTH_REQUEST_PROCESSING_FAILED"

    timeout_writer = _Writer(close_error=TimeoutError("slow close"))
    await host._close_writer(timeout_writer)
    assert host._logger.debugs[-1]["reason_code"] == "HEALTH_WRITER_CLOSE_TIMEOUT"
    os_error_writer = _Writer(close_error=OSError("closed"))
    await host._close_writer(os_error_writer)
    assert host._logger.debugs[-1]["reason_code"] == "HEALTH_WRITER_CLOSE_FAILED"


@pytest.mark.asyncio
async def test_http_mixin_serializes_payload_responses() -> None:
    host = HealthServerHTTPMixin()
    writer = _Writer()

    await host._send_json_response(
        writer,
        HealthResponse(status="unhealthy", timestamp="2026-07-06T00:00:00Z"),
    )
    assert writer.data.startswith(b"HTTP/1.1 503 Service Unavailable")

    writer = _Writer()
    await host._send_payload_response(writer, 299, {"ok": True})
    assert writer.data.startswith(b"HTTP/1.1 299 OK")
    assert b'"ok": true' in writer.data

    writer = _Writer()
    await host._send_response(writer, 404, "Not Found")
    assert writer.data.startswith(b"HTTP/1.1 404 Not Found")
    assert b'"error": "Not Found"' in writer.data


@pytest.mark.asyncio
async def test_http_mixin_serializes_text_responses() -> None:
    host = HealthServerHTTPMixin()
    writer = _Writer()

    await host._send_text_response(
        writer,
        200,
        "# scrape endpoint\n",
        content_type="text/plain; version=0.0.4; charset=utf-8",
    )

    assert writer.data.startswith(b"HTTP/1.1 200 OK")
    assert b"Content-Type: text/plain; version=0.0.4; charset=utf-8" in writer.data
    assert writer.data.endswith(b"# scrape endpoint\n")
