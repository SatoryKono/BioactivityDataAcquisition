"""Bind an ingress to one already-running, registered Windows MCP HTTP owner."""

from __future__ import annotations

import hashlib
import importlib.abc
import importlib.util
import json
import re
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from types import ModuleType
from typing import Any

from .shared_owner_tcp import ESTABLISHED, LISTEN, tcp_owner_rows

_HOST = "127.0.0.1"
_WINDOWS = sys.platform == "win32"
_WORKSPACE_BASE = Path("D:/github")
_PC_AGENT = Path("D:/pc-agent")
_SOURCE = _PC_AGENT / "tools/shared-mcp"
_MCP_SDK = _PC_AGENT / "tools/mcp/markdownify/node_modules/@modelcontextprotocol/sdk"
_PACKAGES = _PC_AGENT / "runtime/agent-mcp"
_REGISTRY = Path("C:/Users/Fedor/AppData/Local/pc-agent/mcp-shared")
_GITHUB_ROUTE_MARKER = Path("C:/Users/Fedor/.config/pc-agent/github-project-route.json")
_NODE = Path("C:/Program Files/nodejs/node.exe")
_GITHUB_BINARY = Path("C:/Users/Fedor/tools/bin/github-mcp-server.exe")
_SUPERVISOR_SHA256 = "8970d89791d38671eaf05b2a57412fc47fac6e2e09e06d29c0ea3dd8e90db672"
_SUPERVISOR_FILENAME = "supervisor.py"
_FAMILY = {
    "github": "github-project",
    "adr-analysis": "project-tools",
    "code-analyzer": "project-tools",
}
_ROLES = ("owner", "gateway", "backend")
_STATUS_KEYS = ("generation",) + tuple(
    f"{role}_{field}" for role in _ROLES for field in ("pid", "birth")
)
_METADATA_LIMIT = 512 * 1024
_HEALTH_LIMIT = 8192
_CONNECT_TIMEOUT = 2.0
_SOCKET_IDENTITY_TIMEOUT = 0.8
_MCP_TIMEOUT = 130.0


class OwnerBindingError(RuntimeError):
    """The selected owner is unavailable or has changed identity."""


def _require(fact: object, reason: str) -> None:
    if not fact:
        raise OwnerBindingError(reason)


def _physical(path: Path) -> Path:
    _require(
        path.is_absolute()
        and path.resolve(strict=True) == path
        and not any(
            part.is_symlink() or part.is_junction() for part in (path, *path.parents)
        ),
        "Owner binding requires physical local paths",
    )
    return path


def _regular_file(path: Path) -> Path:
    info = _physical(path).stat()
    _require(
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
        "Unsafe owner binding file",
    )
    return path


def _read_bytes(path: Path, limit: int = _METADATA_LIMIT) -> bytes:
    with _regular_file(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit, "Owner binding file exceeds its size limit")
    return raw


def _record(path: Path) -> dict[str, Any]:
    result = json.loads(_read_bytes(path))
    _require(isinstance(result, dict), "Invalid owner binding record")
    return result


