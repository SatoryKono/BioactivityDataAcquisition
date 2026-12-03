"""Unit tests for authenticated shared MCP workspace recovery."""

from __future__ import annotations

import json
import runpy
from pathlib import Path

import pytest

from scripts.ai.codex import setup_mcp


pytestmark = pytest.mark.unit


def test_devin_daily_overlay_excludes_optional_and_deja_routes() -> None:
    root = Path(__file__).resolve().parents[3]
    generator = runpy.run_path(
        str(root / "scripts/ops/runtime/mcp/apply-shared-to-devin.py")
    )
    daily = generator["build_local_servers"]()
    optional = generator["build_local_servers"](include_optional=True)

    assert {name for name, entry in daily.items() if not entry.get("disabled")} == (
        set(setup_mcp.MCP_PROFILE_STABLE) - {"deja"}
    )
    assert daily["deja"]["disabled"]
    assert daily["deepwiki"]["disabled"]
    assert daily["docker"]["disabled"]
    assert not optional["deja"].get("disabled")
    assert not optional["deepwiki"].get("disabled")
    assert "grafana" not in daily and "prometheus" not in daily


_SHARED_RECOVERY_SURFACES = (
    (".codex/settings.json", "mcpServers", "codex"),
    (".vscode/mcp.json", "servers", "editor"),
    (".cursor/mcp.json", "mcpServers", "editor"),
)
_SHARED_RECOVERY_ROUTES = {
    "filesystem": 8827,
    "fetch": 8821,
    "github": 8820,
    "context7": 8815,
    "ast-grep": 8816,
    "deja": 8814,
    "adr-analysis": 8813,
    "code-analyzer": 8828,
}
_SHARED_RECOVERY_BEARER = {
    "context7": "BIOETL_MCP_CONTEXT7_BEARER_TOKEN",
    "ast-grep": "BIOETL_MCP_AST_GREP_BEARER_TOKEN",
}
_SHARED_RECOVERY_KEY = "BIOETL_MCP_SHARED_API_KEY"
_SHARED_RECOVERY_POLICY = {
    "enabled": False,
    "enabled_tools": ["lookup"],
    "disabled_tools": ["write"],
    "tools": {"lookup": {"approval_mode": "prompt"}},
    "startup_timeout_sec": 23,
    "tool_timeout_sec": 7,
}


@pytest.fixture
def shared_recovery_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    workspace = tmp_path / "workspace"
    baseline = tmp_path / "post-pilot-backups"
    stage = tmp_path / "staging"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: home)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.delenv("BIOETL_CODEX_ROUTES_FILE", raising=False)
    for name in (*_SHARED_RECOVERY_BEARER.values(), _SHARED_RECOVERY_KEY):
        monkeypatch.setenv(name, f"literal-fixture-{name}")
    before = {}
    for relative, key, _ in _SHARED_RECOVERY_SURFACES:
        payload = {
            "editor-preferences": {"theme": "keep", "telemetry": False},
            key: {
                "custom-local": {"command": "custom-owner", "args": ["--keep"]},
                "ref": {"type": "http", "url": "https://ref.invalid/mcp"},
                **{
                    name: {
                        "type": "stdio",
                        "command": "historical-owner",
                        "args": ["--old-route"],
                        "env": {"SCOPE": "fixture-selected-stale-config"},
                        **_SHARED_RECOVERY_POLICY,
                    }
                    for name in _SHARED_RECOVERY_ROUTES
                },
            },
        }
        for root in (workspace, baseline):
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload), encoding="utf-8")
            before[target] = target.read_bytes()
    for root, relative in (
        (workspace, ".mcp.json"),
        (workspace, ".zed/mcp.json"),
        (workspace, ".devin/config.json"),
        (workspace, ".gemini/settings.json"),
        (workspace, ".codex/mcp-profile.json"),
        (home, ".codex/config.toml"),
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"guarded fixture bytes")
        before[target] = target.read_bytes()

    args = [
        "--shared-recovery",
        "--recovery-baseline",
        str(baseline),
        "--root",
        str(stage),
        "--workspace-root",
        str(workspace),
        "--profile",
        "stable",
        "--transport-mode",
        "shared",
        "--skip-codex",
        "--skip-gemini-settings",
    ]
    return workspace, baseline, stage, home, before, args


