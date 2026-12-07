"""Attach to an existing Deja owner without starting or supervising it."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import runpy
import secrets
import socket
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from scripts.ai.codex.local_mcp_routes import apply_local_routes
from scripts.ops.runtime.mcp import shared_deja_v2

DEJA_READ_TOOLS = frozenset({"recall", "recall_context", "blame", "fix", "how"})
_OWNER_SOURCE_NAMES = frozenset(
    {
        "deja-owner.py",
        "fetch-owner.py",
        "filesystem-owner.py",
        "filesystem-provider.py",
        "filesystem-win32.py",
        "supervisor.py",
    }
)
_MAX_REQUEST_BYTES = 64 * 1024
_MAX_RESPONSE_BYTES = 1024 * 1024
_ROUTE_MANIFEST = Path(".config/pc-agent/codex-routes.json")
_TOOLS_LIST = "tools/list"
_OWNER_STATE_FILE = "state.json"
_V2_ROOT = Path("C:/ProgramData/pc-agent/bioetl-deja-v2-py3137-r1")
_V2_SELECTOR = re.compile(r"bioetl-v2-[a-z0-9][a-z0-9-]{0,37}")
_validate_v2_acl = shared_deja_v2.validate_acl


class DejaOwnerUnavailable(RuntimeError):
    """The approved Deja owner could not be authenticated or reached."""


class DejaOwnerRequestRejected(ValueError):
    """The request is outside the read-only Deja tool catalogue."""


def _physical(path: Path) -> Path:
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or any(
            item.is_symlink() or item.is_junction() for item in (path, *path.parents)
        )
    ):
        raise ValueError("Deja path must be physical")
    return path


def _read_profile_bytes(path: Path) -> bytes:
    with _physical(path).open("rb") as stream:
        raw = stream.read(_MAX_REQUEST_BYTES + 1)
    if len(raw) > _MAX_REQUEST_BYTES:
        raise ValueError("Deja registration exceeds its size limit")
    return raw


def _read_record(path: Path) -> dict[str, Any]:
    value = json.loads(_read_profile_bytes(path))
    if not isinstance(value, dict):
        raise ValueError("Invalid Deja registration record")
    return value


def _digest_matches(value: object, expected: object) -> bool:
    return (
        isinstance(value, str)
        and isinstance(expected, str)
        and re.fullmatch(r"[a-f0-9]{64}", expected) is not None
        and hmac.compare_digest(value, expected)
    )


def _check_owner_sources(owner: Path, sources: object) -> None:
    if not isinstance(sources, dict) or set(sources) != _OWNER_SOURCE_NAMES:
        raise ValueError("Unexpected Deja owner sources")
    for name, digest in sources.items():
        source = _physical(owner.parent / name)
        with source.open("rb") as stream:
            sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        if not _digest_matches(sha256, digest):
            raise ValueError("Deja owner source changed")


@dataclass(frozen=True)
class _OwnerIdentity:
    pid: int
    birth: int
    port: int
    generation: str
    container: str
    catalogue_sha256: str
    stamp: str

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> _OwnerIdentity:
        pid, birth, port = record["pid"], record["birth"], record["port"]
        generation, container = record["generation"], record["container"]
        catalogue_sha256, stamp = record["catalogue_sha256"], record["stamp"]
        if (
            type(pid) is not int
            or pid <= 0
            or type(birth) is not int
            or birth <= 0
            or type(port) is not int
            or not 1 <= port <= 65535
            or not isinstance(generation, str)
            or re.fullmatch(r"[a-f0-9]{32}", generation) is None
            or any(
                not isinstance(value, str)
                or re.fullmatch(r"[a-f0-9]{64}", value) is None
                for value in (container, catalogue_sha256, stamp)
            )
        ):
            raise ValueError("Invalid Deja owner identity")
        return cls(pid, birth, port, generation, container, catalogue_sha256, stamp)


@dataclass(frozen=True)
class DejaOwnerAttachment:
    """One immutable owner generation with an authenticated read-only route."""

    _state: Path
    _identity: _OwnerIdentity
    _key: bytes = field(repr=False)
    _wire: Mapping[str, Callable[..., Any]] = field(repr=False)
    _process_birth: Callable[[int], int | None] = field(repr=False)

    def _exchange(
        self, method: str, params: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        message: dict[str, Any] = {"method": method}
        if params is not None:
            message["params"] = dict(params)
        try:
            request = self._wire["encode"](message)
        except (RecursionError, TypeError, ValueError) as error:
            raise DejaOwnerRequestRejected("Invalid Deja request payload") from error
        if len(request) > _MAX_REQUEST_BYTES:
            raise DejaOwnerRequestRejected("Deja request exceeds its size limit")
        identity = self._identity
        try:
            current = _OwnerIdentity.from_record(
                _read_record(self._state / _OWNER_STATE_FILE)
            )
            if (
                current != identity
                or self._process_birth(identity.pid) != identity.birth
            ):
                raise ValueError("Deja owner identity changed")
            with socket.create_connection(
                ("127.0.0.1", identity.port), timeout=3
            ) as peer:
                nonce = secrets.token_bytes(32)
                self._wire["send"](peer, nonce)
                proof = self._wire["receive"](peer, 64)
                context = bytes.fromhex(identity.generation) + nonce + proof[:32]
                if len(proof) != 64 or not hmac.compare_digest(
                    proof[32:], self._wire["mac"](self._key, b"hello", context)
                ):
                    raise ValueError("Deja peer authentication failed")
                packet = self._wire["packet"](request, self._key, b"request", context)
                self._wire["send"](peer, packet)
                frame = self._wire["receive"](
                    peer, _MAX_RESPONSE_BYTES + 32, timeout=26
                )
                reply = self._wire["verified"](frame, self._key, b"response", context)
            if not isinstance(reply, dict):
                raise ValueError("Invalid Deja response")
        except (
            EOFError,
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            raise DejaOwnerUnavailable(
                "The attached Deja owner is unavailable"
            ) from error
        return reply

    def check_ready(self) -> None:
        """Require authenticated readiness for the same registered owner."""
        reply = self._exchange("health")
        identity = self._identity
        if (
            reply.get("ready") is not True
            or reply.get("pid") != identity.pid
            or reply.get("generation") != identity.generation
            or reply.get("container") != identity.container
        ):
            raise DejaOwnerUnavailable("Deja owner is not ready for this attachment")

    def call(
        self, method: str, params: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Forward only tool discovery and the five registered read tools."""
        if method == _TOOLS_LIST:
            if params is not None and (not isinstance(params, Mapping) or params):
                raise DejaOwnerRequestRejected("Deja tool listing takes no parameters")
            reply = self._exchange(method)
            tools = reply.get("tools")
            if (
                not isinstance(tools, list)
                or len(tools) != len(DEJA_READ_TOOLS)
                or any(
                    not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
                    for tool in tools
                )
                or {tool["name"] for tool in tools} != DEJA_READ_TOOLS
                or hashlib.sha256(self._wire["encode"](tools)).hexdigest()
                != self._identity.catalogue_sha256
            ):
                raise DejaOwnerUnavailable("Registered Deja tool catalogue changed")
            return reply
        if (
            method != "tools/call"
            or not isinstance(params, Mapping)
            or not isinstance(params.get("name"), str)
            or params["name"] not in DEJA_READ_TOOLS
        ):
            raise DejaOwnerRequestRejected(
                "Deja request is outside the read-only profile"
            )
        return self._exchange(method, params)


