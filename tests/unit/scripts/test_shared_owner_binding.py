"""Synthetic metadata and socket fixtures for registered owner attachment."""

from __future__ import annotations

import hashlib
import json
import ctypes
import socket
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from scripts.ops.runtime.mcp import shared_owner_binding as binding
from scripts.ops.runtime.mcp import shared_owner_tcp as tcp

pytestmark = pytest.mark.unit

_HOST = "127.0.0.1"
_PORT = 41000
_CLIENT_PORT = 51000
_PROFILE = "a" * 64
_GENERATION = "b" * 32
_TOKEN = "synthetic-owner-transport-bearer-value"
_STATUS = {
    "generation": _GENERATION,
    "owner_pid": 11,
    "owner_birth": 1100,
    "gateway_pid": 12,
    "gateway_birth": 1200,
    "backend_pid": 13,
    "backend_birth": 1300,
}
_SUPERVISOR = f"""
def process_birth(pid):
    return pid * 100

def dpapi(value, protect):
    assert value == b'synthetic-opaque-value' and protect is False
    return {_TOKEN.encode()!r}
"""


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


@dataclass
class SyntheticHost:
    route: str
    workspace: Path
    source: Path
    state: Path
    health: dict[str, Any]
    response_status: int = 200
    listener_pid: int = 12
    accepted_pid: int = 12
    sockets: list[FakeConnection] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    def sockets_snapshot(self, port: int) -> list[tcp.TcpOwnerRow]:
        assert port == _PORT
        local = (_HOST, _PORT)
        return [
            tcp.TcpOwnerRow(local, ("0.0.0.0", 0), tcp.LISTEN, self.listener_pid),
            tcp.TcpOwnerRow(
                local, (_HOST, _CLIENT_PORT), tcp.ESTABLISHED, self.accepted_pid
            ),
        ]

    def connection(self, host: str, port: int, *, timeout: float) -> FakeConnection:
        assert (host, port, timeout) == (_HOST, _PORT, 2.0)
        client = FakeConnection(self)
        self.sockets.append(client)
        return client

    def attach(self) -> Any:
        return binding.attach_http_owner(
            route=self.route, profile_id=_PROFILE, workspace=self.workspace
        )


@dataclass
class FakeConnection:
    owner: SyntheticHost
    sock: FakeSocket | None = None
    auto_open: int = 1
    closed: bool = False

    def connect(self) -> None:
        self.sock = FakeSocket()

    def close(self) -> None:
        self.closed = True

    def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
        assert self.sock is not None and self.auto_open == 0
        assert (method, path) == ("GET", "/health")
        self.owner.requests.append(headers)

    def getresponse(self) -> FakeResponse:
        return FakeResponse(self.owner.response_status, self.owner.health)


@dataclass
class FakeSocket:
    timeout: float | None = None

    def getpeername(self) -> tuple[str, int]:
        return _HOST, _PORT

    def getsockname(self) -> tuple[str, int]:
        return _HOST, _CLIENT_PORT

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout


@dataclass
class FakeResponse:
    status: int
    payload: dict[str, Any]

    def read(self, size: int) -> bytes:
        assert size == 8193
        return json.dumps(self.payload).encode()[:size]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        pass


