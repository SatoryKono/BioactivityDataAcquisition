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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registration preflight")
@pytest.mark.parametrize(
    ("status", "message"),
    [
        (0, None),
        (23, "registration checks rejected"),
        (1, "checker could not complete"),
    ],
)
def test_registry_preflight_reports_only_qualified_refusals(
    monkeypatch: pytest.MonkeyPatch, status: int, message: str | None
) -> None:
    def checker(args: list[str], **settings: Any) -> subprocess.CompletedProcess:
        assert args[-2:] == ["-CheckV2Acl", "bioetl-v2-fixture"]
        assert "-ExecutionPolicy" not in args
        assert set(settings["env"]) == {"SystemRoot", "PSModulePath"}
        return subprocess.CompletedProcess(args, status)

    monkeypatch.setattr(deja.shared_deja_v2.subprocess, "run", checker)
    if message is None:
        deja.shared_deja_v2.validate_acl("bioetl-v2-fixture")
    else:
        with pytest.raises(deja.shared_deja_v2.RegistryCheckError, match=message):
            deja.shared_deja_v2.validate_acl("bioetl-v2-fixture")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows child profile selection")
@pytest.mark.parametrize("explicit", [False, True])
def test_stdio_child_uses_its_selected_profile(tmp_path: Path, explicit: bool) -> None:
    scripts = Path(__file__).resolve().parents[3] / "scripts/ai/mcp"
    inherited = tmp_path / "inherited"
    selected = tmp_path / "selected profile"
    inherited.mkdir()
    selected.mkdir()
    # Both profiles are artificial. The child reads only its own home path.
    probe = tmp_path / "profile.py"
    probe.write_text(
        "from pathlib import Path\nprint(Path.home().name)\n", encoding="utf-8"
    )
    command = r"""
. $env:RELAY_SCRIPT
$params = @{}
if ($env:EXPLICIT_PROFILE -eq 'yes') { $params.ProfileRoot = $env:SELECTED_PROFILE }
exit (Invoke-OwnedMcpStdio -Python $env:PROBE_PYTHON -Arguments ('-I -S -B "' + $env:PROBE_SCRIPT + '"') @params)
"""
    powershell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
        env={
            **{k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")},
            "USERPROFILE": str(inherited),
            "SELECTED_PROFILE": str(selected),
            "EXPLICIT_PROFILE": "yes" if explicit else "no",
            "PROBE_PYTHON": sys.executable,
            "PROBE_SCRIPT": str(probe),
            "RELAY_SCRIPT": str(scripts / "support/run_owned_stdio.ps1"),
        },
        input=b"",
        capture_output=True,
        timeout=20,
        check=True,
    )
    assert result.stdout.decode().strip() == (selected if explicit else inherited).name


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