def _registered_route(workspace: Path) -> tuple[Path, Path, str]:
    manifest = Path.home() / _ROUTE_MANIFEST
    route = apply_local_routes(
        {"deja": {}},
        workspace,
        manifest=manifest,
        snapshot=_read_profile_bytes(manifest),
    )["deja"]
    python, owner, selector = validate_deja_owner_route(route)
    python, owner = _physical(python), _physical(owner)
    if not python.is_file():
        raise ValueError("Invalid registered Deja interpreter")
    return python, owner, selector


def _is_local_absolute_path(path: Path) -> bool:
    return (
        path.is_absolute()
        and len(path.parts) > 2
        and (not path.drive or re.fullmatch(r"[A-Za-z]:", path.drive) is not None)
        and ".." not in path.parts
    )


def validate_deja_owner_route(route: Mapping[str, Any]) -> tuple[Path, Path, str]:
    """Check the registered paths and selector without touching the owner."""
    args = route["args"]
    if len(args) != 6 or args[:3] != ["-I", "-S", "-B"] or args[4] != "client":
        raise ValueError("Deja is not bound to its registered native owner")
    python, owner, selector = Path(route["command"]), Path(args[3]), args[5]
    if (
        not _is_local_absolute_path(python)
        or not _is_local_absolute_path(owner)
        or python.name.casefold() != "python.exe"
        or owner.name != "deja-owner.py"
        or re.fullmatch(r"[a-z][a-z0-9-]{1,47}", selector) is None
    ):
        raise ValueError("Invalid registered Deja owner route")
    if _uses_v2(owner, selector):
        shared_deja_v2.check_interpreter_path(python)
    return python, owner, selector


