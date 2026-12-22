"""Extracted quarantine and control-plane routing helpers for HealthServer."""

from __future__ import annotations

import asyncio
import time

from bioetl.domain.control_plane import RunManifest, WorkflowManifest
from bioetl.interfaces.http._forensic_request_budget import (
    ForensicEndpointUnavailable,
    forensic_unavailable_payload,
    run_bounded_forensic_operation,
)
from bioetl.interfaces.http._health_server_checkpoint_freshness import (
    handle_control_plane_checkpoint_freshness,
)
from bioetl.interfaces.http._health_server_control_plane_evidence_routing import (
    dispatch_control_plane_evidence_request,
)
from bioetl.interfaces.http._health_server_control_plane_scope import (
    read_selected_run_id,
    unavailable_selector_context,
)
from bioetl.interfaces.http._health_server_filter_options_payload import (
    FILTER_OPTIONS_ENDPOINT,
    add_run_id_items,
    send_filter_options_failure,
    unavailable_dashboard_snapshot,
    wants_dashboard_snapshot,
)
from bioetl.interfaces.http._health_server_filter_options_payload import (
    build_filter_options_payload as _build_filter_options_payload,
)
from bioetl.interfaces.http._health_server_identity_routing_support import (
    handle_control_plane_identity_evidence,
    handle_control_plane_identity_table,
)
from bioetl.interfaces.http._health_server_observability_protocols import (
    _HealthRoutingHost as _HealthRoutingHost,
)
from bioetl.interfaces.http._health_server_observability_routing import (
    dispatch_observability_request,
)
from bioetl.interfaces.http._health_server_quarantine_routing import (
    dispatch_quarantine_request,
)
from bioetl.interfaces.http._report_selector_options import (
    verified_report_identity_for_run,
)
from bioetl.interfaces.http._selected_run_a2_resolve import resolve_a2_latest_run_id
from bioetl.interfaces.http._selector_catalog import (
    SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
)
from bioetl.interfaces.http._selector_options_cache import RETRY_SECONDS
from bioetl.interfaces.http.control_plane_selector_context import (
    build_selector_context_payload,
    build_selector_filter_options_payload,
)

_NOT_FOUND_MESSAGE = "Not Found"
_FILTER_OPTIONS_TIMEOUT_SECONDS = 20.0
_CATALOG_STARTUP_TIMEOUT_SECONDS = 600.0
_SELECTOR_CONTEXT_ENDPOINT = "/ops/control-plane/selector-context"
_CONTROL_PLANE_CLIENT_ERRORS = (ValueError, RuntimeError, OSError, ConnectionError)


async def dispatch_control_plane_request(
    host: _HealthRoutingHost,
    *,
    writer: asyncio.StreamWriter,
    path: str,
    query: dict[str, str],
) -> None:
    """Route control-plane selector helper endpoints."""
    try:
        if await dispatch_control_plane_evidence_request(
            host,
            writer=writer,
            path=path,
            query=query,
        ):
            return
    except _CONTROL_PLANE_CLIENT_ERRORS as exc:
        await _send_control_plane_dispatch_error(host, writer, exc)
        return

    if host._run_manifest_port is None:
        if path == FILTER_OPTIONS_ENDPOINT and wants_dashboard_snapshot(query):
            await host._send_payload_response(
                writer,
                200,
                unavailable_dashboard_snapshot(
                    host, query, reason="manifest_port_unavailable", status_code=503
                ),
            )
            return
        if path == _SELECTOR_CONTEXT_ENDPOINT and _read_truthy_query_param(
            query, "dashboard_snapshot"
        ):
            await host._send_payload_response(
                writer,
                200,
                unavailable_selector_context(
                    host, query, reason="manifest_port_unavailable"
                ),
            )
            return
        await host._send_response(
            writer,
            503,
            "Control-plane selector catalog unavailable",
        )
        return

    try:
        if await _dispatch_ops_endpoints(host, writer, path, query):
            return
        await host._send_response(writer, 404, _NOT_FOUND_MESSAGE)
    except _CONTROL_PLANE_CLIENT_ERRORS as exc:
        await _send_control_plane_dispatch_error(host, writer, exc)


async def handle_control_plane_ready(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
) -> None:
    """Handle lightweight control-plane readiness probes without catalog scans."""
    payload: dict[str, object] = {
        "run_manifest_port": host._run_manifest_port is not None,
        "run_ledger_port": host._run_ledger_port is not None,
        "workflow_manifest_port": getattr(host, "_workflow_manifest_port", None)
        is not None,
        "checkpoint_port": host._checkpoint_port is not None,
        "validation_evidence_service": (
            host._control_plane_evidence_service is not None
        ),
        "data_root": getattr(host, "_data_root", None),
        "runtime_source_id": getattr(host, "_runtime_source_id", None),
        # Full-profile bootstrap checks the preparation gate separately from
        # this lightweight source-identity/port readiness contract.
        "catalog_prepared": host._selector_catalog.preparation_state == "ready",
        "catalog_preparation_state": host._selector_catalog.preparation_state,
        "catalog_preparation_seconds": host._selector_catalog.preparation_seconds,
    }
    status_code = 200 if payload["run_manifest_port"] else 503
    await host._send_payload_response(writer, status_code, payload)


