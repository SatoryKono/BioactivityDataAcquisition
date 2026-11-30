"""Authenticated loopback ingress for an already verified MCP HTTP owner."""

from __future__ import annotations

import hmac
import json
import socket
from collections.abc import Callable
from contextlib import closing
from http.client import HTTPConnection, HTTPException, HTTPResponse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_HOST = "127.0.0.1"
_MAX_BODY_BYTES = 1024 * 1024
_MAX_HEALTH_BYTES = 8192
_STREAM_BLOCK_BYTES = 32768
_REQUEST_HEADERS = (
    "Accept",
    "Content-Type",
    "MCP-Protocol-Version",
    "Mcp-Session-Id",
    "Last-Event-ID",
)
_RESPONSE_HEADERS = ("Content-Type", "Mcp-Session-Id", "Retry-After")


class _IngressServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Drop the failed connection without logging exception details."""


def _token(value: str) -> bool:
    return bool(value and value.isascii() and value.isprintable() and " " not in value)


def _header_value(value: str) -> bool:
    return len(value) <= 4096 and all(
        char == "\t" or char.isprintable() for char in value
    )


def _health_ready(response: HTTPResponse) -> bool:
    if response.status == 503:
        return False
    if response.status != 200:
        raise ValueError("Unexpected owner health status")
    payload = response.read(_MAX_HEALTH_BYTES + 1)
    if len(payload) > _MAX_HEALTH_BYTES:
        raise ValueError("Owner health response exceeds the limit")
    health = json.loads(payload)
    if not isinstance(health, dict):
        raise ValueError("Unexpected owner health response")
    return (
        health.get("ready") is True
        and not health.get("draining")
        and not health.get("uncertain")
    )


def create_server(
    *,
    port: int,
    api_key: str,
    connect_owner: Callable[[], tuple[HTTPConnection, str]],
) -> ThreadingHTTPServer:
    """Bind loopback without starting it; never choose or launch an upstream.

    The connector must return a fresh HTTP connection whose accepted socket it
    has verified belongs to the expected owner. It supplies that owner's bearer
    for this connection and handles owner identity and upstream timeouts.
    """
    if not _token(api_key):
        raise ValueError("Ingress requires a nonempty ASCII API key")
    key_bytes = api_key.encode("ascii")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 15

        def log_message(self, format: str, *args: Any) -> None:
            """Suppress request-line, authorization, and payload logging."""

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            del message, explain  # Never echo input from a malformed request line.
            self._respond(code)

        def handle_expect_100(self) -> bool:
            self._respond(417)
            return False

        def do_GET(self) -> None:
            self._handle()

        do_POST = do_GET
        do_DELETE = do_GET

        def _respond(self, status: int, body: bytes = b"") -> None:
            self.close_connection = True
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            if body:
                self.send_header("Content-Type", "application/json")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _handle(self) -> None:
            self.close_connection = True
            if (
                self.headers.get_all("Host") != [f"{_HOST}:{self.server.server_port}"]
                or "Origin" in self.headers
            ):
                self._respond(403)
                return
            keys = self.headers.get_all("X-API-Key") or []
            if len(keys) != 1 or not hmac.compare_digest(
                keys[0].encode("latin-1"), key_bytes
            ):
                self._respond(401)
                return
            # BaseHTTPRequestHandler can normalize a leading double slash.
            target = self.requestline.split()[1]
            if target not in {"/ping", "/mcp"}:
                self._respond(404)
                return
            if target == "/ping" and self.command != "GET":
                self._respond(405)
                return
            try:
                body = self._request_body()
                headers = self._request_headers()
            except ValueError:
                self._respond(400)
                return
            except TimeoutError:
                self._respond(408)
                return
            self._relay(target, body, headers)

        def _request_body(self) -> bytes | None:
            lengths = self.headers.get_all("Content-Length") or []
            if "Transfer-Encoding" in self.headers or len(lengths) > 1:
                raise ValueError("Unsupported request framing")
            length = lengths[0] if lengths else "0"
            if len(length) > 7 or not length.isascii() or not length.isdecimal():
                raise ValueError("Invalid Content-Length")
            size = int(length)
            if self.command != "POST":
                if size:
                    raise ValueError("Unexpected request body")
                return None
            if not lengths or size > _MAX_BODY_BYTES:
                raise ValueError("Missing or excessive Content-Length")
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Incomplete request body")
            return body

        def _request_headers(self) -> dict[str, str]:
            headers = {}
            for name in _REQUEST_HEADERS:
                values = self.headers.get_all(name) or []
                if len(values) > 1 or (values and not _header_value(values[0])):
                    raise ValueError("Invalid MCP request header")
                if values:
                    headers[name] = values[0]
            return headers

        def _relay(
            self, target: str, body: bytes | None, headers: dict[str, str]
        ) -> None:
            headed = False
            try:
                upstream, bearer = connect_owner()
                with closing(upstream):
                    if upstream.sock is None or not _token(bearer):
                        raise ValueError("Missing verified owner connection")
                    host, remote_port = upstream.sock.getpeername()[:2]
                    if host != _HOST or remote_port == self.server.server_port:
                        raise ValueError("Unexpected owner endpoint")
                    # An implicit reconnect would bypass socket verification.
                    upstream.auto_open = 0
                    owner_headers = {
                        "Host": f"{_HOST}:{remote_port}",
                        "Authorization": f"Bearer {bearer}",
                    }
                    if target == "/ping":
                        upstream.request("GET", "/health", headers=owner_headers)
                        with upstream.getresponse() as response:
                            ready = _health_ready(response)
                        headed = True
                        if ready:
                            self._respond(200, b'{"ready":true}')
                        else:
                            self._respond(503)
                        return
                    upstream.request(
                        self.command, "/mcp", body, headers | owner_headers
                    )
                    with upstream.getresponse() as response:
                        response_headers = self._response_headers(response)
                        headed = True
                        self._stream(response, response_headers)
            except (OSError, RuntimeError, ValueError, HTTPException):
                if not headed:
                    self._respond(502)

        @staticmethod
        def _response_headers(response: HTTPResponse) -> dict[str, str]:
            if not (200 <= response.status < 300 or 400 <= response.status < 600):
                raise ValueError("Unexpected owner MCP status")
            headers = {}
            for name in _RESPONSE_HEADERS:
                values = response.headers.get_all(name) or []
                if len(values) > 1 or (values and not _header_value(values[0])):
                    raise ValueError("Invalid MCP response header")
                if values:
                    headers[name] = values[0]
            return headers

        def _stream(self, response: HTTPResponse, headers: dict[str, str]) -> None:
            self.send_response(response.status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            while block := response.read1(_STREAM_BLOCK_BYTES):
                self.wfile.write(block)

    return _IngressServer((_HOST, port), Handler)