def _shared_recovery_auth(route: str, client: str) -> dict[str, object]:
    bearer_variable = _SHARED_RECOVERY_BEARER.get(route)
    if client == "codex":
        if bearer_variable:
            return {"bearer_token_env_var": bearer_variable}
        return {"env_http_headers": {"X-API-Key": _SHARED_RECOVERY_KEY}}
    variable = bearer_variable or _SHARED_RECOVERY_KEY
    reference = "$" + "{env:" + variable + "}"
    return {
        "headers": {
            ("Authorization" if bearer_variable else "X-API-Key"): (
                "Bearer " + reference if bearer_variable else reference
            )
        }
    }


def test_shared_recovery_stages_exactly_three_full_projections(
    shared_recovery_case, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, baseline, stage, home, before, args = shared_recovery_case
    assert setup_mcp.main(args) == 0
    assert {
        p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()
    } == {relative for relative, _, _ in _SHARED_RECOVERY_SURFACES}
    assert not (stage / ".qodo").exists()
    for relative, key, client in _SHARED_RECOVERY_SURFACES:
        source = json.loads(before[baseline / relative])
        raw = (stage / relative).read_text(encoding="utf-8")
        expected = {
            **source,
            key: {
                **source[key],
                **{
                    name: {
                        "type": "http",
                        "url": f"http://127.0.0.1:{port}/mcp",
                        **_SHARED_RECOVERY_POLICY,
                        **_shared_recovery_auth(name, client),
                    }
                    for name, port in _SHARED_RECOVERY_ROUTES.items()
                },
            },
        }
        assert json.loads(raw) == expected
        assert "literal-fixture-" not in raw
        assert "fixture-selected-stale-config" not in raw
    assert "literal-fixture-" not in capsys.readouterr().out
    assert setup_mcp.main([*args, "--check-local"]) == 0
    assert {p: p.read_bytes() for p in before} == before
    assert {
        p
        for root in (workspace, baseline, home)
        for p in root.rglob("*")
        if p.is_file()
    } == set(before)


@pytest.mark.parametrize(
    "drift", ["literal-auth", "url", "policy-type", "unrelated-server", "top-level"]
)
def test_shared_recovery_checks_typed_full_projection_without_writes(
    shared_recovery_case, capsys: pytest.CaptureFixture[str], drift: str
) -> None:
    _, _, stage, _, before, args = shared_recovery_case
    assert setup_mcp.main(args) == 0
    target = stage / ".vscode/mcp.json"
    payload = json.loads(target.read_bytes())
    target.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    assert setup_mcp.main([*args, "--check-local"]) == 0
    if drift == "literal-auth":
        payload["servers"]["context7"]["headers"]["Authorization"] = (
            "Bearer literal-fixture"
        )
    elif drift == "url":
        payload["servers"]["fetch"]["url"] = "http://127.0.0.1:9999/mcp"
    elif drift == "policy-type":
        payload["servers"]["filesystem"]["enabled"] = 0
    elif drift == "unrelated-server":
        payload["servers"]["custom-local"]["args"] = ["--changed"]
    else:
        payload["editor-preferences"]["theme"] = "changed"
    target.write_text(json.dumps(payload), encoding="utf-8")
    stage_before = {p: p.read_bytes() for p in stage.rglob("*") if p.is_file()}
    capsys.readouterr()
    assert setup_mcp.main([*args, "--check-local"]) == 1
    observed = capsys.readouterr()
    assert ".vscode/mcp.json" in observed.out + observed.err
    assert "literal-fixture" not in observed.out + observed.err
    assert {p: p.read_bytes() for p in stage_before} == stage_before
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize(
    "invalid",
    [
        ("--shared-auth-server", "filesystem"),
        ("--native-pilot-alias", "bioetl_filesystem_pilot"),
        ("--profile", "full"),
        ("--transport-mode", "stdio"),
        ("--persist-local-profile",),
        ("--check",),
    ],
)
def test_shared_recovery_rejects_out_of_scope_cli_before_staging(
    shared_recovery_case, invalid: tuple[str, ...]
) -> None:
    _, _, stage, _, before, args = shared_recovery_case
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main([*args, *invalid])
    assert not stage.exists()
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize(
    "target", ["workspace", "baseline", "occupied", "linked-baseline"]
)
def test_shared_recovery_rejects_unsafe_paths_before_writing(
    shared_recovery_case, tmp_path: Path, target: str
) -> None:
    workspace, baseline, stage, _, before, args = shared_recovery_case
    additional = []
    if target == "workspace":
        additional = ["--root", str(workspace)]
    elif target == "baseline":
        additional = ["--root", str(baseline)]
    elif target == "occupied":
        stage.mkdir()
        occupied = stage / "keep.txt"
        occupied.write_bytes(b"leave unchanged")
        before[occupied] = occupied.read_bytes()
    else:
        path = baseline / ".cursor/mcp.json"
        outside = tmp_path / "out-of-baseline.json"
        outside.write_bytes(path.read_bytes())
        path.unlink()
        try:
            path.hardlink_to(outside)
        except OSError as exc:
            pytest.skip(f"Hardlinks unavailable: {exc}")
        before[outside] = outside.read_bytes()
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main([*args, *additional])
    if target != "occupied":
        assert not stage.exists()
    assert {p: p.read_bytes() for p in before} == before


def test_ordinary_setup_and_check_preserve_explicit_qodo_opt_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: home)
    monkeypatch.delenv("BIOETL_CODEX_ROUTES_FILE", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    qodo = workspace / ".qodo/mcp.json"
    qodo.parent.mkdir(parents=True)
    opt_out = b'{ "mcpServers": {}, "other-settings": "keep exactly" }\n'
    qodo.write_bytes(opt_out)
    roots = ["--root", str(workspace), "--workspace-root", str(workspace)]
    options = [
        *roots,
        "--profile",
        "stable",
        "--transport-mode",
        "shared",
        "--skip-codex",
        "--skip-gemini-settings",
    ]
    assert setup_mcp.main(options) == 0
    assert qodo.read_bytes() == opt_out
    assert setup_mcp.main([*options, "--check-local"]) == 0
    assert qodo.read_bytes() == opt_out
    assert setup_mcp.main([*options, "--qodo-only"]) == 0
    restored = json.loads(qodo.read_bytes())["mcpServers"]
    assert set(restored) == set(setup_mcp.MCP_PROFILE_STABLE)


def test_shared_materializer_preserves_explicit_qodo_opt_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.ops.runtime.mcp import _materialize_shared_http_configs as materialize

    qodo = tmp_path / ".qodo/mcp.json"
    cursor = tmp_path / ".cursor/mcp.json"
    qodo.parent.mkdir()
    cursor.parent.mkdir()
    opt_out = b'{ "mcpServers": {}, "other-settings": "keep exactly" }\n'
    qodo.write_bytes(opt_out)
    monkeypatch.setattr(materialize, "ROOT", tmp_path)
    monkeypatch.setattr(materialize, "TARGETS", (qodo, cursor))
    servers = {"filesystem": {"type": "http", "url": "http://127.0.0.1:8827/mcp"}}
    materialize._write_targets(servers, server_count=len(servers))
    assert qodo.read_bytes() == opt_out
    assert json.loads(cursor.read_bytes()) == {"mcpServers": servers}


@pytest.fixture
def installed_shared_recovery(shared_recovery_case):
    workspace, _, stage, home, _, stage_args = shared_recovery_case
    (workspace / ".devin/config.json").unlink()
    (workspace / ".gemini/settings.json").unlink()
    options = [
        "--root",
        str(workspace),
        "--workspace-root",
        str(workspace),
        "--skip-codex",
        "--skip-gemini-settings",
    ]
    assert setup_mcp.main([*options, "--persist-local-profile"]) == 0
    assert setup_mcp.main(stage_args) == 0
    installed = {}
    for relative, _, _ in _SHARED_RECOVERY_SURFACES:
        target = workspace / relative
        installed[target] = (stage / relative).read_bytes()
        target.write_bytes(installed[target])
    return workspace, home, options, installed


def test_ordinary_setup_checks_and_preserves_installed_shared_recovery(
    installed_shared_recovery,
) -> None:
    _, _, options, installed = installed_shared_recovery

    assert setup_mcp.main([*options, "--check-local"]) == 0
    assert setup_mcp.main(options) == 0
    assert {path: path.read_bytes() for path in installed} == installed
    assert setup_mcp.main([*options, "--check-local"]) == 0


def test_shared_materializer_preserves_installed_recovery_projections(
    installed_shared_recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.ops.runtime.mcp import _materialize_shared_http_configs as materialize

    workspace, _, _, installed = installed_shared_recovery
    portable = workspace / ".mcp.json"
    previous_portable = portable.read_bytes()
    targets = tuple(
        workspace / path.relative_to(materialize.ROOT) for path in materialize.TARGETS
    )
    monkeypatch.setattr(materialize, "ROOT", workspace)
    monkeypatch.setattr(materialize, "TARGETS", targets)

    assert materialize.main() == 0
    assert {path: path.read_bytes() for path in installed} == installed
    assert portable.read_bytes() != previous_portable


@pytest.mark.parametrize("damage", ["wrong-endpoint", "missing-projection"])
def test_damaged_installed_recovery_blocks_writes(
    installed_shared_recovery, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    from scripts.ops.runtime.mcp import _materialize_shared_http_configs as materialize

    workspace, home, options, _ = installed_shared_recovery
    cursor = workspace / ".cursor/mcp.json"
    if damage == "wrong-endpoint":
        payload = json.loads(cursor.read_bytes())
        payload["mcpServers"]["filesystem"]["url"] = "http://127.0.0.1:9999/mcp"
        cursor.write_text(json.dumps(payload), encoding="utf-8")
    else:
        cursor.unlink()

    before = {
        path: path.read_bytes()
        for root in (workspace, home)
        for path in root.rglob("*")
        if path.is_file()
    }
    assert setup_mcp.main([*options, "--check-local"]) == 1
    assert setup_mcp.main(options) == 1

    targets = tuple(
        workspace / path.relative_to(materialize.ROOT) for path in materialize.TARGETS
    )
    monkeypatch.setattr(materialize, "ROOT", workspace)
    monkeypatch.setattr(materialize, "TARGETS", targets)
    with pytest.raises((OSError, ValueError)):
        materialize.main()

    assert {
        path: path.read_bytes()
        for root in (workspace, home)
        for path in root.rglob("*")
        if path.is_file()
    } == before


def test_explicit_stdio_setup_replaces_protected_shared_routes(
    installed_shared_recovery,
) -> None:
    workspace, _, options, _ = installed_shared_recovery
    stdio = [*options, "--transport-mode", "stdio"]

    assert setup_mcp.main([*stdio, "--persist-local-profile"]) == 0
    assert setup_mcp.main([*options, "--check-local"]) == 0
    for relative, key, _ in _SHARED_RECOVERY_SURFACES:
        server = json.loads((workspace / relative).read_bytes())[key]["filesystem"]
        assert "command" in server
        assert "url" not in server
