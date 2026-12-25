"""HTTP tests for POST /ops/live-counters."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio

from bioetl.infrastructure.observability.health_metrics_exposition import (
    HealthMetricsExpositionAdapter,
)
from bioetl.infrastructure.observability.prometheus_metrics import PrometheusMetrics
from bioetl.interfaces.http.health_server import HealthServer

pytestmark = pytest.mark.unit


async def _request(
    port: int,
    method: str,
    path: str,
    body: bytes = b"",
) -> tuple[int, str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    headers = [
        f"{method} {path} HTTP/1.1",
        "Host: 127.0.0.1",
        "Connection: close",
    ]
    if body:
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(body)}")
    writer.write(("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + body)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    await writer.wait_closed()
    status_line = raw.split(b"\r\n", 1)[0].decode("ascii")
    parts = status_line.split(" ", 2)
    payload = raw.split(b"\r\n\r\n", 1)[-1].decode("utf-8")
    return int(parts[1]), payload


@pytest_asyncio.fixture
async def running_server() -> HealthServer:
    metrics = PrometheusMetrics()
    server = HealthServer(
        host="127.0.0.1",
        port=0,
        metrics=metrics,
        metrics_exposition=HealthMetricsExpositionAdapter(),
    )
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def _port(server: HealthServer) -> int:
    assert server._server is not None
    sockets = server._server.sockets
    assert sockets
    return int(sockets[0].getsockname()[1])


@pytest.mark.asyncio
async def test_post_bronze_creates_metrics_samples(
    running_server: HealthServer,
) -> None:
    port = _port(running_server)
    body = json.dumps(
        {
            "source_id": "cli-http",
            "metric": "bioetl_records_processed_total",
            "labels": {
                "pipeline": "http_ingest_bronze",
                "stage": "bronze",
                "run_type": "incremental",
            },
            "cumulative": 20,
        }
    ).encode("utf-8")
    status, _payload = await _request(port, "POST", "/ops/live-counters", body)
    assert status == 200
    status, metrics_body = await _request(port, "GET", "/metrics")
    assert status == 200
    assert "bioetl_records_processed_total{" in metrics_body
    assert 'stage="bronze"' in metrics_body
    assert "bioetl_errors_total{" in metrics_body
    assert 'error_code="none"' in metrics_body
    status, _payload = await _request(port, "POST", "/ops/live-counters", body)
    assert status == 200
    _status, metrics_body = await _request(port, "GET", "/metrics")
    assert 'bioetl_errors_total{error_code="none"' in metrics_body or (
        'error_code="none"' in metrics_body and " 0.0" in metrics_body
    )


@pytest.mark.asyncio
async def test_post_health_remains_405(running_server: HealthServer) -> None:
    status, _payload = await _request(_port(running_server), "POST", "/health")
    assert status == 405


@pytest.mark.asyncio
async def test_post_live_counters_without_length_is_400(
    running_server: HealthServer,
) -> None:
    status, _payload = await _request(
        _port(running_server), "POST", "/ops/live-counters"
    )
    assert status == 400


@pytest.mark.asyncio
async def test_post_live_counters_without_metrics_is_503() -> None:
    server = HealthServer(
        host="127.0.0.1",
        port=0,
        metrics_exposition=HealthMetricsExpositionAdapter(),
    )
    await server.start()
    try:
        status, _payload = await _request(
            _port(server),
            "POST",
            "/ops/live-counters",
            b'{"source_id":"x","metric":"bioetl_errors_total","labels":{"pipeline":"p","stage":"other","error_code":"none"},"cumulative":0}',
        )
        assert status == 503
    finally:
        await server.stop()