def _uses_v2(owner: Path, selector: str) -> bool:
    reserved = selector.startswith("bioetl-v2-") or selector == "bioetl-v2"
    if not reserved and not owner.is_relative_to(_V2_ROOT):
        return False
    if (
        not _V2_SELECTOR.fullmatch(selector)
        or owner != _V2_ROOT / "owner/deja-owner.py"
    ):
        raise ValueError("Deja v2 selector and registered owner disagree")
    return True


def _registered_state(owner: Path, selector: str) -> Path:
    if not _uses_v2(owner, selector):
        registry = _physical(Path.home() / "AppData/Local/pc-agent/mcp-shared/deja-v1")
        return _physical(registry / selector)
    state = _V2_ROOT / "profiles" / selector
    for folder in (_V2_ROOT, owner.parent, state.parent, state):
        shared_deja_v2.check_physical(folder, directory=True)
    for path in (
        _V2_ROOT / "release.json",
        state / "profile.json",
        state / "auth.dpapi",
        state / _OWNER_STATE_FILE,
        *(owner.parent / name for name in _OWNER_SOURCE_NAMES),
    ):
        shared_deja_v2.check_physical(path, directory=False)
    try:
        _validate_v2_acl(selector)
    except shared_deja_v2.RegistryCheckError as error:
        print(error, file=sys.stderr)
        raise
    return state


def _check_v2_release(owner: Path, profile: dict[str, Any]) -> None:
    root = owner.parent.parent
    release = _read_record(root / "release.json")
    shared_deja_v2.check_release(root, release, profile, _OWNER_SOURCE_NAMES)


