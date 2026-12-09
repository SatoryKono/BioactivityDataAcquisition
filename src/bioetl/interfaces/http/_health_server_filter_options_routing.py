"""Serve control-plane filter options and Grafana catalog availability."""

from __future__ import annotations

import asyncio
import time

from bioetl.interfaces.http._forensic_request_budget import (
    ForensicEndpointUnavailable,
    forensic_unavailable_payload,
    run_bounded_forensic_operation,
)
from bioetl.interfaces.http._health_server_control_plane_scope import (
    read_selected_run_id,
)
from bioetl.interfaces.http._health_server_filter_options_payload import (
    build_filter_options_payload as _build_filter_options_payload,
)
from bioetl.interfaces.http._health_server_observability_protocols import (
    _HealthRoutingHost,
)
from bioetl.interfaces.http._selector_catalog import (
    SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
)
from bioetl.interfaces.http.control_plane_selector_context import (
    RUN_ID_NO_SELECTION,
    build_selector_filter_options_payload,
)

SELECTOR_OPERATION_TIMEOUT_SECONDS = 20.0
FILTER_OPTIONS_ENDPOINT = "/ops/control-plane/filter-options"
_DASHBOARD_SELECTOR_DIMENSIONS = frozenset(
    {"workflow", "pipeline", "run_type", "run_id"}
)


def wants_dashboard_snapshot(query: dict[str, str]) -> bool:
    """Identify Grafana requests that can consume availability snapshots."""
    return (
        _read_truthy_query_param(query, "dashboard_snapshot")
        and _read_truthy_query_param(query, "allow_stale")
        and query.get("dimension") in _DASHBOARD_SELECTOR_DIMENSIONS
        and query.get("response_shape") == "options"
        and not _read_truthy_query_param(query, "status_only")
    )


def unavailable_dashboard_snapshot(
    host: _HealthRoutingHost,
    query: dict[str, str],
    *,
    reason: str,
    status_code: int,
) -> dict[str, object]:
    """Preserve the scoped catalog state and upstream failure details."""
    scope = {key: value for key, value in query.items() if key != "dashboard_snapshot"}
    return {
        **forensic_unavailable_payload(endpoint=FILTER_OPTIONS_ENDPOINT, reason=reason),
        "catalog": {
            **host._selector_catalog.options.status(scope),
            "state": "unavailable",
        },
        "source_http_status": status_code,
    }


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
    deadline = time.monotonic() + SELECTOR_OPERATION_TIMEOUT_SECONDS
    try:
        if allow_stale:
            payload = await host._selector_catalog.options.read(
                query,
                lambda: _filter_options_payload(host, query, deadline=deadline),
                limiter=host._selector_endpoint_limiter,
                timeout_seconds=SELECTOR_OPERATION_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
            )
        else:
            payload = await run_bounded_forensic_operation(
                limiter=host._selector_endpoint_limiter,
                operation_factory=lambda: _filter_options_payload(
                    host, query, deadline=deadline
                ),
                timeout_seconds=SELECTOR_OPERATION_TIMEOUT_SECONDS,
                queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
                endpoint=FILTER_OPTIONS_ENDPOINT,
            )
    except ForensicEndpointUnavailable as exc:
        await _send_filter_options_failure(
            host, writer, query, exc, dashboard_snapshot=dashboard_snapshot
        )
        return
    await host._send_payload_response(writer, 200, payload)


async def _send_filter_options_failure(
    host: _HealthRoutingHost,
    writer: asyncio.StreamWriter,
    query: dict[str, str],
    failure: ForensicEndpointUnavailable,
    *,
    dashboard_snapshot: bool,
) -> None:
    if dashboard_snapshot:
        # Infinity discards response data when the upstream HTTP status is an error.
        await host._send_payload_response(
            writer,
            200,
            unavailable_dashboard_snapshot(
                host, query, reason=failure.reason, status_code=failure.status_code
            ),
        )
        return
    await host._send_payload_response(
        writer,
        failure.status_code,
        forensic_unavailable_payload(
            endpoint=FILTER_OPTIONS_ENDPOINT, reason=failure.reason
        ),
    )


async def prewarm_selector_options(host: _HealthRoutingHost) -> None:
    """Warm the unscoped entry point through the same bounded refresh path."""
    query = {"dimension": "workflow", "response_shape": "options"}
    try:
        await host._selector_catalog.options.read(
            query,
            lambda: _filter_options_payload(host, query),
            limiter=host._selector_endpoint_limiter,
            timeout_seconds=SELECTOR_OPERATION_TIMEOUT_SECONDS,
            queue_timeout_seconds=SELECTOR_ENDPOINT_QUEUE_TIMEOUT_SECONDS,
        )
    except ForensicEndpointUnavailable:
        # Failure is retained in cache status; startup remains independent.
        return


async def _filter_options_payload(
    host: _HealthRoutingHost,
    query: dict[str, str],
    *,
    deadline: float | None = None,
) -> dict[str, object]:
    """Build filter options using the injected selector-catalog builders."""
    if deadline is None:
        deadline = time.monotonic() + SELECTOR_OPERATION_TIMEOUT_SECONDS
    exact_run_only = _read_truthy_query_param(query, "exact_run_only")
    selected_run_id = read_selected_run_id(host, query)
    include_reports = not exact_run_only or selected_run_id is not None
    if include_reports:
        return await _build_filter_options_payload(
            host,
            query,
            options_builder=build_selector_filter_options_payload,
            add_run_id_items=_add_run_id_items,
            include_reports=True,
            deadline=deadline,
        )
    return await _build_filter_options_payload(
        host,
        query,
        options_builder=build_selector_filter_options_payload,
        add_run_id_items=_add_run_id_items,
        include_reports=False,
        deadline=deadline,
    )


def _add_run_id_items(
    payload: dict[str, object], *, response_shape: str, dimension: str
) -> None:
    """Expose run IDs without the sentinel only in the object response shape."""
    if response_shape != "list" and dimension == "run_id":
        payload["run_ids"] = [
            value
            for value in _string_payload_items(payload.get("items"))
            if value != RUN_ID_NO_SELECTION
        ]


def _string_payload_items(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _read_truthy_query_param(query: dict[str, str], name: str) -> bool:
    value = query.get(name)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes"}