async def handle_control_plane_filter_options(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
    query: dict[str, str],
) -> None:
    """Handle control-plane-backed selector options for Grafana variables."""
    dashboard_snapshot = wants_dashboard_snapshot(query)
    query = {key: value for key, value in query.items() if key != "dashboard_snapshot"}
    allow_stale = _read_truthy_query_param(query, "allow_stale")
    if _read_truthy_query_param(query, "status_only"):
        await host._send_payload_response(
            writer,
            200,
            {
                "catalog": host._selector_catalog.options.status(query),
            },
        )
        return
    deadline = time.monotonic() + _FILTER_OPTIONS_TIMEOUT_SECONDS
    try:
        if allow_stale:
            payload = await host._selector_catalog.options.read(
                query,
                lambda: _filter_options_payload(host, query, deadline=deadline),
                limiter=host._selector_endpoint_limiter,
                timeout_seconds=_FILTER_OPTIONS_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
            )
        else:
            payload = await run_bounded_forensic_operation(
                limiter=host._selector_endpoint_limiter,
                operation_factory=lambda: _filter_options_payload(
                    host, query, deadline=deadline
                ),
                timeout_seconds=_FILTER_OPTIONS_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
                endpoint=FILTER_OPTIONS_ENDPOINT,
            )
    except ForensicEndpointUnavailable as exc:
        await send_filter_options_failure(
            host, writer, query, exc, dashboard_snapshot=dashboard_snapshot
        )
        return
    await host._send_payload_response(writer, 200, payload)


async def prewarm_selector_options(host: _HealthRoutingHost) -> None:
    """Prepare the durable catalog before the optional full Grafana profile.

    Initial index construction has its own bounded startup budget. Once the
    source has been validated, the actual unscoped options refresh still has
    the unchanged request deadline. The HTTP listener remains independently
    available for health and other control-plane probes.
    """
    catalog = host._selector_catalog
    catalog.preparation_state = "preparing"
    started = time.monotonic()
    try:
        async with asyncio.timeout(_CATALOG_STARTUP_TIMEOUT_SECONDS):
            await _prepare_selector_catalog(host)
    except (TimeoutError, OSError, RuntimeError, TypeError, ValueError):
        catalog.preparation_state = "failed"
    else:
        catalog.preparation_state = "ready"
    finally:
        catalog.preparation_seconds = time.monotonic() - started


async def _prepare_selector_catalog(host: _HealthRoutingHost) -> None:
    """Build the index once, then retry bounded options refreshes on startup."""
    manifest_port = host._run_manifest_port
    assert manifest_port is not None
    catalog = host._selector_catalog
    query = {"dimension": "workflow", "response_shape": "options"}
    while True:
        await catalog.read(manifest_port, host._workflow_manifest_port)
        try:
            await catalog.options.read(
                query,
                lambda: _filter_options_payload(host, query),
                limiter=host._selector_endpoint_limiter,
                timeout_seconds=_FILTER_OPTIONS_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
            )
        except ForensicEndpointUnavailable:
            # Do not publish readiness after a timed-out or unavailable refresh.
            pass
        else:
            if catalog.options.status(query)["state"] == "fresh":
                return
        await asyncio.sleep(RETRY_SECONDS)


async def _filter_options_payload(
    host: _HealthRoutingHost,
    query: dict[str, str],
    *,
    deadline: float | None = None,
) -> dict[str, object]:
    """Build filter options using the injected selector-catalog builders."""
    if deadline is None:
        deadline = time.monotonic() + _FILTER_OPTIONS_TIMEOUT_SECONDS
    exact_run_only = _read_truthy_query_param(query, "exact_run_only")
    selected_run_id = read_selected_run_id(host, query)
    include_reports = not exact_run_only or selected_run_id is not None
    if include_reports:
        return await _build_filter_options_payload(
            host,
            query,
            options_builder=build_selector_filter_options_payload,
            add_run_id_items=add_run_id_items,
            include_reports=True,
            deadline=deadline,
        )
    return await _build_filter_options_payload(
        host,
        query,
        options_builder=build_selector_filter_options_payload,
        add_run_id_items=add_run_id_items,
        include_reports=False,
        deadline=deadline,
    )


def _read_truthy_query_param(query: dict[str, str], name: str) -> bool:
    value = query.get(name)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes"}