def attach_deja_owner(workspace: Path) -> DejaOwnerAttachment:
    """Read the native route and attach to its approved live owner."""
    try:
        if not (
            sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
        ):
            raise ValueError(
                "Deja attachment requires isolated Python without bytecode"
            )
        workspace = _physical(workspace)
        python, owner, selector = _registered_route(workspace)
        if _physical(Path(sys.executable)) != python:
            raise ValueError("Deja attachment requires the registered Python")
        if _V2_SELECTOR.fullmatch(selector):
            shared_deja_v2.check_interpreter(python)
            shared_deja_v2.check_workspace(workspace)
        state_dir = _registered_state(owner, selector)
        profile = _read_record(state_dir / "profile.json")
        if _V2_SELECTOR.fullmatch(selector):
            if profile.get("name") != selector:
                raise ValueError("Deja v2 profile name changed")
            _check_v2_release(owner, profile)
        if profile.get("allow_notes") is not False or workspace != _physical(
            Path(profile["workspace"])
        ):
            raise ValueError("The Deja profile must be read-only for this workspace")
        _check_owner_sources(owner, profile.get("sources"))
        owned = runpy.run_path(str(owner))
        wire = owned["wire"]
        core = owned["core"]
        if Path(sys.executable) != core.PYTHON:
            raise ValueError("Deja attachment requires the pinned owner Python")
        with wire["provider"].win32.Root(
            workspace, expected=profile["workspace_identity"]
        ):
            state, verified_profile, key = owned["load"](selector)
        if state != state_dir or verified_profile != profile:
            raise ValueError("Deja registration changed during attachment")
        identity = _OwnerIdentity.from_record(_read_record(state / _OWNER_STATE_FILE))
        if identity.stamp != wire["digest"](wire["encode"](profile)):
            raise ValueError("The Deja owner serves a different profile")
        attachment = DejaOwnerAttachment(state, identity, key, wire, core.process_birth)
        attachment.check_ready()
        attachment.call(_TOOLS_LIST)
        return attachment
    except (
        ImportError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as error:
        raise DejaOwnerUnavailable(
            "No verified read-only Deja owner attachment"
        ) from error


def _stdio_error(
    request_id: int | str | None, code: int, message: str
) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _owner_tool_params(
    method: str, params: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Omit local discovery metadata while preserving operation parameters."""
    if method != _TOOLS_LIST or not params or "_meta" not in params:
        return params
    metadata = params["_meta"]
    if not isinstance(metadata, dict):
        raise DejaOwnerRequestRejected("Invalid Deja catalogue metadata")
    if "progressToken" in metadata and type(metadata["progressToken"]) not in (
        str,
        int,
    ):
        raise DejaOwnerRequestRejected("Invalid MCP progress token")
    return {key: value for key, value in params.items() if key != "_meta"}


def _stdio_reply(
    request: object, get_attachment: Callable[[], DejaOwnerAttachment]
) -> dict[str, Any] | None:
    if (
        not isinstance(request, dict)
        or request.get("jsonrpc") != "2.0"
        or not isinstance(request.get("method"), str)
    ):
        return _stdio_error(None, -32600, "Invalid JSON-RPC request")
    if "id" not in request:
        return None
    request_id = request["id"]
    if type(request_id) not in (int, str):
        return _stdio_error(None, -32600, "Invalid JSON-RPC request ID")
    method = request["method"]
    params = request.get("params")
    if params is not None and not isinstance(params, dict):
        return _stdio_error(request_id, -32602, "Invalid JSON-RPC parameters")
    if method == "initialize":
        get_attachment().check_ready()
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "deja", "version": "0.17.0"},
        }
    elif method == "ping":
        get_attachment().check_ready()
        result = {}
    elif method in (_TOOLS_LIST, "tools/call"):
        try:
            owner_params = _owner_tool_params(method, params)
            result = get_attachment().call(method, owner_params)
        except DejaOwnerRequestRejected:
            return _stdio_error(request_id, -32602, "Deja request rejected")
        code = result.get("rpc_error")
        if type(code) is int:
            return _stdio_error(request_id, code, "Deja owner rejected the request")
    else:
        return _stdio_error(request_id, -32601, "Deja method unavailable")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _write_stdio(reply: dict[str, Any]) -> None:
    data = json.dumps(reply, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    if len(data) > _MAX_RESPONSE_BYTES + _MAX_REQUEST_BYTES:
        raise ValueError("Deja response exceeds the stdio limit")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def run_registered_deja_stdio(workspace: Path) -> int:
    """Serve bounded MCP stdio using only the existing registered Deja owner."""
    # Wait for a request ID before reporting attachment failures to the client.
    get_attachment = cache(lambda: attach_deja_owner(workspace))
    try:
        while raw := sys.stdin.buffer.readline(_MAX_REQUEST_BYTES + 2):
            if len(raw) > _MAX_REQUEST_BYTES + 1 or not raw.endswith(b"\n"):
                return 1
            try:
                request = json.loads(raw)
            except (RecursionError, ValueError):
                _write_stdio(_stdio_error(None, -32700, "Invalid JSON-RPC JSON"))
                continue
            try:
                reply = _stdio_reply(request, get_attachment)
            except DejaOwnerUnavailable:
                # Attachment and requests both require a validated ID.
                _write_stdio(
                    _stdio_error(request["id"], -32000, "Deja owner unavailable")
                )
                return 1
            if reply is not None:
                _write_stdio(reply)
    except (DejaOwnerUnavailable, OSError, ValueError):
        return 1
    return 0