def _sha256(path: Path) -> str:
    with _regular_file(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class _VerifiedLoader(importlib.abc.SourceLoader):
    """Execute the exact verified bytes and never consult or write bytecode."""

    def __init__(self, path: Path, source: bytes) -> None:
        self.filename = str(path)
        self.source = source

    def get_filename(self, fullname: str) -> str:
        del fullname
        return self.filename

    def get_data(self, path: str) -> bytes:
        if path != self.filename:
            raise OSError("Owner binding does not load bytecode")
        return self.source


def _load_verified_source(path: Path, digest: str) -> ModuleType:
    source = _read_bytes(path)
    _require(hashlib.sha256(source).hexdigest() == digest, "Owner source changed")
    loader = _VerifiedLoader(path, source)
    spec = importlib.util.spec_from_loader(f"_bioetl_owner_{path.stem}", loader)
    if spec is None:
        raise OwnerBindingError("Cannot load the verified owner source")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _require_github_binding(registry: Path, workspace: Path, profile_id: str) -> None:
    bindings_file = registry / "workspace-bindings.json"
    _require(bindings_file.is_file(), "GitHub owner workspace binding is absent")
    bindings = _record(bindings_file)
    _require(
        bindings["version"] == 1
        and [
            approved
            for root, approved in bindings["workspaces"].items()
            if Path(root) == workspace
        ]
        == [profile_id],
        "GitHub owner profile is not approved for this workspace",
    )


def _resolve_git_path(base: Path, text: str) -> Path:
    path = base / text
    _require(
        path.anchor.casefold() == _WORKSPACE_BASE.anchor.casefold(),
        "GitHub Git path is outside its local volume",
    )
    return path.resolve(strict=True)


def _require_github_workspace(workspace: Path) -> None:
    route_path = _SOURCE / "github-project-route.json"
    _require(
        Path(_record(_GITHUB_ROUTE_MARKER)["source"]) == route_path,
        "GitHub workspace route marker differs",
    )
    routes = _record(route_path)
    _require(
        routes["version"] == 1
        and any(
            Path(root) == workspace
            for entry in routes["workspaces"]
            for root in entry["roots"]
        ),
        "Workspace is absent from the native GitHub route",
    )
    policy = _record(_SOURCE / "github-project-host-policy.json")
    common = Path(policy["git_common_dir"])
    _require(
        common.is_relative_to(_WORKSPACE_BASE),
        "GitHub Git identity is outside the governed tree",
    )
    common = _physical(common)
    marker = _physical(workspace / ".git")
    if marker.is_dir():
        _require(marker == common, "GitHub workspace Git identity differs")
        return
    gitdir_text = _read_bytes(marker, 4096).decode("utf-8-sig").strip()
    _require(gitdir_text.startswith("gitdir: "), "Invalid linked Git workspace")
    gitdir = _resolve_git_path(workspace, gitdir_text[8:])
    _require(
        gitdir.is_relative_to(common / "worktrees"), "Foreign linked Git workspace"
    )
    linked_common = _read_bytes(gitdir / "commondir", 4096).decode("utf-8-sig").strip()
    backlink = _read_bytes(gitdir / "gitdir", 4096).decode("utf-8-sig").strip()
    _require(
        _resolve_git_path(gitdir, linked_common) == common
        and _resolve_git_path(gitdir, backlink) == marker,
        "GitHub workspace common directory or backlink differs",
    )


def _profile_scope(
    route: str, workspace: Path, profile: dict[str, Any]
) -> tuple[Path, Path]:
    _require(
        workspace.is_relative_to(_WORKSPACE_BASE) and _physical(workspace).is_dir(),
        "Owner workspace is outside the governed git tree",
    )
    if route == "github":
        _require_github_workspace(workspace)
        return _SOURCE / "github-project-default-catalogue.json", _GITHUB_BINARY
    _require(
        profile.get("kind") == route and Path(profile["root"]) == workspace,
        "Owner project tool workspace or route differs",
    )
    return _SOURCE / f"{route}-local-baseline.json", _NODE


def _check_sources(
    route: str, active: dict[str, Any], catalogue: Path, binary: Path
) -> dict[Path, str]:
    family = _FAMILY[route]
    sources = {Path(name): digest for name, digest in active["hashes"].items()}
    required = {
        _SOURCE / _SUPERVISOR_FILENAME,
        _SOURCE / "http-service.mjs",
        _SOURCE / "github-grok-registry.py",
        _SOURCE / "github-grok-broker.mjs",
        *(
            _SOURCE / f"{family}-{name}"
            for name in ("owner.py", "registry.py", "gateway.mjs", "broker.mjs")
        ),
        _MCP_SDK / "package.json",
        catalogue,
        binary,
    }
    if route != "github":
        required.update(
            {
                _SOURCE / "project-tools-manifest.json",
                _SOURCE / "ast-workspace-profile.py",
            }
        )
    _require(
        sources.keys() >= required
        and sources[_SOURCE / _SUPERVISOR_FILENAME] == _SUPERVISOR_SHA256,
        "The activated owner source set is incomplete or unapproved",
    )
    for path, digest in sources.items():
        _require(
            path == binary
            or path == _MCP_SDK / "package.json"
            or path.is_relative_to(_SOURCE)
            or (route != "github" and path.is_relative_to(_PACKAGES)),
            "Activated owner source is outside its approved area",
        )
        _require(_sha256(path) == digest, "Activated owner source changed")
    return sources


@dataclass(frozen=True)
class _Owner:
    state: Path
    registry: Path
    profile_id: str
    port: int
    active: dict[str, Any]
    status: dict[str, Any]
    process_birth: Callable[[int], int | None]
    workspace: Path

    def check_identity(self) -> None:
        if self.registry.name == "github-project":
            _require_github_binding(self.registry, self.workspace, self.profile_id)
        entry = _record(self.registry / "profiles.json")[self.profile_id]
        _require(
            entry
            == {"id": self.profile_id, "port": self.port, "state": str(self.state)}
            and _record(self.state / "active.json") == self.active
            and not any(
                (self.state / name).exists() or (self.state / name).is_symlink()
                for name in ("stop.request", "blocked.json", "exhausted.json")
            ),
            "Registered owner profile changed or stopped",
        )
        status = _record(self.state / "status.json")
        _require(
            all(status.get(name) == self.status[name] for name in _STATUS_KEYS)
            and all(
                self.process_birth(status[f"{role}_pid"]) == status[f"{role}_birth"]
                for role in _ROLES
            ),
            "Registered owner generation or process identity changed",
        )

    def _owns_socket(self, connection: HTTPConnection) -> bool:
        sock = connection.sock
        _require(sock is not None, "Owner connection did not open a socket")
        _require(sock.getpeername() == (_HOST, self.port), "Unexpected owner peer")
        rows = tcp_owner_rows(self.port)
        listeners = [
            row for row in rows if row.state == LISTEN and row.local[1] == self.port
        ]
        pid = self.status["gateway_pid"]
        _require(
            len(listeners) == 1
            and listeners[0].local == (_HOST, self.port)
            and listeners[0].pid == pid,
            "Loopback listener is not the recorded owner gateway",
        )
        local = sock.getsockname()
        accepted = [
            row
            for row in rows
            if row.state == ESTABLISHED
            and row.local == (_HOST, self.port)
            and row.remote == local
        ]
        if not accepted:
            return False
        _require(
            len(accepted) == 1 and accepted[0].pid == pid,
            "Accepted socket does not have a unique owner gateway",
        )
        return True

    def connect(self, timeout: float) -> HTTPConnection:
        self.check_identity()
        connection = HTTPConnection(_HOST, self.port, timeout=_CONNECT_TIMEOUT)
        try:
            connection.connect()
            deadline = time.monotonic() + _SOCKET_IDENTITY_TIMEOUT
            while not self._owns_socket(connection):
                _require(
                    time.monotonic() < deadline, "Accepted owner socket is unverified"
                )
                time.sleep(0.04)
            self.check_identity()
            connection.sock.settimeout(timeout)
            connection.auto_open = 0
            return connection
        except BaseException:
            connection.close()
            raise

    def check_health(self, connection: HTTPConnection, token: str) -> None:
        connection.request(
            "GET",
            "/health",
            headers={"Authorization": f"Bearer {token}", "Connection": "close"},
        )
        with connection.getresponse() as response:
            _require(
                response.status == 200, "Registered owner did not authorize health"
            )
            payload = response.read(_HEALTH_LIMIT + 1)
        _require(len(payload) <= _HEALTH_LIMIT, "Owner health response is too large")
        health = json.loads(payload)
        profile = self.active["profile"]
        _require(
            isinstance(health, dict)
            and health.get("ready") is True
            and health.get("draining") is False
            and health.get("uncertain") is False
            and health.get("service") == profile["serviceId"]
            and health.get("profile_sha256") == profile["profile_sha256"]
            and health.get("generation") == self.status["generation"]
            and health.get("pid") == self.status["gateway_pid"]
            and health.get("backend_pid") == self.status["backend_pid"],
            "Authorized owner health does not match the pinned identity",
        )
        self.check_identity()


def _read_status(state: Path) -> dict[str, Any]:
    status = _record(state / "status.json")
    _require(
        re.fullmatch(r"[a-f0-9]{32}", status["generation"]) is not None
        and all(
            type(status[key]) is int and status[key] > 0 for key in _STATUS_KEYS[1:]
        ),
        "Invalid activated owner process record",
    )
    return status


def _attach(route: str, profile_id: str, workspace: Path) -> tuple[_Owner, str]:
    family = _FAMILY[route]
    registry = _REGISTRY / family
    state = _physical(registry / profile_id)
    entry = _record(registry / "profiles.json")[profile_id]
    port = entry["port"]
    _require(
        type(port) is int
        and 1 <= port <= 65535
        and entry == {"id": profile_id, "port": port, "state": str(state)},
        "Invalid owner registry entry",
    )
    active = _record(state / "active.json")
    profile = active["profile"]
    catalogue, binary = _profile_scope(route, workspace, profile)
    if route == "github":
        _require_github_binding(registry, workspace, profile_id)
    fingerprint = profile["profile_sha256"]
    fields = {key: value for key, value in profile.items() if key != "profile_sha256"}
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    _require(
        all(profile.get(key) == value for key, value in entry.items())
        and profile["serviceId"] == f"{family}-{profile_id}"
        and Path(profile["catalogue"]) == catalogue
        and Path(profile["binary"]) == binary
        and hashlib.sha256(encoded).hexdigest() == fingerprint,
        "Activated owner profile or read-only catalogue differs",
    )
    sources = _check_sources(route, active, catalogue, binary)
    if route != "github":
        manifest = _record(_SOURCE / "project-tools-manifest.json")[route]
        _require(
            profile["allowed_tools"] == manifest["allowed_tools"]
            and Path(manifest["baseline"]) == catalogue,
            "Project tool allowlist differs from the approved manifest",
        )
        workspace_source = _SOURCE / "ast-workspace-profile.py"
        workspace_contract = _load_verified_source(
            workspace_source, sources[workspace_source]
        )
        _require(
            workspace_contract.physical_root(workspace) == workspace,
            "Unregistered workspace",
        )
    supervisor = _load_verified_source(
        _SOURCE / _SUPERVISOR_FILENAME, _SUPERVISOR_SHA256
    )
    owner = _Owner(
        state,
        registry,
        profile_id,
        port,
        active,
        _read_status(state),
        supervisor.process_birth,
        workspace,
    )
    connection = owner.connect(_CONNECT_TIMEOUT)
    try:
        token = supervisor.dpapi(
            _read_bytes(state / "auth.dpapi", 16384), False
        ).decode("ascii")
        _require(
            re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) is not None,
            "Invalid owner credential",
        )
        owner.check_health(connection, token)
    finally:
        connection.close()
    return owner, token


def attach_http_owner(
    *, route: str, profile_id: str, workspace: Path
) -> Callable[[], tuple[HTTPConnection, str]]:
    """Qualify a live owner and return freshly verified direct connections.

    The GitHub registry requires an owner-approved workspace-bindings.json
    with version 1 and a workspaces object mapping physical roots to profile IDs.
    """
    _require(_WINDOWS, "Registered HTTP owner bindings are Windows-only")
    _require(route in _FAMILY, "Unsupported registered HTTP owner route")
    _require(re.fullmatch(r"[a-f0-9]{64}", profile_id), "Invalid owner profile ID")
    try:
        owner, token = _attach(route, profile_id, workspace)
    except (
        OSError,
        TypeError,
        ValueError,
        KeyError,
        AttributeError,
        HTTPException,
    ):
        raise OwnerBindingError(
            "Cannot verify the selected registered HTTP owner"
        ) from None

    def connect_owner() -> tuple[HTTPConnection, str]:
        try:
            return owner.connect(_MCP_TIMEOUT), token
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
            HTTPException,
        ):
            raise OwnerBindingError(
                "Cannot verify the registered owner connection"
            ) from None

    return connect_owner