def _selector_context_payload_with_a2(
    host: _HealthRoutingHost,
    *,
    manifests: tuple[RunManifest, ...],
    workflow_manifests: tuple[WorkflowManifest, ...],
    query: dict[str, str],
) -> dict[str, object]:
    """Build selector-context, resolving unresolved run_id via shared A2 catalog.

    Report identity is loaded for both auto and explicit run_id so report-only
    UUIDs keep a concrete ``selected.run_id`` / ``selected.pipeline``. When A2
    returns ``None`` for a strict workflow scope, empty selected is preserved
    (no pipeline-alias re-pick).
    """
    selected_workflows = host._read_scope_csv_param(query, "workflow")
    selected_pipelines = host._read_scope_csv_param(query, "pipeline")
    selected_run_types = host._read_scope_csv_param(query, "run_type")
    selected_run_statuses = host._read_scope_csv_param(query, "run_status")
    explicit_run_id = read_selected_run_id(host, query)
    auto_selected_run_id: str | None = None
    report_selected: dict[str, object] | None = None
    report_store = getattr(host, "_run_report_store", None)
    report_scopes = {
        "workflow": selected_workflows,
        "pipeline": selected_pipelines,
        "run_type": selected_run_types,
        "run_status": selected_run_statuses,
        "run_id": (),
    }
    a2_consulted = explicit_run_id is None
    if a2_consulted:
        pipeline = (
            selected_pipelines[0]
            if len(selected_pipelines) == 1
            else (host._read_optional_param(query, "pipeline") or "All")
        )
        a2_query = {
            "workflow": query.get("workflow", ""),
            "pipeline": query.get("pipeline", ""),
            "run_type": query.get("run_type", ""),
            "run_status": query.get("run_status", ""),
        }
        auto_selected_run_id = resolve_a2_latest_run_id(
            manifests=manifests,
            ledger_port=host._run_ledger_port,
            workflow_manifests=workflow_manifests,
            pipeline=pipeline,
            query=a2_query,
            report_store=report_store,
        )
        if auto_selected_run_id is not None:
            report_selected = verified_report_identity_for_run(
                auto_selected_run_id,
                report_scopes,
                store=report_store,
            )
    elif explicit_run_id is not None:
        report_selected = verified_report_identity_for_run(
            explicit_run_id,
            report_scopes,
            store=report_store,
        )
    return build_selector_context_payload(
        manifests=manifests,
        ledger_port=host._run_ledger_port,
        workflow_manifests=workflow_manifests,
        selected_workflows=selected_workflows,
        selected_pipelines=selected_pipelines,
        selected_run_types=selected_run_types,
        selected_run_statuses=selected_run_statuses,
        selected_run_id=explicit_run_id,
        auto_selected_run_id=auto_selected_run_id,
        report_selected=report_selected,
        a2_consulted=a2_consulted,
    )


async def _selector_context_bounded_payload(
    host: _HealthRoutingHost,
    query: dict[str, str],
) -> dict[str, object]:
    """Resolve context using the shared manifest and workflow catalogs."""
    assert host._run_manifest_port is not None
    manifests, workflow_manifests = await host._selector_catalog.read(
        host._run_manifest_port,
        host._workflow_manifest_port,
    )
    return await asyncio.to_thread(
        _selector_context_payload_with_a2,
        host,
        manifests=manifests,
        workflow_manifests=workflow_manifests,
        query=query,
    )


async def handle_control_plane_selector_context(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
    query: dict[str, str],
) -> None:
    """Resolve a coherent selector tuple for dashboard selector shells.

    Unresolved ``run_id`` (``-`` / omitted) is resolved to the same A2 latest
    as selected-run-status, including saved report-only runs, so Grafana panels
    that read ``selected.run_id`` stay in sync with the status panel.
    """
    try:
        payload = await host._selector_catalog.read_context(
            query,
            lambda: run_bounded_forensic_operation(
                limiter=host._selector_endpoint_limiter,
                operation_factory=lambda: _selector_context_bounded_payload(
                    host, query
                ),
                timeout_seconds=_FILTER_OPTIONS_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
                endpoint=_SELECTOR_CONTEXT_ENDPOINT,
            ),
        )
    except ForensicEndpointUnavailable as exc:
        if not _read_truthy_query_param(query, "dashboard_snapshot"):
            await host._send_payload_response(
                writer,
                exc.status_code,
                forensic_unavailable_payload(
                    endpoint=_SELECTOR_CONTEXT_ENDPOINT,
                    reason=exc.reason,
                ),
            )
            return
        payload = unavailable_selector_context(host, query, reason=exc.reason)
    await host._send_payload_response(writer, 200, payload)


__all__ = [
    "dispatch_control_plane_request",
    "dispatch_observability_request",
    "dispatch_quarantine_request",
]


async def _send_control_plane_dispatch_error(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
    exc: BaseException,
) -> None:
    if isinstance(exc, ValueError):
        await host._send_response(writer, 400, str(exc))
        return
    await host._send_response(writer, 503, str(exc))


async def _dispatch_ops_endpoints(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
    path: str,
    query: dict[str, str],
) -> bool:
    if path == "/ops/control-plane/ready":
        await handle_control_plane_ready(host, writer)
        return True
    handlers = {
        FILTER_OPTIONS_ENDPOINT: handle_control_plane_filter_options,
        _SELECTOR_CONTEXT_ENDPOINT: handle_control_plane_selector_context,
        "/ops/control-plane/identity-table": handle_control_plane_identity_table,
        "/ops/control-plane/identity-evidence": handle_control_plane_identity_evidence,
        "/ops/control-plane/checkpoint-freshness": handle_control_plane_checkpoint_freshness,
    }
    handler = handlers.get(path)
    if handler is None:
        return False
    await handler(host, writer, query)
    return True
