"""Synthetic checks for the attach-only Windows Deja transport."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.ops.runtime.mcp import shared_deja_owner as deja

pytestmark = pytest.mark.unit

_KEY = b"fixture-only"
_GENERATION = "1" * 32


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registered Deja wrapper")
@pytest.mark.parametrize(
    "case", ["primary", "linked", "foreign-common", "foreign-backlink"]
)
def test_powershell_wrapper_verifies_physical_common_git_directory(
    tmp_path: Path, case: str
) -> None:
    main = tmp_path / "main"
    common = main / ".git"
    common.mkdir(parents=True)
    workspace = main
    if case != "primary":
        # Synthetic Git metadata only. No repository or worktree is created.
        workspace = tmp_path / "linked"
        workspace.mkdir()
        marker = workspace / ".git"
        gitdir = common / "worktrees" / "fixture"
        gitdir.mkdir(parents=True)
        marker.write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
        backlink = main / ".git" if case == "foreign-backlink" else marker
        (gitdir / "gitdir").write_text(f"{backlink}\n", encoding="utf-8")
        pointer = "../../.." if case == "foreign-common" else "../.."
        (gitdir / "commondir").write_text(f"{pointer}\n", encoding="utf-8")

    wrapper = (
        Path(__file__).resolve().parents[3] / "scripts/ai/mcp/mcp_deja_wrapper.ps1"
    )
    script = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:BIOETL_FIXTURE_DEJA_WRAPPER, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Wrapper contains PowerShell syntax errors' }
$names = @('Get-DejaPhysicalGitItem', 'Read-DejaGitPath', 'Assert-DejaGitCommonDirectory')
foreach ($name in $names) {
    $definition = $ast.Find({param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq $name
    }, $false)
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
Assert-DejaGitCommonDirectory $env:BIOETL_FIXTURE_DEJA_WORKSPACE $env:BIOETL_FIXTURE_DEJA_COMMON
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    powershell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={
            **os.environ,
            "BIOETL_FIXTURE_DEJA_WRAPPER": str(wrapper),
            "BIOETL_FIXTURE_DEJA_WORKSPACE": str(workspace),
            "BIOETL_FIXTURE_DEJA_COMMON": str(common),
        },
        capture_output=True,
        timeout=20,
        check=False,
    )
    if case in {"primary", "linked"}:
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        assert result.stdout == b""
    else:
        assert result.returncode != 0
        assert b"linked worktree Git metadata differs" in result.stderr


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _mac(key: bytes, label: bytes, context: bytes, value: bytes = b"") -> bytes:
    return hmac.digest(key, label + b"\0" + context + value, "sha256")


def _packet(value: bytes, key: bytes, label: bytes, context: bytes) -> bytes:
    return _mac(key, label, context, value) + value


def _verified(value: bytes, key: bytes, label: bytes, context: bytes) -> object:
    if not hmac.compare_digest(value[:32], _mac(key, label, context, value[32:])):
        raise ValueError("Synthetic authentication failure")
    return json.loads(value[32:])


@dataclass
class _Peer:
    generation: str = _GENERATION
    key: bytes = _KEY
    frames: list[bytes] = field(default_factory=list)
    reply: dict[str, Any] = field(default_factory=dict)

    def __enter__(self) -> _Peer:
        return self

    def __exit__(self, *args: Any) -> None:
        pass

    def context(self) -> bytes:
        return bytes.fromhex(self.generation) + self.frames[0] + bytes(32)

    def receive(self, limit: int) -> bytes:
        if limit == 64:
            return bytes(32) + _mac(self.key, b"hello", self.context())
        return _packet(_encode(self.reply), self.key, b"response", self.context())

    def forwarded(self) -> list[object]:
        return [
            _verified(frame, self.key, b"request", self.context())
            for frame in self.frames[1:]
        ]


def _wire() -> dict[str, Any]:
    return {
        "encode": _encode,
        "digest": _digest,
        "mac": _mac,
        "packet": _packet,
        "verified": _verified,
        "send": lambda peer, message: peer.frames.append(message),
        "receive": lambda peer, limit, **_kwargs: peer.receive(limit),
    }


@pytest.fixture
def _owner(
    tmp_path: Path,
) -> tuple[deja.DejaOwnerAttachment, dict[str, Any], list[dict[str, Any]]]:
    tools = [
        {"name": name, "inputSchema": {"type": "object"}}
        for name in sorted(deja.DEJA_READ_TOOLS)
    ]
    record = {
        "pid": 17,
        "birth": 44,
        "port": 31127,
        "generation": _GENERATION,
        "container": "2" * 64,
        "catalogue_sha256": _digest(_encode(tools)),
        "stamp": "3" * 64,
        "phase": "idle",
    }
    (tmp_path / "state.json").write_bytes(_encode(record))
    attachment = deja.DejaOwnerAttachment(
        tmp_path, deja._OwnerIdentity.from_record(record), _KEY, _wire(), lambda _: 44
    )
    return attachment, record, tools


def _connect(monkeypatch: pytest.MonkeyPatch, peer: _Peer) -> list[tuple[str, int]]:
    connections: list[tuple[str, int]] = []

    def connect(address: tuple[str, int], *, timeout: int) -> _Peer:
        assert timeout == 3
        connections.append(address)
        return peer

    monkeypatch.setattr(deja.socket, "create_connection", connect)
    return connections


def test_authenticates_registered_health_and_catalogue(
    monkeypatch: pytest.MonkeyPatch, _owner: Any
) -> None:
    attachment, record, tools = _owner
    health = _Peer(
        reply={
            "ready": True,
            **{field: record[field] for field in ("pid", "generation", "container")},
        }
    )
    assert _connect(monkeypatch, health) == []
    attachment.check_ready()
    assert health.forwarded() == [{"method": "health"}]
    catalogue = _Peer(reply={"tools": tools})
    connections = _connect(monkeypatch, catalogue)
    assert attachment.call("tools/list") == {"tools": tools}
    assert catalogue.forwarded() == [{"method": "tools/list"}]
    assert connections == [("127.0.0.1", record["port"])]


def test_admits_bounded_read_call(monkeypatch: pytest.MonkeyPatch, _owner: Any) -> None:
    attachment, _, _ = _owner
    peer = _Peer(reply={"content": [{"type": "text", "text": "fixture"}]})
    _connect(monkeypatch, peer)
    params = {"name": "recall", "arguments": {"query": "fixture"}}
    assert attachment.call("tools/call", params) == peer.reply
    assert peer.forwarded() == [{"method": "tools/call", "params": params}]
    assert _KEY.decode() not in repr(attachment)


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("stop", None),
        ("health", None),
        ("tools/call", {"name": "remember"}),
        ("tools/call", {"name": ["recall"]}),
        ("tools/list", {"cursor": "untrusted"}),
    ],
)
def test_forbidden_requests_never_connect(
    monkeypatch: pytest.MonkeyPatch, _owner: Any, method: str, params: Any
) -> None:
    attachment, _, _ = _owner
    connections = _connect(monkeypatch, _Peer())
    with pytest.raises(deja.DejaOwnerRequestRejected):
        attachment.call(method, params)
    assert connections == []


def test_rotated_journal_never_connects(
    monkeypatch: pytest.MonkeyPatch, _owner: Any, tmp_path: Path
) -> None:
    attachment, record, _ = _owner
    record["generation"] = "4" * 32
    (tmp_path / "state.json").write_bytes(_encode(record))
    connections = _connect(monkeypatch, _Peer())
    with pytest.raises(deja.DejaOwnerUnavailable):
        attachment.call("tools/list")
    assert connections == []


@pytest.mark.parametrize(
    "peer", [_Peer(generation="4" * 32), _Peer(key=b"foreign-fixture")]
)
def test_rotated_or_foreign_peer_never_receives_request(
    monkeypatch: pytest.MonkeyPatch, _owner: Any, peer: _Peer
) -> None:
    attachment, _, _ = _owner
    connections = _connect(monkeypatch, peer)
    with pytest.raises(deja.DejaOwnerUnavailable):
        attachment.call("tools/list")
    assert len(connections) == len(peer.frames) == 1
    assert len(peer.frames[0]) == 32


def test_dropped_connection_is_never_retried(
    monkeypatch: pytest.MonkeyPatch, _owner: Any
) -> None:
    attachment, _, _ = _owner
    connections = []

    def connect(address: tuple[str, int], **_kwargs: Any) -> None:
        connections.append(address)
        raise ConnectionRefusedError

    monkeypatch.setattr(deja.socket, "create_connection", connect)
    with pytest.raises(deja.DejaOwnerUnavailable):
        attachment.call("tools/list")
    assert len(connections) == 1


def test_authentic_catalogue_drift_is_rejected(
    monkeypatch: pytest.MonkeyPatch, _owner: Any
) -> None:
    attachment, _, tools = _owner
    peer = _Peer(reply={"tools": [{**tools[0], "description": "Changed"}, *tools[1:]]})
    _connect(monkeypatch, peer)
    with pytest.raises(deja.DejaOwnerUnavailable, match="catalogue changed"):
        attachment.call("tools/list")


@pytest.fixture
def _registration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Path, Path, Path, dict[str, Any], list[str]]:
    state = tmp_path / "AppData/Local/pc-agent/mcp-shared/deja-v1/bioetl-main"
    state.mkdir(parents=True)
    owner_dir = tmp_path / "pinned"
    owner_dir.mkdir()
    sources = {}
    for name in deja._OWNER_SOURCE_NAMES:
        module = owner_dir / name
        module.write_bytes(name.encode())
        sources[name] = _digest(name.encode())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    git_common = workspace / ".git"
    git_common.mkdir()
    python = owner_dir / "python.exe"
    python.write_bytes(b"pinned fixture")
    profile = {
        "allow_notes": False,
        "workspace": str(workspace),
        "workspace_identity": "fixture-workspace",
        "sources": sources,
    }
    (state / "profile.json").write_bytes(_encode(profile))
    manifest = tmp_path / ".config/pc-agent/codex-routes.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(
        _encode(
            {
                "schema": 1,
                "git_common": str(git_common),
                "entries": {
                    "deja": {
                        "command": str(python),
                        "args": [
                            "-I",
                            "-S",
                            "-B",
                            str(owner_dir / "deja-owner.py"),
                            "client",
                            state.name,
                        ],
                    },
                },
            }
        )
    )
    monkeypatch.setattr(deja.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(
        deja,
        "sys",
        SimpleNamespace(
            executable=str(python),
            flags=SimpleNamespace(
                isolated=True, no_site=True, dont_write_bytecode=True
            ),
        ),
    )
    loaded = []

    def run_path(source: str) -> dict[str, Any]:
        loaded.append(source)
        return {
            "wire": {
                **_wire(),
                "provider": SimpleNamespace(
                    win32=SimpleNamespace(Root=lambda *_args, **_kwargs: nullcontext())
                ),
            },
            "core": SimpleNamespace(
                PYTHON=Path(deja.sys.executable), process_birth=lambda _: 44
            ),
            "load": lambda _: (state, profile, _KEY),
        }

    monkeypatch.setattr(deja, "runpy", SimpleNamespace(run_path=run_path))
    return manifest, workspace, state, profile, loaded


def test_attachment_only_loads_pinned_runtime_and_existing_owner(
    monkeypatch: pytest.MonkeyPatch, _registration: Any, _owner: Any
) -> None:
    _, workspace, state, profile, loaded = _registration
    _, record, tools = _owner
    record["stamp"] = _digest(_encode(profile))
    (state / "state.json").write_bytes(_encode(record))
    health = _Peer(
        reply={
            "ready": True,
            **{field: record[field] for field in ("pid", "generation", "container")},
        }
    )
    catalogue = _Peer(reply={"tools": tools})
    responses = iter((health, catalogue))
    monkeypatch.setattr(
        deja.socket, "create_connection", lambda *_args, **_kwargs: next(responses)
    )
    assert isinstance(deja.attach_deja_owner(workspace), deja.DejaOwnerAttachment)
    assert len(loaded) == 1
    assert health.forwarded() == [{"method": "health"}]
    assert catalogue.forwarded() == [{"method": "tools/list"}]
    assert (state / "state.json").read_bytes() == _encode(record)


@pytest.mark.parametrize(
    "violation",
    [
        "notes-enabled",
        "wrong-workspace",
        "foreign-git-binding",
        "source-drift",
        "unknown-arguments",
        "fallback-python",
    ],
)
def test_rejects_unapproved_registration_before_loading_owner(
    tmp_path: Path, _registration: Any, violation: str
) -> None:
    manifest, workspace, state, profile, loaded = _registration
    if violation == "notes-enabled":
        profile["allow_notes"] = True
        (state / "profile.json").write_bytes(_encode(profile))
    elif violation == "wrong-workspace":
        profile["workspace"] = str(tmp_path)
        (state / "profile.json").write_bytes(_encode(profile))
    elif violation == "foreign-git-binding":
        data = json.loads(manifest.read_bytes())
        data["git_common"] = str(tmp_path / "foreign" / ".git")
        manifest.write_bytes(_encode(data))
    elif violation == "source-drift":
        (tmp_path / "pinned/supervisor.py").write_bytes(b"changed")
    elif violation == "unknown-arguments":
        data = json.loads(manifest.read_bytes())
        data["entries"]["deja"]["args"].append("--allow-notes")
        manifest.write_bytes(_encode(data))
    else:
        other_python = tmp_path / "python.exe"
        other_python.write_bytes(b"unregistered fixture")
        deja.sys.executable = str(other_python)
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert loaded == []


def _request(method: str, request_id: int | None = None, **params: Any) -> bytes:
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        message["id"] = request_id
    if params:
        message["params"] = params
    return _encode(message) + b"\n"


def _stdio(monkeypatch: pytest.MonkeyPatch, data: bytes, attachment: Any) -> BytesIO:
    output = BytesIO()
    monkeypatch.setattr(
        deja,
        "sys",
        SimpleNamespace(
            stdin=SimpleNamespace(buffer=BytesIO(data)),
            stdout=SimpleNamespace(buffer=output),
        ),
    )
    monkeypatch.setattr(deja, "attach_deja_owner", lambda _: attachment)
    return output


def test_stdio_initialize_notification_ping_and_tool_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = []

    def ready() -> None:
        events.append("health")

    def call(method: str, params: Any) -> dict[str, Any]:
        events.append((method, params))
        return {"tools": []} if method == "tools/list" else {"content": []}

    output = _stdio(
        monkeypatch,
        b"".join(
            (
                _request("initialize", 1, protocolVersion="2024-11-05"),
                _request("notifications/initialized"),
                _request("ping", 2),
                _request("tools/list", 3),
                _request("tools/call", 4, name="recall", arguments={}),
            )
        ),
        SimpleNamespace(check_ready=ready, call=call),
    )
    assert deja.run_registered_deja_stdio(tmp_path) == 0
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2, 3, 4]
    assert replies[0]["result"]["capabilities"] == {"tools": {}}
    assert replies[1]["result"] == {}
    assert replies[2]["result"] == {"tools": []}
    assert replies[3]["result"] == {"content": []}
    assert events == [
        "health",
        "health",
        ("tools/list", None),
        ("tools/call", {"name": "recall", "arguments": {}}),
    ]


def test_stdio_reports_owner_loss_and_does_not_process_pending_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = []

    def call(method: str, _params: Any) -> dict[str, Any]:
        events.append(method)
        raise deja.DejaOwnerUnavailable("fixture detail must stay private")

    output = _stdio(
        monkeypatch,
        _request("tools/list", 1) + _request("tools/call", 2, name="recall"),
        SimpleNamespace(call=call),
    )
    assert deja.run_registered_deja_stdio(tmp_path) == 1
    assert events == ["tools/list"]
    assert json.loads(output.getvalue()) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32000, "message": "Deja owner unavailable"},
    }


def test_stdio_rejects_oversize_without_processing_next_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _stdio(
        monkeypatch,
        b"x" * (deja._MAX_REQUEST_BYTES + 1) + b"\n" + _request("ping", 1),
        object(),
    )
    assert deja.run_registered_deja_stdio(tmp_path) == 1
    assert output.getvalue() == b""


def test_stdio_keeps_running_through_parse_and_policy_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def call(_method: str, _params: Any) -> dict[str, Any]:
        raise deja.DejaOwnerRequestRejected("fixture detail")

    output = _stdio(
        monkeypatch,
        b"x\n" + _request("tools/call", 1, name="remember") + _request("stop", 2),
        SimpleNamespace(call=call),
    )
    assert deja.run_registered_deja_stdio(tmp_path) == 0
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply["error"]["code"] for reply in replies] == [-32700, -32602, -32601]
    assert b"fixture detail" not in output.getvalue()