@pytest.fixture(params=["github", "adr-analysis", "code-analyzer"])
def host(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SyntheticHost:
    route = request.param
    family = "github-project" if route == "github" else "project-tools"
    workspace = tmp_path / "github" / "BioactivityDataAcquisition"
    (workspace / ".git").mkdir(parents=True)
    registry = tmp_path / "registry"
    state = registry / family / _PROFILE
    state.mkdir(parents=True)
    source = tmp_path / "source"
    source.mkdir()
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    binary = tmp_path / "owner.exe"
    binary.write_bytes(b"synthetic-binary")
    (sdk / "package.json").write_bytes(b"{}")

    catalogue = source / (
        "github-project-default-catalogue.json"
        if route == "github"
        else f"{route}-local-baseline.json"
    )
    entry = {"id": _PROFILE, "port": _PORT, "state": str(state)}
    profile = {
        **entry,
        "serviceId": f"{family}-{_PROFILE}",
        "catalogue": str(catalogue),
        "binary": str(binary),
    }
    files = {
        "supervisor.py": _SUPERVISOR,
        "http-service.mjs": "synthetic HTTP service",
        "github-grok-registry.py": "synthetic owner storage",
        "github-grok-broker.mjs": "synthetic owner broker",
        catalogue.name: '{"tools":[]}',
        **{
            f"{family}-{part}": "synthetic"
            for part in ("owner.py", "registry.py", "gateway.mjs", "broker.mjs")
        },
    }
    if route != "github":
        tools = ["fixture-read-only"]
        profile.update(kind=route, root=str(workspace), allowed_tools=tools)
        files["project-tools-manifest.json"] = json.dumps(
            {route: {"baseline": str(catalogue), "allowed_tools": tools}}
        )
        files["ast-workspace-profile.py"] = "def physical_root(value): return value\n"
    for name, contents in files.items():
        (source / name).write_text(contents, encoding="utf-8")
    profile_digest = hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    active = {
        "profile": {**profile, "profile_sha256": profile_digest},
        "hashes": {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (*source.iterdir(), sdk / "package.json", binary)
        },
    }
    _write(registry / family / "profiles.json", {_PROFILE: entry})
    _write(state / "active.json", active)
    _write(state / "status.json", _STATUS)
    (state / "auth.dpapi").write_bytes(b"synthetic-opaque-value")
    route_marker = tmp_path / "github-route-marker.json"
    if route == "github":
        route_path = source / "github-project-route.json"
        _write(route_marker, {"source": str(route_path)})
        _write(route_path, {"version": 1, "workspaces": [{"roots": [str(workspace)]}]})
        _write(
            source / "github-project-host-policy.json",
            {"git_common_dir": str(workspace / ".git")},
        )
        _write(
            state.parent / "workspace-bindings.json",
            {"version": 1, "workspaces": {str(workspace): _PROFILE}},
        )

    fact = SyntheticHost(
        route,
        workspace,
        source,
        state,
        {
            "service": profile["serviceId"],
            "generation": _GENERATION,
            "profile_sha256": profile_digest,
            "pid": _STATUS["gateway_pid"],
            "backend_pid": _STATUS["backend_pid"],
            "ready": True,
            "draining": False,
            "uncertain": False,
        },
    )
    for name, value in {
        "_WINDOWS": True,
        "_WORKSPACE_BASE": workspace.parent,
        "_REGISTRY": registry,
        "_SOURCE": source,
        "_MCP_SDK": sdk,
        "_NODE": binary,
        "_GITHUB_BINARY": binary,
        "_GITHUB_ROUTE_MARKER": route_marker,
        "_SUPERVISOR_SHA256": hashlib.sha256(
            (source / "supervisor.py").read_bytes()
        ).hexdigest(),
        "_SOCKET_IDENTITY_TIMEOUT": 0,
        "HTTPConnection": fact.connection,
    }.items():
        monkeypatch.setattr(binding, name, value)
    monkeypatch.setattr(binding, "tcp_owner_rows", fact.sockets_snapshot)
    return fact


def test_qualified_owner_supplies_a_fresh_connected_socket(host: SyntheticHost) -> None:
    connector = host.attach()
    (initial,) = host.sockets
    assert initial.closed
    assert host.requests == [
        {"Authorization": f"Bearer {_TOKEN}", "Connection": "close"}
    ]
    connection, token = connector()
    assert token == _TOKEN
    assert connection is not initial and connection.sock.timeout == 130.0
    assert not connection.closed and connection.auto_open == 0
    assert not (host.source / "__pycache__").exists()
    connection.close()


@pytest.mark.parametrize("listener_pid, accepted_pid", [(999, 12), (12, 999)])
def test_rejects_foreign_socket_before_reading_credential(
    host: SyntheticHost, listener_pid: int, accepted_pid: int
) -> None:
    host.listener_pid, host.accepted_pid = listener_pid, accepted_pid
    (host.state / "auth.dpapi").unlink()
    with pytest.raises(binding.OwnerBindingError, match="listener|socket"):
        host.attach()
    assert host.requests == []
    assert host.sockets[0].closed


@pytest.mark.parametrize("duplicate_index", [0, 1])
def test_rejects_ambiguous_loopback_rows(
    host: SyntheticHost, monkeypatch: pytest.MonkeyPatch, duplicate_index: int
) -> None:
    def ambiguous(port: int) -> list[tcp.TcpOwnerRow]:
        rows = host.sockets_snapshot(port)
        return [*rows, rows[duplicate_index]]

    monkeypatch.setattr(binding, "tcp_owner_rows", ambiguous)
    with pytest.raises(binding.OwnerBindingError, match="listener|socket"):
        host.attach()
    assert host.requests == []
    assert host.sockets[0].closed


def test_refuses_source_drift_before_connection(host: SyntheticHost) -> None:
    (host.source / "supervisor.py").write_text(
        "raise RuntimeError('executed')", encoding="utf-8"
    )
    with pytest.raises(binding.OwnerBindingError, match="source changed"):
        host.attach()
    assert host.sockets == []


@pytest.mark.parametrize("status", [302, 401])
def test_refuses_redirect_or_unauthorized_health(
    host: SyntheticHost, status: int
) -> None:
    host.response_status = status
    with pytest.raises(binding.OwnerBindingError, match="did not authorize health"):
        host.attach()
    assert len(host.requests) == 1 and host.sockets[0].closed


def test_rejects_mismatched_health_identity(host: SyntheticHost) -> None:
    host.health["backend_pid"] = 999
    with pytest.raises(binding.OwnerBindingError, match="pinned identity"):
        host.attach()
    assert host.sockets[0].closed


def test_later_request_cannot_switch_owner_generation(host: SyntheticHost) -> None:
    connector = host.attach()
    _write(host.state / "status.json", {**_STATUS, "generation": "c" * 32})
    with pytest.raises(binding.OwnerBindingError, match="generation"):
        connector()
    assert len(host.sockets) == 1


def test_owner_revocation_refuses_later_connections(host: SyntheticHost) -> None:
    connector = host.attach()
    if host.route == "github":
        (host.state.parent / "workspace-bindings.json").unlink()
    else:
        (host.state / "stop.request").touch()
    with pytest.raises(binding.OwnerBindingError, match="binding|stopped"):
        connector()
    assert len(host.sockets) == 1


def test_rejects_foreign_workspace(host: SyntheticHost) -> None:
    other = host.workspace.parent / "other-repository"
    other.mkdir()
    with pytest.raises(binding.OwnerBindingError, match="(?i)workspace"):
        binding.attach_http_owner(
            route=host.route, profile_id=_PROFILE, workspace=other
        )
    assert host.sockets == []


def test_windows_owner_tables_decode_both_families(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = socket.htons(_PORT)
    remote_port = socket.htons(_CLIENT_PORT)
    ipv4 = socket.inet_pton(socket.AF_INET, _HOST)
    ipv6 = socket.inet_pton(socket.AF_INET6, "::1")
    ipv6_any = bytes(16)
    tables = {
        2: struct.pack(
            "<II4sI4sII", 1, tcp.ESTABLISHED, ipv4, port, ipv4, remote_port, 12
        ),
        23: struct.pack(
            "<I16sII16sIIII", 1, ipv6, 0, port, ipv6_any, 0, 0, tcp.LISTEN, 13
        ),
    }
    calls = []

    def get_table(
        buffer: Any, size: Any, ordered: bool, family: int, kind: int, reserved: int
    ) -> int:
        assert not ordered and kind == 5 and reserved == 0
        calls.append(family)
        data = tables[family]
        size._obj.value = len(data)
        if buffer is None:
            return 122
        ctypes.memmove(buffer, data, len(data))
        return 0

    monkeypatch.setattr(tcp, "_WINDOWS", True)
    monkeypatch.setattr(tcp, "_tcp_api", lambda: get_table)
    assert tcp.tcp_owner_rows(_PORT) == [
        tcp.TcpOwnerRow((_HOST, _PORT), (_HOST, _CLIENT_PORT), tcp.ESTABLISHED, 12),
        tcp.TcpOwnerRow(("::1", _PORT), ("::", 0), tcp.LISTEN, 13),
    ]
    assert calls == [2, 2, 23, 23]
    assert tcp.tcp_owner_rows(_PORT + 1) == []


def test_refuses_unbounded_or_truncated_owner_table() -> None:
    def oversize(buffer: Any, size: Any, *args: object) -> int:
        assert buffer is None
        size._obj.value = 17 * 1024 * 1024
        return 122

    with pytest.raises(OSError, match="bounded"):
        tcp._read_table(oversize, 2)
    with pytest.raises(OSError, match="Truncated"):
        tcp._decode_rows(struct.pack("<I", 1), 23, _PORT)


def test_refuses_unsupported_tcp_owner_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tcp, "_WINDOWS", False)
    with pytest.raises(OSError, match="native Windows"):
        tcp.tcp_owner_rows(_PORT)
