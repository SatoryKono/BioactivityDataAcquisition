"""Synthetic loopback coverage for the shared owner ingress."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from typing import Any

import pytest

from scripts.ops.runtime.mcp.shared_owner_http import create_server

pytestmark = pytest.mark.unit

_HOST = "127.0.0.1"
_CLIENT_KEY = "synthetic-client-key"
_OWNER_KEY = "synthetic-owner-key"


@dataclass
class Owner:
    server: ThreadingHTTPServer
    seen: list[tuple[str, str, dict[str, str], bytes]] = field(default_factory=list)
    health: dict[str, object] = field(default_factory=lambda: {"ready": True})
    finish_stream: Event = field(default_factory=Event)
    status: int = 200

    def connect(self) -> tuple[HTTPConnection, str]:
        client = HTTPConnection(_HOST, self.server.server_port, timeout=3)
        client.connect()
        return client, _OWNER_KEY


@contextmanager
def _serve(server: ThreadingHTTPServer) -> Iterator[ThreadingHTTPServer]:
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.fixture
def owner() -> Iterator[Owner]:
    class FakeOwnerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            """Keep the synthetic requests out of test logs."""

        def do_GET(self) -> None:
            bound.seen.append(
                (
                    self.command,
                    self.path,
                    dict(self.headers.items()),
                    self.rfile.read(int(self.headers.get("Content-Length", "0"))),
                )
            )
            if self.path == "/health":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(bound.health).encode())
            elif bound.status == 302:
                self.send_response(302)
                self.send_header("Location", "/redirected")
                self.end_headers()
            elif self.command == "GET":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: first\n\n")
                if bound.finish_stream.wait(timeout=3):
                    self.wfile.write(b"data: second\n\n")
            else:
                self.send_response(202)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "fake-session")
                self.send_header("X-Owner-Only", "do-not-forward")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        do_POST = do_GET
        do_DELETE = do_GET

    with _serve(ThreadingHTTPServer((_HOST, 0), FakeOwnerHandler)) as server:
        bound = Owner(server)
        yield bound


@pytest.fixture
def ingress(owner: Owner) -> Iterator[int]:
    with _serve(
        create_server(port=0, api_key=_CLIENT_KEY, connect_owner=owner.connect)
    ) as server:
        assert server.server_address == (_HOST, server.server_port)
        yield server.server_port


def _call(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers = {"X-API-Key": _CLIENT_KEY} if headers is None else headers
    with closing(HTTPConnection(_HOST, port, timeout=3)) as connection:
        connection.request(method, path, body, headers)
        with connection.getresponse() as response:
            return response.status, dict(response.getheaders()), response.read()


@pytest.mark.parametrize(
    ("path", "headers", "expected"),
    [
        ("/mcp", {}, 401),
        ("/ping", {"X-API-Key": "wrong"}, 401),
        ("/mcp", {"X-API-Key": _CLIENT_KEY, "Host": "foreign"}, 403),
        ("/mcp", {"X-API-Key": _CLIENT_KEY, "Origin": ""}, 403),
        ("/admin/drain", {"X-API-Key": _CLIENT_KEY}, 404),
        ("//mcp", {"X-API-Key": _CLIENT_KEY}, 404),
        ("/mcp?target=/admin/drain", {"X-API-Key": _CLIENT_KEY}, 404),
    ],
)
def test_rejects_before_owner(
    ingress: int, owner: Owner, path: str, headers: dict[str, str], expected: int
) -> None:
    assert _call(ingress, "GET", path, headers=headers)[0] == expected
    assert owner.seen == []


def test_ping_checks_auth_and_upstream_readiness(ingress: int, owner: Owner) -> None:
    status, _, body = _call(ingress, "GET", "/ping")
    assert (status, body) == (200, b'{"ready":true}')
    assert owner.seen[-1][1] == "/health"
    assert owner.seen[-1][2]["Authorization"] == f"Bearer {_OWNER_KEY}"
    owner.health = {"ready": 1}
    assert _call(ingress, "GET", "/ping")[0] == 503
    owner.health = {"ready": True, "draining": True}
    assert _call(ingress, "GET", "/ping")[0] == 503
    assert _call(ingress, "DELETE", "/ping")[0] == 405


def test_forward_preserves_mcp_headers_but_no_client_credentials(
    ingress: int, owner: Owner
) -> None:
    status, headers, response = _call(
        ingress,
        "POST",
        "/mcp",
        body=b'{"jsonrpc":"2.0"}',
        headers={
            "X-API-Key": _CLIENT_KEY,
            "Authorization": "Bearer client-not-owner",
            "Content-Type": "application/json",
            "Mcp-Session-Id": "prior-session",
            "MCP-Protocol-Version": "2025-06-18",
            "Last-Event-ID": "prior-event",
            "Proxy-Authorization": "not-for-the-owner",
        },
    )
    assert status == 202
    assert headers["Mcp-Session-Id"] == "fake-session"
    assert "X-Owner-Only" not in headers
    assert response == b'{"ok":true}'
    verb, path, forwarded, body = owner.seen[-1]
    assert (verb, path, body) == ("POST", "/mcp", b'{"jsonrpc":"2.0"}')
    assert forwarded["Host"] == f"{_HOST}:{owner.server.server_port}"
    assert forwarded["Authorization"] == f"Bearer {_OWNER_KEY}"
    assert forwarded["Mcp-Session-Id"] == "prior-session"
    assert forwarded["MCP-Protocol-Version"] == "2025-06-18"
    assert forwarded["Last-Event-ID"] == "prior-event"
    assert {"X-API-Key", "Proxy-Authorization"}.isdisjoint(forwarded)
    assert _call(ingress, "DELETE", "/mcp")[0] == 202
    assert owner.seen[-1][0] == "DELETE"


def test_streams_before_owner_finishes(ingress: int, owner: Owner) -> None:
    with closing(HTTPConnection(_HOST, ingress, timeout=1)) as connection:
        connection.request("GET", "/mcp", headers={"X-API-Key": _CLIENT_KEY})
        with connection.getresponse() as response:
            assert response.getheader("Content-Type") == "text/event-stream"
            assert response.readline() == b"data: first\n"
            assert not owner.finish_stream.is_set()
            owner.finish_stream.set()
            assert response.read() == b"\ndata: second\n\n"


def test_never_follows_or_exposes_redirect(ingress: int, owner: Owner) -> None:
    owner.status = 302
    status, headers, _ = _call(ingress, "GET", "/mcp")
    assert status == 502
    assert "Location" not in headers
    assert [request[1] for request in owner.seen] == ["/mcp"]


@pytest.mark.parametrize(
    "framing",
    [{"Content-Length": str(1024 * 1024 + 1)}, {"Transfer-Encoding": "chunked"}],
)
def test_rejects_large_or_ambiguous_upload(
    ingress: int, owner: Owner, framing: dict[str, str]
) -> None:
    headers = {"X-API-Key": _CLIENT_KEY, **framing}
    assert _call(ingress, "POST", "/mcp", headers=headers)[0] == 400
    assert owner.seen == []


def test_does_not_connect_an_unverified_socket(owner: Owner) -> None:
    def unconnected() -> tuple[HTTPConnection, str]:
        return HTTPConnection(_HOST, owner.server.server_port), _OWNER_KEY

    with _serve(
        create_server(port=0, api_key=_CLIENT_KEY, connect_owner=unconnected)
    ) as server:
        assert _call(server.server_port, "GET", "/mcp")[0] == 502
    assert owner.seen == []


def test_requires_key_and_exclusive_port(ingress: int, owner: Owner) -> None:
    with pytest.raises(ValueError, match="nonempty ASCII API key"):
        create_server(port=0, api_key="", connect_owner=owner.connect)
    with pytest.raises(OSError):
        create_server(port=ingress, api_key=_CLIENT_KEY, connect_owner=owner.connect)