def _run_deja_powershell_fixture(function: str, commands: str, **variables: str) -> str:
    repo = Path(__file__).resolve().parents[3]
    bootstrap = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$definitions = [ordered]@{
    'Assert-McpPilotPathAcl' = $env:BIOETL_FIXTURE_PROBE
    $env:BIOETL_FIXTURE_FUNCTION = $env:BIOETL_FIXTURE_WRAPPER
}
foreach ($name in $definitions.Keys) {
    $tokens = $null
    $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile(
        $definitions[$name], [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw "Invalid fixture source for $name" }
    $definition = $ast.Find({param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq $name
    }, $false)
    if ($null -eq $definition) { throw "Missing fixture target $name" }
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
$fixtureAcl = New-Object Security.AccessControl.FileSecurity
$fixtureAcl.SetSecurityDescriptorSddlForm($env:BIOETL_FIXTURE_SDDL)
"""
    encoded = base64.b64encode((bootstrap + commands).encode("utf-16-le")).decode()
    powershell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={
            **{
                name: os.environ[name]
                for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
            },
            "BIOETL_FIXTURE_WRAPPER": str(repo / "scripts/ai/mcp/mcp_deja_wrapper.ps1"),
            "BIOETL_FIXTURE_PROBE": str(
                repo / "scripts/ops/runtime/mcp/shared-auth-probe.ps1"
            ),
            "BIOETL_FIXTURE_FUNCTION": function,
            **{f"BIOETL_FIXTURE_{name}": value for name, value in variables.items()},
        },
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout.decode().strip()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DACL policy")
@pytest.mark.parametrize(
    ("sddl", "outcome"),
    [
        ("O:SYG:SYD:P(A;;FA;;;SY)", "accepted"),
        (
            "O:SYG:SYD:P(A;;FA;;;SY)(A;;FW;;;WD)",
            "grants access to an untrusted principal",
        ),
        ("O:SYG:SYD:(A;;FA;;;SY)", "requires a trusted owner and a private cache root"),
    ],
    ids=["private", "untrusted-write", "unprotected"],
)
def test_private_acl_policy_uses_the_supplied_security_descriptor(
    tmp_path: Path, sddl: str, outcome: str
) -> None:
    item = tmp_path / "dummy.txt"
    item.write_text("fixture", encoding="ascii")
    # Only the in-memory descriptor is varied. The file keeps its original DACL.
    result = _run_deja_powershell_fixture(
        "Assert-DejaV2Acl",
        r"""
function Get-Acl {
    [CmdletBinding()]
    param([string] $LiteralPath)
    if ($LiteralPath -ne $env:BIOETL_FIXTURE_ITEM) { throw 'Unexpected ACL scope' }
    return $fixtureAcl
}
try {
    Assert-DejaV2Acl -Item (Get-Item -LiteralPath $env:BIOETL_FIXTURE_ITEM) -TrustedSids @('S-1-5-18') -ForbiddenRights Write -RequireProtectedAcl
    'accepted'
} catch { $_.Exception.Message }
""",
        ITEM=str(item),
        SDDL=sddl,
    )
    assert outcome in result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DACL receipt")
@pytest.mark.parametrize("drift", [False, True], ids=["current", "changed"])
def test_private_acl_receipt_matches_measured_directory_permissions(
    tmp_path: Path, drift: bool
) -> None:
    sddl = "O:SYD:P(A;;FA;;;SY)"
    digest = hashlib.sha256(sddl.encode("utf-8")).hexdigest()
    result = _run_deja_powershell_fixture(
        "Assert-DejaV2AclReceipt",
        r"""
$directories = [ordered]@{}
foreach ($label in 'root','owner','profiles') {
    $directories[$label] = [IO.DirectoryInfo]::new((Join-Path $env:BIOETL_FIXTURE_ROOT $label))
}
function Get-Acl {
    [CmdletBinding()]
    param([string] $LiteralPath)
    if ($LiteralPath -notin $directories.Values.FullName) { throw 'Unexpected ACL scope' }
    return $fixtureAcl
}
$receipt = $env:BIOETL_FIXTURE_RECEIPT | ConvertFrom-Json
try {
    Assert-DejaV2AclReceipt $directories $receipt
    'accepted'
} catch { $_.Exception.Message }
""",
        ROOT=str(tmp_path),
        RECEIPT=json.dumps(
            {"root": digest, "owner": digest, "profiles": "0" * 64 if drift else digest}
        ),
        SDDL=sddl,
    )
    assert result == ("Deja v2 installation ACL changed." if drift else "accepted")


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


@pytest.mark.parametrize("token", [7, "native-request"])
def test_stdio_catalogue_accepts_native_request_metadata(
    monkeypatch: pytest.MonkeyPatch, _owner: Any, token: int | str
) -> None:
    attachment, _, tools = _owner
    peer = _Peer(reply={"tools": tools})
    _connect(monkeypatch, peer)
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {"_meta": {"progressToken": token}},
    }
    assert deja._stdio_reply(request, lambda: attachment) == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"tools": tools},
    }
    assert peer.forwarded() == [{"method": "tools/list"}]


@pytest.mark.parametrize(
    "params",
    [
        {"_meta": 7},
        {"_meta": {"progressToken": []}},
        {"_meta": {"progressToken": True}},
        {"_meta": {"progressToken": None}},
        {"_meta": {}, "cursor": "unsupported"},
    ],
)
def test_stdio_catalogue_rejects_invalid_parameters(
    monkeypatch: pytest.MonkeyPatch, _owner: Any, params: dict[str, Any]
) -> None:
    attachment, _, _ = _owner
    connections = _connect(monkeypatch, _Peer())
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": params}
    reply = deja._stdio_reply(request, lambda: attachment)
    assert reply is not None and reply["error"]["code"] == -32602
    assert connections == []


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
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> tuple[Path, Path, Path, dict[str, Any], list[str]]:
    v2_root = tmp_path / "private-release"
    monkeypatch.setattr(deja, "_V2_ROOT", v2_root)
    private_release = getattr(request, "param", "v1") == "v2"
    if private_release:
        state = v2_root / "profiles/bioetl-v2-main"
        owner_dir = v2_root / "owner"
    else:
        state = tmp_path / "AppData/Local/pc-agent/mcp-shared/deja-v1/bioetl-main"
        owner_dir = tmp_path / "pinned"
    state.mkdir(parents=True)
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
    if private_release:
        monkeypatch.chdir(workspace)
    python = owner_dir / "python.exe"
    if private_release:
        python = tmp_path / "private-runtime/runtime/python.exe"
        python.parent.mkdir(parents=True)
        monkeypatch.setattr(deja.shared_deja_v2, "_PYTHON", python)
        monkeypatch.setattr(
            deja.shared_deja_v2, "sys", SimpleNamespace(platform="win32")
        )
    python.write_bytes(b"pinned fixture")
    profile = {
        "allow_notes": False,
        "workspace": str(workspace),
        "workspace_identity": "fixture-workspace",
        "sources": sources,
    }
    if private_release:
        profile.update(name=state.name, image="sha256:" + "a" * 64)
        directories = {"root": v2_root, "owner": owner_dir, "profiles": state.parent}
        identities = {
            label: {
                "device": str(path.stat().st_dev),
                "file_id": str(path.stat().st_ino),
            }
            for label, path in directories.items()
        }
        acl = {label: _digest(label.encode()) for label in directories}
        release = {
            "schema": 2,
            "version": "0.17.0",
            "image": profile["image"],
            "sources": sources,
            "identities": identities,
            "acl": acl,
        }
        (v2_root / "release.json").write_bytes(_encode(release))
        (state / "auth.dpapi").write_bytes(b"synthetic placeholder")
        (state / "state.json").write_bytes(_encode({}))
        monkeypatch.setattr(deja, "_validate_v2_acl", lambda _selector: None)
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


@pytest.mark.parametrize("_registration", ["v1", "v2"], indirect=True)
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
    attachment = deja.attach_deja_owner(workspace)
    assert isinstance(attachment, deja.DejaOwnerAttachment)
    with pytest.raises(deja.DejaOwnerRequestRejected):
        attachment.call("tools/call", {"name": "remember", "arguments": {}})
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
@pytest.mark.parametrize("_registration", ["v1", "v2"], indirect=True)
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
        route = json.loads(manifest.read_bytes())["entries"]["deja"]
        Path(route["args"][3]).with_name("supervisor.py").write_bytes(b"changed")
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


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
def test_unsafe_private_acl_refuses_before_profile_read_or_owner_load(
    monkeypatch: pytest.MonkeyPatch, _registration: Any
) -> None:
    _, workspace, state, _, loaded = _registration
    checked = []

    def deny(selector: str) -> None:
        checked.append(selector)
        raise ValueError("Fixture ACL rejected")

    monkeypatch.setattr(deja, "_validate_v2_acl", deny)
    read_bytes = deja._read_profile_bytes

    def read_route_only(path: Path) -> bytes:
        assert not path.is_relative_to(deja._V2_ROOT), (
            "private file read before ACL check"
        )
        return read_bytes(path)

    monkeypatch.setattr(deja, "_read_profile_bytes", read_route_only)
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert checked == [state.name]
    assert loaded == []


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
def test_private_owner_rejects_different_client_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _registration: Any
) -> None:
    _, workspace, _, _, loaded = _registration
    other = tmp_path / "other-project"
    (other / ".git").mkdir(parents=True)
    monkeypatch.chdir(other)
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert loaded == []


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
def test_private_interpreter_must_match_the_os_registered_installation(
    tmp_path: Path, _registration: Any
) -> None:
    manifest, workspace, _, _, loaded = _registration
    other = tmp_path / "other-install/python.exe"
    other.parent.mkdir()
    other.write_bytes(b"fixture interpreter")
    data = json.loads(manifest.read_bytes())
    data["entries"]["deja"]["command"] = str(other)
    manifest.write_bytes(_encode(data))
    deja.sys.executable = str(other)
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert loaded == []


def test_private_release_root_is_fixed() -> None:
    assert deja._V2_ROOT == Path("C:/ProgramData/pc-agent/bioetl-deja-v2-py3137-r1")


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
@pytest.mark.parametrize(
    "violation", ["wrong-owner", "v1-selector", "invalid-v2-selector"]
)
def test_private_registry_requires_matching_owner_and_selector(
    tmp_path: Path, _registration: Any, violation: str
) -> None:
    manifest, workspace, state, _, loaded = _registration
    data = json.loads(manifest.read_bytes())
    args = data["entries"]["deja"]["args"]
    if violation == "wrong-owner":
        other = tmp_path / "other" / "deja-owner.py"
        other.parent.mkdir()
        for source in Path(args[3]).parent.glob("*.py"):
            (other.parent / source.name).write_bytes(source.read_bytes())
        args[3] = str(other)
    else:
        args[5] = "bioetl-main" if violation == "v1-selector" else "bioetl-v2-"
        legacy_dir = tmp_path / "AppData/Local/pc-agent/mcp-shared/deja-v1" / args[5]
        legacy_dir.mkdir(parents=True)
        copied_profile = json.loads((state / "profile.json").read_bytes())
        copied_profile["name"] = args[5]
        (legacy_dir / "profile.json").write_bytes(_encode(copied_profile))
    manifest.write_bytes(_encode(data))
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert loaded == []


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
@pytest.mark.parametrize("violation", ["moved-profile", "profile-name"])
def test_private_profile_requires_registered_location_and_name(
    tmp_path: Path, _registration: Any, violation: str
) -> None:
    _, workspace, state, profile, loaded = _registration
    if violation == "moved-profile":
        state.rename(tmp_path / "foreign-profile")
    else:
        profile["name"] = "bioetl-v2-other"
        (state / "profile.json").write_bytes(_encode(profile))
    with pytest.raises(deja.DejaOwnerUnavailable):
        deja.attach_deja_owner(workspace)
    assert loaded == []


@pytest.mark.parametrize("_registration", ["v2"], indirect=True)
@pytest.mark.parametrize(
    ("keys", "replacement"),
    [
        (("schema",), 1),
        (("version",), "0.16.0"),
        (("image",), "sha256:" + "b" * 64),
        (("sources", "supervisor.py"), "b" * 64),
        (("identities", "owner", "file_id"), "0"),
    ],
    ids=["schema", "version", "image", "source-pin", "directory-id"],
)
def test_private_release_rejects_drift_before_loading_owner(
    _registration: Any, keys: tuple[str, ...], replacement: int | str
) -> None:
    _, workspace, _, _, loaded = _registration
    path = deja._V2_ROOT / "release.json"
    release = json.loads(path.read_bytes())
    target = release
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = replacement
    path.write_bytes(_encode(release))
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


def test_stdio_reports_unavailable_owner_during_initialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempted = []

    def attach(workspace: Path) -> deja.DejaOwnerAttachment:
        attempted.append(workspace)
        raise deja.DejaOwnerUnavailable("private owner diagnostic")

    data = _request("initialize") + _request("initialize", 1) + _request("ping", 2)
    output = _stdio(monkeypatch, data, None)
    monkeypatch.setattr(deja, "attach_deja_owner", attach)

    assert deja.run_registered_deja_stdio(tmp_path) == 1
    assert attempted == [tmp_path]
    assert json.loads(output.getvalue()) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32000, "message": "Deja owner unavailable"},
    }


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
