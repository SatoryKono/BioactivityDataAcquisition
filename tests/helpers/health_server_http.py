"""HTTP helpers for in-process HealthServer tests."""

from __future__ import annotations

import asyncio
import json

from bioetl.interfaces.http.health_server import HealthServer


async def get_health_server_json(
    server: HealthServer,
    path: str,
) -> tuple[int, dict[str, object]]:
    """GET one JSON payload from a started HealthServer."""
    assert server._server is not None
    sockets = server._server.sockets
    assert sockets is not None
    port = int(sockets[0].getsockname()[1])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
        await writer.drain()
        response_line = (await reader.readline()).decode().strip()
        status_code = int(response_line.split(" ", 2)[1])
        headers: dict[str, str] = {}
        while True:
            line = await reader.readline()
            if line in {b"\r\n", b"\n", b""}:
                break
            key, value = line.decode().split(":", 1)
            headers[key.strip().lower()] = value.strip()
        body = await reader.read(int(headers.get("content-length", "0")))
        payload = json.loads(body)
        assert isinstance(payload, dict)
        return status_code, payload
    finally:
        writer.close()
        await writer.wait_closed()
