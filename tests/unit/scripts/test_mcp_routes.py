"""Native authority, secret minimization, drift and diagnostic-process contracts."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

import pytest

pytestmark = pytest.mark.unit

from scripts.ai.codex import doctor
from scripts.ai.codex.mcp_routes import (
    changed_routes,
    route_snapshot,
    transport_projection,
)
from scripts.ai.codex.native_mcp_config import (
    ConfigCapture,
    NativeConfigClient,
    NativeConfigError,
)

SECRET = "do-not-log-this-credential"
USER = {"type": "user", "file": "/user/config.toml"}
PROJECT = {"type": "project", "dotCodexFolder": "/project/.codex"}


def capture(tmp_path: Path) -> ConfigCapture:
    entry = {
        "command": "python",
        "args": ["-I", "/project/adapter.py", "--profile", "graph-a"],
        "env": {"GITHUB_TOKEN": SECRET, "GITHUB_TOOLSETS": "repos"},
        "startup_timeout_sec": 90,
        "tool_timeout_sec": 120,
    }
    payload = {
        "config": {"mcp_servers": {"github": entry}},
        "origins": {"mcp_servers.github.command": {"name": USER, "version": SECRET}},
        "layers": [
            {
                "name": USER,
                "version": SECRET,
                "config": {"mcp_servers": {"github": deepcopy(entry)}},
            }
        ],
    }
    return ConfigCapture(tmp_path, payload)


def snapshot(value: ConfigCapture, **kwargs: object) -> dict[str, object]:
    return route_snapshot(
        value, expected=["github", "memory"], project_profile="stable", **kwargs
    )


def test_native_effective_value_wins_without_remerging_layers(tmp_path: Path) -> None:
    value = capture(tmp_path)
    value.payload["layers"].insert(
        0,
        {
            "name": PROJECT,
            "version": "ignored",
            "config": {"mcp_servers": {"github": {"command": "node"}}},
        },
    )
    value.payload["origins"]["mcp_servers.github.command"] = {
        "name": PROJECT,
        "version": SECRET,
    }
    result = snapshot(value)
    selection = result["routes"]["github"]["selection"]
    assert selection["transport"]["command"] == "python"
    assert selection["origins"]["command"] == PROJECT
    assert [item["source"] for item in selection["declarations"]] == [PROJECT, USER]
    assert result["missing"] == ["memory"]
    assert result["session_tool_readiness"] == "NOT_TESTED"


def test_no_credential_value_or_secret_revision_hash_is_published(
    tmp_path: Path,
) -> None:
    value = capture(tmp_path)
    value.payload["layers"][0]["disabledReason"] = SECRET
    rendered = json.dumps(snapshot(value))
    assert SECRET not in rendered
    assert SECRET not in repr(value)
    assert hashlib.sha256(SECRET.encode()).hexdigest() not in rendered
    assert "GITHUB_TOKEN" in rendered
    assert "native layer disabled" in rendered
    assert value.revisions() == (SECRET,)


def test_instance_recovery_does_not_change_selection_fingerprint(
    tmp_path: Path,
) -> None:
    value = capture(tmp_path)
    before = snapshot(value, instances={"github": {"generation": "one", "pid": 1}})
    after = snapshot(value, instances={"github": {"generation": "two", "pid": 2}})
    first, second = before["routes"]["github"], after["routes"]["github"]
    assert first["selection_fingerprint"] == second["selection_fingerprint"]
    assert first["runtime_instance"] != second["runtime_instance"]
    assert second["backend_identity_verified"] is False


def test_private_auth_rotation_marks_only_affected_route_stale(tmp_path: Path) -> None:
    before = capture(tmp_path)
    before.payload["config"]["mcp_servers"]["other"] = {"command": "node", "args": []}
    after = ConfigCapture(tmp_path, deepcopy(before.payload))
    after.payload["config"]["mcp_servers"]["github"]["env"]["GITHUB_TOKEN"] = (
        "rotated-private-value"
    )
    assert changed_routes(before, after) == ["github"]
    assert (
        snapshot(before)["routes"]["github"]["selection_fingerprint"]
        == snapshot(after)["routes"]["github"]["selection_fingerprint"]
    )


def test_same_binary_with_different_auth_profiles_is_not_deduplicated(
    tmp_path: Path,
) -> None:
    value = capture(tmp_path)
    servers = value.payload["config"]["mcp_servers"]
    servers["github-second"] = deepcopy(servers["github"])
    result = snapshot(
        value, auth_references={"github": "authority-a", "github-second": "authority-b"}
    )
    assert result["effective"] == ["github", "github-second"]
    assert (
        result["routes"]["github"]["selection_fingerprint"]
        != result["routes"]["github-second"]["selection_fingerprint"]
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"command": "python", "args": ["--token", SECRET]},
        {"command": "python", "args": ["--token=" + SECRET]},
        {"command": "node", "args": ["-e", SECRET]},
        {"command": "python", "args": ["-cprint('" + SECRET + "')"]},
        {"command": "node", "args": ["-econsole.log('" + SECRET + "')"]},
        {"command": "python", "args": ["--" + SECRET]},
        {"command": "node", "args": ["-DNAME=" + SECRET]},
        {"command": "python", "args": [SECRET]},
        {"url": "https://user:" + SECRET + "@example.org/mcp?key=" + SECRET},
        {"url": "https://example.org/" + SECRET},
        {"url": "https://example.org/mcp", "http_headers": {"Authorization": SECRET}},
    ],
)
def test_inline_credentials_and_opaque_arguments_are_omitted(
    entry: dict[str, object],
) -> None:
    public, complete = transport_projection(entry)
    assert SECRET not in json.dumps(public)
    assert complete is False


def test_env_header_reference_survives_without_its_value() -> None:
    public, complete = transport_projection(
        {
            "url": "https://api.example.org/mcp",
            "env_http_headers": {"Authorization": "MCP_TOKEN"},
        }
    )
    assert public["auth_env_references"] == {"Authorization": "MCP_TOKEN"}
    assert complete is True


def test_effective_disable_and_workspace_drift_are_explicit(tmp_path: Path) -> None:
    value = capture(tmp_path)
    value.payload["config"]["mcp_servers"]["github"]["enabled"] = False
    assert snapshot(value)["disabled"] == ["github"]
    assert changed_routes(value, ConfigCapture(tmp_path / "other", value.payload)) == [
        "github"
    ]


def server_command(tmp_path: Path, reply: str) -> list[str]:
    script = (
        "import json,sys,time\nfrom pathlib import Path\nPath(sys.argv[2]).touch()\nfor line in sys.stdin:\n request=json.loads(line)\n with Path(sys.argv[1]).open('a',encoding='utf-8') as log: log.write(json.dumps(request)+'\\n')\n "
        + reply.replace("\n", "\n ")
    )
    return [
        sys.executable,
        "-u",
        "-c",
        script,
        str(tmp_path / "requests.jsonl"),
        str(tmp_path / "fixture-ready"),
    ]


def test_native_exchange_only_reads_config_and_closes_owned_process(
    tmp_path: Path,
) -> None:
    payload = {"config": {"mcp_servers": {}}, "origins": {}, "layers": []}
    reply = (
        "if 'id' in request:\n result="
        + repr(payload)
        + " if request['method']=='config/read' else {'userAgent':'codex_cli_rs/1.2.3'}\n print(json.dumps({'id':request['id'],'result':result}),flush=True)"
    )
    client = NativeConfigClient(server_command(tmp_path, reply), tmp_path, timeout=4)
    with client:
        result = client.read()
    requests = [
        json.loads(line)
        for line in (tmp_path / "requests.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [item["method"] for item in requests] == [
        "initialize",
        "initialized",
        "config/read",
    ]
    assert requests[-1]["params"] == {"cwd": str(tmp_path), "includeLayers": True}
    assert result.payload == payload
    assert result.native_version == "1.2.3"
    assert client._process.poll() is not None


def test_native_skill_discovery_reports_conflicts_without_exposing_personal_paths(
    tmp_path: Path,
) -> None:
    from scripts.ai.codex.doctor import _skill_discovery

    skill_root = tmp_path / ".codex/skills"
    for name in ("grilling", "other-skill", "missing-skill"):
        entry = skill_root / name / "SKILL.md"
        entry.parent.mkdir(parents=True)
        entry.write_text(
            f"---\nname: {name}\ndescription: Test entry.\n---\n", encoding="utf-8"
        )
    personal = tmp_path / "private-home"
    entries = [
        {
            "name": "grilling",
            "path": str(skill_root / "grilling/SKILL.md"),
            "enabled": True,
        },
        {
            "name": "grilling",
            "path": str(personal / "grilling/SKILL.md"),
            "enabled": True,
        },
        {
            "name": "other-skill",
            "path": str(skill_root / "other-skill/SKILL.md"),
            "enabled": False,
        },
        {
            "name": "other-skill",
            "path": str(personal / "other-skill/SKILL.md"),
            "enabled": False,
        },
    ]
    payload = {"data": [{"cwd": str(tmp_path), "skills": entries, "errors": []}]}
    reply = (
        "if 'id' in request:\n result="
        + repr(payload)
        + " if request['method']=='skills/list' else "
        "{'userAgent':request['params']['clientInfo']['name']+'/1.2.3 (Windows 10.0.19045)'}\n"
        " print(json.dumps({'id':request['id'],'result':result}),flush=True)"
    )
    with NativeConfigClient(
        server_command(tmp_path, reply), tmp_path, timeout=4
    ) as client:
        version, inventory = client.list_skills()
        result = _skill_discovery(tmp_path, inventory)

    requests = [
        json.loads(line)
        for line in (tmp_path / "requests.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [item["method"] for item in requests] == [
        "initialize",
        "initialized",
        "skills/list",
    ]
    assert requests[-1]["params"] == {"cwds": [str(tmp_path)], "forceReload": True}
    assert version == "1.2.3"
    assert result["enabled_project"] == ["grilling"]
    assert result["disabled_project"] == ["other-skill"]
    assert result["undiscovered_project"] == ["missing-skill"]
    assert result["enabled_external_copies"] == ["grilling"]
    assert result["enabled_conflicts"] == ["grilling"]
    assert result["disabled_copies"] == ["other-skill"]
    assert result["selection_and_execution"] == "NOT_PROVEN"
    assert "private-home" not in json.dumps(result)


class _ReplyReadyClient(NativeConfigClient):
    """Exercise real reader errors after the fixture reply has been read.

    This fixture readiness bound matches the existing successful IPC fixture.
    It is separate from the unchanged 0.5-second observation deadline: these
    cases verify parsing, not end-to-end process startup latency.
    """

    def __init__(self, command: list[str], workspace: Path) -> None:
        self._reply_ready = threading.Event()
        super().__init__(command, workspace, timeout=0.5, max_message_bytes=1024)

    def _put(self, message: dict[str, Any] | None) -> None:
        super()._put(message)
        self._reply_ready.set()

    def _send(self, value: dict[str, Any]) -> None:
        super()._send(value)
        if value.get("method") == "initialize":
            assert self._reply_ready.wait(timeout=4), "fixture reader not ready"


def _wait_fixture_ready(tmp_path: Path) -> None:
    """Bound fixture startup separately; do not change the client deadline."""
    deadline = time.monotonic() + 4
    while not (tmp_path / "fixture-ready").is_file():
        assert time.monotonic() < deadline, "fixture process not ready"
        time.sleep(0.005)


def test_native_observation_timeout_does_not_replay_or_disclose_stderr(
    tmp_path: Path,
) -> None:
    client = NativeConfigClient(
        server_command(tmp_path, "time.sleep(5)"),
        tmp_path,
        timeout=0.5,
        max_message_bytes=1024,
    )
    with pytest.raises(NativeConfigError, match="observation timeout") as error:
        with client:
            _wait_fixture_ready(tmp_path)
            client.read()
    assert SECRET not in str(error.value)
    assert client._process.poll() is not None
    requests = (tmp_path / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(requests) == 1


@pytest.mark.parametrize(
    "reply,expected",
    [
        (
            "print(json.dumps({'id':request.get('id'),'error':{'code':-1,'message':'"
            + SECRET
            + "'}}),flush=True)",
            "request was rejected",
        ),
        (
            "print(json.dumps({'id':44,'method':'approval','params':{'secret':'"
            + SECRET
            + "'}}),flush=True)",
            "interactive native request refused",
        ),
        ("print('x'*2048,flush=True)", "exceeded bounds or was malformed"),
    ],
)
@pytest.mark.parametrize("fixture_startup_delay", [0.0, 0.6])
def test_native_failures_do_not_replay_or_disclose_stderr(
    tmp_path: Path, reply: str, expected: str, fixture_startup_delay: float
) -> None:
    command = server_command(tmp_path, reply)
    # A real delayed child must still exercise parsing, not an earlier timeout.
    command[3] = f"import time;time.sleep({fixture_startup_delay})\n" + command[3]
    client = _ReplyReadyClient(command, tmp_path)
    with pytest.raises(NativeConfigError, match=expected) as error:
        with client:
            client.read()
    assert SECRET not in str(error.value)
    assert client._process.poll() is not None
    requests = (tmp_path / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(requests) == 1


def test_routes_mode_uses_native_capture_without_transport_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.ai.codex import native_mcp_config

    class Stub:
        def __init__(self, command: list[str], workspace: Path) -> None:
            assert command == ["installed-codex", "app-server", "--stdio"]
            assert workspace == tmp_path

        def __enter__(self) -> Stub:
            return self

        def read(self) -> ConfigCapture:
            return capture(tmp_path)

        def __exit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(native_mcp_config, "NativeConfigClient", Stub)
    monkeypatch.setattr(
        doctor, "profile_plan", lambda *args: {"selected": ["github", "memory"]}
    )
    monkeypatch.setattr(
        doctor,
        "_probe",
        lambda *args: pytest.fail("routes mode must not probe/start MCP"),
    )
    assert (
        doctor.run_routes(
            tmp_path,
            "stable",
            codex_executable=Path("installed-codex"),
            output_json=True,
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["missing"] == ["memory"]
    assert report["readiness_level"] == "configuration"
    assert SECRET not in json.dumps(report)


def test_registered_positional_profile_changes_selection_identity(
    tmp_path: Path,
) -> None:
    value = capture(tmp_path)
    entry = value.payload["config"]["mcp_servers"]["github"]
    entry["args"] = ["-I", "/approved/deja-owner.py", "client", "bioetl-main"]
    before = snapshot(value)["routes"]["github"]
    entry["args"][-1] = "bioetl-other"
    after = snapshot(value)["routes"]["github"]
    assert before["selection"]["chain"]["profile"]["adapter_profile"] == "bioetl-main"
    assert before["selection_fingerprint"] != after["selection_fingerprint"]


def test_unknown_adapter_client_argument_stays_opaque() -> None:
    projected, complete = transport_projection(
        {
            "command": "python",
            "args": [
                "/unreviewed/other-owner.py",
                "client",
                SECRET,
            ],
        }
    )
    assert SECRET not in json.dumps(projected)
    assert "adapter_profile_reference" not in projected
    assert complete is False


@pytest.mark.parametrize(
    "adapter,options,profile",
    [
        ("deja-owner.py", [], "bioetl-main"),
        ("filesystem-owner.py", ["--production"], "a" * 64),
    ],
)
def test_registered_positional_profile_is_a_complete_transport(
    tmp_path: Path,
    adapter: str,
    options: list[str],
    profile: str,
) -> None:
    args = ["-I", "-S", "-B", str(tmp_path / adapter), *options, "client", profile]
    projected, complete = transport_projection({"command": "python", "args": args})
    assert projected["adapter_profile_reference"] == profile
    assert projected["args"] == args
    assert complete is True


def test_registered_profile_does_not_hide_other_omitted_arguments(
    tmp_path: Path,
) -> None:
    projected, complete = transport_projection(
        {
            "command": "python",
            "args": [
                str(tmp_path / "deja-owner.py"),
                "--token",
                SECRET,
                "client",
                "bioetl-main",
            ],
        }
    )
    assert projected["adapter_profile_reference"] == "bioetl-main"
    assert SECRET not in json.dumps(projected)
    assert complete is False


def test_invalid_positional_profile_remains_opaque(tmp_path: Path) -> None:
    projected, complete = transport_projection(
        {
            "command": "python",
            "args": [
                str(tmp_path / "deja-owner.py"),
                "client",
                "invalid/profile",
            ],
        }
    )
    assert "adapter_profile_reference" not in projected
    assert "invalid/profile" not in json.dumps(projected)
    assert complete is False


@pytest.fixture
def workspace_memory_entry(tmp_path: Path) -> dict[str, object]:
    return {
        "command": "python",
        "args": [
            "-I",
            "-S",
            "-B",
            str(tmp_path / "project-memory-scoped-client.py"),
            "--workspace",
            str(tmp_path),
            "--project",
            "bioetl",
            "--policy",
            "read-write",
        ],
    }


@pytest.mark.parametrize("policy", ["read-only", "read-write"])
@pytest.mark.parametrize("project", ["bioetl", "BioETL"])
def test_workspace_memory_selector_is_complete(
    workspace_memory_entry: dict[str, object],
    policy: str,
    project: str,
) -> None:
    workspace_memory_entry["args"][-1] = policy
    workspace_memory_entry["args"][7] = project
    projected, complete = transport_projection(workspace_memory_entry)
    assert complete is True
    assert projected["args"] == workspace_memory_entry["args"]
    # The branch-specific registration is selected at runtime, not invented here.
    assert "adapter_profile_reference" not in projected


@pytest.mark.parametrize(
    "position,value",
    [
        (3, "/approved/unknown-adapter.py"),
        (5, "https://example.org/workspace"),
        (6, "--token"),
        (7, "invalid/project"),
        (7, "custom.project-1"),
        (9, SECRET),
    ],
)
def test_invalid_workspace_memory_selector_remains_incomplete(
    workspace_memory_entry: dict[str, object],
    position: int,
    value: str,
) -> None:
    workspace_memory_entry["args"][position] = value
    projected, complete = transport_projection(workspace_memory_entry)
    assert complete is False
    assert SECRET not in json.dumps(projected)


def test_workspace_memory_selector_does_not_accept_extra_secret_arguments(
    workspace_memory_entry: dict[str, object],
) -> None:
    workspace_memory_entry["args"].extend(["--token", SECRET])
    projected, complete = transport_projection(workspace_memory_entry)
    assert complete is False
    assert SECRET not in json.dumps(projected)


def test_workspace_memory_options_are_not_globally_safe(
    tmp_path: Path,
    workspace_memory_entry: dict[str, object],
) -> None:
    workspace_memory_entry["args"][3] = str(tmp_path / "another-client.py")
    projected, complete = transport_projection(workspace_memory_entry)
    assert complete is False
    assert "bioetl" not in projected["args"]
    assert "read-write" not in json.dumps(projected)


@pytest.mark.parametrize("position,value", [(7, "BioETL"), (9, "read-only")])
def test_workspace_memory_scope_changes_selection_identity(
    tmp_path: Path,
    workspace_memory_entry: dict[str, object],
    position: int,
    value: str,
) -> None:
    before = capture(tmp_path)
    before.payload["config"]["mcp_servers"]["memory"] = workspace_memory_entry
    after = ConfigCapture(tmp_path, deepcopy(before.payload))
    after.payload["config"]["mcp_servers"]["memory"]["args"][position] = value
    first, second = snapshot(before), snapshot(after)
    assert first["routes"]["memory"]["projection_complete"] is True
    assert second["routes"]["memory"]["projection_complete"] is True
    assert (
        first["routes"]["memory"]["selection_fingerprint"]
        != second["routes"]["memory"]["selection_fingerprint"]
    )
    assert (
        first["routes"]["github"]["selection_fingerprint"]
        == second["routes"]["github"]["selection_fingerprint"]
    )
    assert changed_routes(before, after) == ["memory"]


@pytest.mark.parametrize("directory", ["approved", "unknown"])
def test_memory_project_name_cannot_declassify_a_valid_looking_secret(
    tmp_path: Path,
    workspace_memory_entry: dict[str, object],
    directory: str,
) -> None:
    workspace_memory_entry["args"][3] = str(
        tmp_path / directory / "project-memory-scoped-client.py"
    )
    workspace_memory_entry["args"][7] = SECRET
    projected, complete = transport_projection(workspace_memory_entry)
    assert SECRET not in json.dumps(projected)
    assert hashlib.sha256(SECRET.encode()).hexdigest() not in json.dumps(projected)
    assert complete is False
