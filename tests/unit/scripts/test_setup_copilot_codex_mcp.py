# pyright: reportArgumentType=false
# pyright: reportAttributeAccessIssue=false
# pyright: reportCallIssue=false
# pyright: reportIndexIssue=false
# pyright: reportMissingTypeArgument=false
# pyright: reportGeneralTypeIssues=false
# pyright: reportOptionalMemberAccess=false
# pyright: reportOperatorIssue=false
# pyright: reportAbstractUsage=false
# PD5 test mock/fixture surface — product NewTypes/Ports stay strict (#6997+#6998+#6999+#7000).
"""Unit tests for Codex/Copilot MCP workspace setup."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.ai.codex import setup_mcp


pytestmark = pytest.mark.unit

EXPECTED_FULL_PROFILE_SERVERS = {
    "memory",
    "filesystem",
    "fetch",
    "github",
    "docker",
    "context7",
    "ast-grep",
    "mcp-code-interpreter",
    "prometheus",
    "grafana",
    "brave-search",
    "neo4j-cypher",
    "neo4j-memory",
    "mermaid",
    "deja",
    "adr-analysis",
    "mutmut",
    "code-analyzer",
    "github-actions",
    "deepwiki",
    "ref",
}
REMOVED_FULL_PROFILE_SERVERS = {
    "sequential-thinking",
    "pdf",
    "needle",
    "docker-docs",
    "dockerhub",
    "paper-search",
    "openaiDeveloperDocs",
    "sonarqube",
    "chembl",
    "pubchem",
    "pubmed",
    "biomoltechDocs",
    "mintlify",
}


def _assert_github_mcp_policy_env(
    servers: dict[str, dict[str, object]],
    runtime_servers: dict[str, dict[str, object]],
) -> None:
    github_env = {
        "GITHUB_TOOLSETS": setup_mcp.GITHUB_MCP_TOOLSETS,
        "GITHUB_EXCLUDE_TOOLS": setup_mcp.GITHUB_MCP_EXCLUDE_TOOLS,
        "GITHUB_LOCKDOWN_MODE": "true",
    }
    assert servers["github"]["env"] == github_env
    runtime_env = runtime_servers["github"]["env"]
    assert isinstance(runtime_env, dict)
    assert runtime_env["GITHUB_TOOLSETS"] == github_env["GITHUB_TOOLSETS"]
    assert "NPM_CONFIG_CACHE" not in servers["github"]["env"]
    assert "NPM_CONFIG_CACHE" not in runtime_env


def _to_bash_path(path: Path) -> str:
    value = path.as_posix()
    if len(value) >= 3 and value[1] == ":" and value[2] == "/":
        return f"/mnt/{value[0].lower()}{value[2:]}"
    return value


def _assert_gemini_timeouts_match_canonical(
    gemini_settings: dict[str, object], workspace_root: Path
) -> None:
    """Gemini timeout must equal canonical startup_timeout_sec (ms)."""
    canonical = setup_mcp._apply_shared_transport(
        setup_mcp._canonical_servers(workspace_root, profile="full"),
        transport_mode="stdio",
    )
    for name, entry in gemini_settings["mcpServers"].items():
        assert "startup_timeout_sec" not in entry
        expected = canonical[name].get("startup_timeout_sec")
        assert entry.get("timeout") == (None if expected is None else expected * 1000)


def _seed_workspace_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """Create a workspace with managed MCP configs under a fake HOME."""
    workspace_root = tmp_path / "workspace"
    fake_home = tmp_path / "runtime-home"
    workspace_root.mkdir()
    fake_home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)
    assert (
        setup_mcp.main(
            [
                "--root",
                str(workspace_root),
                "--workspace-root",
                str(workspace_root),
                "--profile",
                "shared",
                "--transport-mode",
                "shared",
                "--skip-codex-validation",
                "--skip-gemini-settings",
            ]
        )
        == 0
    )
    return workspace_root, fake_home


def test_core_profile_omits_high_privilege_servers_from_local_projections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--profile core must shrink local IDE projections but keep tracked full inventory."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()
    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--persist-local-profile",
            "--skip-gemini-settings",
            "--profile",
            "core",
        ]
    )
    assert exit_code == 0

    tracked = json.loads((output_root / ".mcp.json").read_text(encoding="utf-8"))
    cursor = json.loads(
        (output_root / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    )
    profile_state = json.loads(
        (output_root / ".codex" / "mcp-profile.json").read_text(encoding="utf-8")
    )
    assert profile_state == {"profile": "core", "transport_mode": "shared"}
    vscode = json.loads(
        (output_root / ".vscode" / "mcp.json").read_text(encoding="utf-8")
    )
    tracked_names = set(tracked["mcpServers"])
    cursor_names = set(cursor["mcpServers"])
    vscode_names = set(vscode["servers"])

    assert "docker" in tracked_names
    assert "neo4j-memory" in tracked_names
    assert "docker" not in cursor_names
    assert "neo4j-memory" not in cursor_names
    assert "docker" not in vscode_names
    assert "memory" in cursor_names
    assert "github" in cursor_names
    assert not (tracked_names & setup_mcp.REMOVED_MCP_SERVER_NAMES)
    assert not (cursor_names & setup_mcp.REMOVED_MCP_SERVER_NAMES)


def test_shared_transport_mode_rewrites_local_projections_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--transport-mode shared emits localhost HTTP for catalog servers on local IDE only."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--skip-gemini-settings",
            "--profile",
            "shared",
            "--transport-mode",
            "shared",
        ]
    )
    assert exit_code == 0

    tracked = json.loads((output_root / ".mcp.json").read_text(encoding="utf-8"))
    cursor = json.loads(
        (output_root / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    )
    # Portable SSOT stays stdio wrappers for thrash servers.
    assert "command" in tracked["mcpServers"]["adr-analysis"]
    assert tracked["mcpServers"]["adr-analysis"].get("type") != "http"
    # Local projection uses shared HTTP URL.
    adr = cursor["mcpServers"]["adr-analysis"]
    assert adr["type"] == "http"
    assert adr["url"] == setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["adr-analysis"]
    assert adr["url"].startswith(setup_mcp.APPROVED_LOCAL_MCP_BASE_URL_PREFIXES)
    assert "brave-search" in cursor["mcpServers"]
    assert cursor["mcpServers"]["brave-search"]["type"] == "http"
    # Docker thrash leaders on the shared plane (single container per image).
    for thrash in ("grafana", "prometheus", "brave-search"):
        assert thrash in cursor["mcpServers"]
        assert thrash in setup_mcp.MCP_SHARED_SERVER_ENDPOINTS
        entry = cursor["mcpServers"][thrash]
        assert entry["type"] == "http"
        assert entry["url"] == setup_mcp.MCP_SHARED_SERVER_ENDPOINTS[thrash]
        assert "command" not in entry
    # Stateful servers use the same singleton plane with an explicit state model.
    assert cursor["mcpServers"]["memory"]["type"] == "http"
    assert cursor["mcpServers"]["filesystem"]["type"] == "http"


def test_local_http_server_rejects_non_localhost_url() -> None:
    with pytest.raises(ValueError, match="localhost prefixes"):
        setup_mcp._local_http_server("https://evil.example/mcp")


def test_tracked_json_compat_projection_is_muse_parseable() -> None:
    """Tracked trio keeps only the Agent Plugins entry vocabulary Muse loads.

    Muse Code fails the whole project file closed (``MCP configuration error
    ...; MCP is disabled for this runtime``) when an entry carries a field
    outside its bundled schema, so Codex-only ``mode``,
    ``startup_timeout_sec``, and ``env_http_headers`` must not reach the trio.
    """
    canonical = {
        "memory": {
            "command": "bash",
            "args": ["x.sh"],
            "startup_timeout_sec": 120,
            "mode": "required",
        },
        "ref": {
            "type": "http",
            "url": "https://api.ref.tools/mcp",
            "env_http_headers": {"x-ref-api-key": "REF_TOOL_API_KEY"},
            "startup_timeout_sec": 120,
            "mode": "optional",
        },
    }
    projected = setup_mcp._apply_tracked_json_compat(canonical)
    # Input is not mutated; stdio entries keep their shape minus Codex fields.
    assert canonical["memory"] == {
        "command": "bash",
        "args": ["x.sh"],
        "startup_timeout_sec": 120,
        "mode": "required",
    }
    assert projected["memory"] == {"command": "bash", "args": ["x.sh"]}
    # Remote entries move to the Muse transport name; Codex-only header names
    # are dropped (the TOML writer and sibling projections still translate
    # them from the canonical inventory per consumer).
    assert projected["ref"] == {
        "type": "streamable-http",
        "url": "https://api.ref.tools/mcp",
    }


def test_shared_endpoints_sync_with_catalog() -> None:
    """MCP_SHARED_SERVER_ENDPOINTS must match shared-servers.json ports/paths."""
    catalog_path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "ops"
        / "runtime"
        / "mcp"
        / "shared-servers.json"
    )
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    servers = catalog["servers"]
    assert set(servers) == set(setup_mcp.MCP_SHARED_SERVER_ENDPOINTS)
    canonical = set(setup_mcp._canonical_servers(Path.cwd(), profile="full"))
    assert set(servers) == canonical - {"deepwiki", "ref"}
    for name, entry in servers.items():
        path = entry.get("path") or "/mcp"
        expected = f"http://127.0.0.1:{int(entry['port'])}{path}"
        assert setup_mcp.MCP_SHARED_SERVER_ENDPOINTS[name] == expected
    assert servers["docker"]["launch_mode"] == "windows_docker_streaming"
    assert servers["mermaid"]["launch_mode"] == "windows_npx_streaming"
    assert servers["github"]["binary"] == "github-mcp-server"
    assert servers["github"]["toolsets"] == setup_mcp.GITHUB_MCP_TOOLSETS
    assert servers["github-actions"]["daily"] is False


def test_shared_launcher_enforces_singleton_and_loopback() -> None:
    launcher = (
        Path(__file__).resolve().parents[3] / "scripts/ops/runtime/mcp/start-shared.sh"
    ).read_text(encoding="utf-8")
    assert "flock 9" in launcher
    assert (
        'GLOBAL_LOCK_DIR="${XDG_RUNTIME_DIR:-/tmp}/bioetl-mcp-shared-$(id -u)"'
        in launcher
    )
    assert 'exec 9>"$GLOBAL_LOCK_DIR/launcher.lock"' in launcher
    assert 'exec 9>"$PID_DIR/launcher.lock"' not in launcher
    assert 'MCP_CACHE_ROOT="$NATIVE_CACHE_HOME/bioetl-mcp"' in launcher
    assert 'NPM_CACHE="$LOG_DIR/npm-cache"' not in launcher
    assert '"scripts.ops.runtime.mcp.windows_docker_mcp_bridge"' in launcher
    assert '"windows_npx_streaming"' in launcher
    assert '"mermaid-npx"' in launcher
    assert 'child_env["BIOETL_AI_MEMORY_MODE"] = "read-write"' in launcher
    windows_launcher = (
        Path(__file__).resolve().parents[3] / "scripts/ops/runtime/mcp/start-shared.ps1"
    ).read_text(encoding="utf-8")
    assert "$env:BIOETL_AI_MEMORY_MODE = 'read-write'" in windows_launcher
    assert "$env:BIOETL_MCP_SHARED = '1'" in windows_launcher
    assert '"--host",' in launcher
    assert "bind_host" in launcher
    assert "start_new_session=True" in launcher
    assert '"unmanaged_ready"' in launcher
    assert "readiness_timeout_sec" in launcher


def test_docker_mcp_wrappers_do_not_embed_secret_values_in_argv() -> None:
    wrapper_dir = Path(__file__).resolve().parents[3] / "scripts" / "ai" / "mcp"
    sources = {
        name: (wrapper_dir / name).read_text(encoding="utf-8")
        for name in (
            "mcp_brave_search_wrapper.sh",
            "mcp_brave_search_wrapper.ps1",
            "mcp_grafana_wrapper.sh",
            "mcp_grafana_wrapper.ps1",
        )
    }

    assert (
        '-e "BRAVE_API_KEY=${BRAVE_API_KEY}"'
        not in sources["mcp_brave_search_wrapper.sh"]
    )
    assert (
        '"BRAVE_API_KEY=$($env:BRAVE_API_KEY)"'
        not in sources["mcp_brave_search_wrapper.ps1"]
    )
    for source in sources.values():
        assert "GRAFANA_SERVICE_ACCOUNT_TOKEN=" not in source
        assert '"GRAFANA_PASSWORD=${grafana_password}"' not in source
        assert '"GRAFANA_PASSWORD=$($env:GRAFANA_PASSWORD)"' not in source

    assert "-e BRAVE_API_KEY" in sources["mcp_brave_search_wrapper.sh"]
    assert '"BRAVE_API_KEY"' in sources["mcp_brave_search_wrapper.ps1"]
    assert (
        "docker_args+=(-e GRAFANA_SERVICE_ACCOUNT_TOKEN)"
        in sources["mcp_grafana_wrapper.sh"]
    )
    assert "docker_args+=(-e GRAFANA_PASSWORD)" in sources["mcp_grafana_wrapper.sh"]
    assert (
        '@("-e", "GRAFANA_SERVICE_ACCOUNT_TOKEN")' in sources["mcp_grafana_wrapper.ps1"]
    )
    assert '@("-e", "GRAFANA_PASSWORD")' in sources["mcp_grafana_wrapper.ps1"]


def test_shared_materializer_uses_client_specific_payload_shapes() -> None:
    from scripts.ops.runtime.mcp import _materialize_shared_http_configs as materialize

    servers = {
        "example": {
            "type": "http",
            "url": "http://127.0.0.1:8899/mcp",
        }
    }

    vscode = materialize._payload_for_target(
        Path("/workspace/.vscode/mcp.json"), servers
    )
    cursor = materialize._payload_for_target(
        Path("/workspace/.cursor/mcp.json"), servers
    )

    assert vscode == {"servers": servers}
    assert cursor == {"mcpServers": servers}


def test_default_local_transport_is_shared_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Daily default: stable profile + shared HTTP for catalog servers in profile."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()

    assert setup_mcp.DEFAULT_LOCAL_TRANSPORT_MODE == "shared"
    assert setup_mcp.DEFAULT_LOCAL_PROFILE == "stable"
    assert "deepwiki" not in setup_mcp.MCP_PROFILE_STABLE
    assert "deepwiki" in setup_mcp.MCP_PROFILE_SHARED
    assert "ref" in setup_mcp.MCP_PROFILE_STABLE
    assert "github-actions" not in setup_mcp.MCP_PROFILE_STABLE
    assert "github-actions" in setup_mcp.MCP_PROFILE_OPS
    assert "github-actions" in setup_mcp.MCP_PROFILE_SHARED

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--skip-gemini-settings",
            # omit --profile / --transport-mode → daily least-privilege defaults
        ]
    )
    assert exit_code == 0
    cursor = json.loads(
        (output_root / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    )
    adr = cursor["mcpServers"]["adr-analysis"]
    assert adr["type"] == "http"
    assert adr["url"] == setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["adr-analysis"]
    # Explicit stdio still available for single-client fallback.
    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--skip-gemini-settings",
            "--profile",
            "shared",
            "--transport-mode",
            "stdio",
        ]
    )
    assert exit_code == 0
    cursor = json.loads(
        (output_root / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    )
    adr = cursor["mcpServers"]["adr-analysis"]
    assert "command" in adr
    assert adr.get("type") != "http"


def test_codex_http_servers_have_no_env_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex rejects env on streamable_http — never emit [mcp_servers.X.env] for HTTP."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()

    exit_code = setup_mcp.main(
        [
            "--root",
            str(workspace_root),
            "--workspace-root",
            str(workspace_root),
            "--profile",
            "shared",
            "--transport-mode",
            "shared",
            "--skip-codex-validation",
            "--skip-gemini-settings",
        ]
    )
    assert exit_code == 0
    toml = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    for name in setup_mcp.MCP_SHARED_SERVER_ENDPOINTS:
        if f"[mcp_servers.{name}]" not in toml:
            continue
        assert f"[mcp_servers.{name}.env]" not in toml, name
        assert f'url = "{setup_mcp.MCP_SHARED_SERVER_ENDPOINTS[name]}"' in toml


def test_hybrid_transport_mode_rewrites_catalog_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--skip-gemini-settings",
            "--profile",
            "shared",
            "--transport-mode",
            "hybrid",
        ]
    )
    assert exit_code == 0
    cursor = json.loads(
        (output_root / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    )
    assert cursor["mcpServers"]["adr-analysis"]["type"] == "http"
    assert cursor["mcpServers"]["memory"]["type"] == "http"


def test_main_uses_workspace_root_for_generated_server_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generated server paths should follow the requested workspace root."""
    # Isolate host XDG cache so the fallback scenario stays deterministic (#6417).
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
            "--profile",
            "full",
            # Path assertions compare portable stdio inventory across projections.
            "--transport-mode",
            "stdio",
        ]
    )
    assert exit_code == 0

    payload = json.loads((output_root / ".mcp.json").read_text(encoding="utf-8"))
    qodo_payload = json.loads(
        (output_root / ".qodo" / "mcp.json").read_text(encoding="utf-8")
    )
    codex_settings = json.loads(
        (output_root / ".codex" / "settings.json").read_text(encoding="utf-8")
    )
    devin_config = json.loads(
        (output_root / ".devin" / "config.json").read_text(encoding="utf-8")
    )
    devin_mcp = json.loads(
        (output_root / ".devin" / "mcp_config.json").read_text(encoding="utf-8")
    )
    gemini_settings = json.loads(
        (output_root / ".gemini" / "settings.json").read_text(encoding="utf-8")
    )
    zed_payload = json.loads(
        (output_root / ".zed" / "mcp.json").read_text(encoding="utf-8")
    )
    servers = payload["mcpServers"]
    # Tracked portable inventory is always POSIX (bash + .sh) for cross-OS SSOT.
    portable_wrapper_suffix = ".sh"
    host_wrapper_suffix = ".ps1" if os.name == "nt" else ".sh"
    runtime_servers = codex_settings["mcpServers"]
    devin_servers = devin_mcp["mcpServers"]
    assert set(servers) == EXPECTED_FULL_PROFILE_SERVERS
    assert set(devin_servers) == set(servers)
    assert devin_mcp == setup_mcp._render_devin_mcp_payload(workspace_root)
    assert set(devin_config) <= {
        "version",
        "permissions",
        "read_config_from",
        "hooks",
    }
    assert devin_config["permissions"]["ask"] == [
        "Read(**/.env*)",
        "Write(**/.env*)",
    ]
    # Portable tracked inventory (root/.mcp.json, .zed) stays POSIX/bash.
    # Local IDE projections (qodo) use host-native wrappers on this machine.
    assert zed_payload["mcpServers"] == servers
    assert set(qodo_payload["mcpServers"]) == set(servers)
    assert qodo_payload["mcpServers"]["filesystem"]["command"] in {"bash", "powershell"}
    if os.name == "nt":
        assert qodo_payload["mcpServers"]["filesystem"]["command"] == "powershell"
        assert qodo_payload["mcpServers"]["filesystem"]["args"][0].endswith(".ps1")
    else:
        assert qodo_payload["mcpServers"]["filesystem"]["command"] == "bash"
        assert qodo_payload["mcpServers"]["filesystem"]["args"][0].endswith(".sh")
    assert not REMOVED_FULL_PROFILE_SERVERS.intersection(servers)
    assert not REMOVED_FULL_PROFILE_SERVERS.intersection(gemini_settings["mcpServers"])
    # Tracked .mcp.json drops Codex-only startup_timeout_sec by design;
    # correlate the Gemini timeout against the canonical inventory.
    _assert_gemini_timeouts_match_canonical(gemini_settings, workspace_root)
    assert gemini_settings["mcpServers"]["ref"]["headers"] == {
        "x-ref-api-key": "$REF_TOOL_API_KEY"
    }
    assert "env_http_headers" not in gemini_settings["mcpServers"]["ref"]
    assert servers["filesystem"]["args"][0] == (
        f"scripts/ai/mcp/mcp_filesystem_wrapper{portable_wrapper_suffix}"
    )
    assert servers["filesystem"]["command"] == "bash"
    assert (
        devin_servers["filesystem"]["url"]
        == (setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["filesystem"])
    )
    assert runtime_servers["filesystem"]["args"][0] == str(
        (
            workspace_root
            / f"scripts/ai/mcp/mcp_filesystem_wrapper{host_wrapper_suffix}"
        ).resolve()
    )
    assert servers["memory"]["args"][0].endswith("mcp_memory_wrapper.sh")
    assert (
        servers["memory"]["env"]["MEMORY_SEED_PATH"]
        == "docs/00-project/ai/memory/mcp-memory.json"
    )
    assert runtime_servers["memory"]["env"]["MEMORY_SEED_PATH"] == str(
        (workspace_root / "docs/00-project/ai/memory/mcp-memory.json").resolve()
    )
    assert servers["fetch"]["args"][0] == (
        f"scripts/ai/mcp/mcp_fetch_wrapper{portable_wrapper_suffix}"
    )
    assert runtime_servers["fetch"]["args"][0] == str(
        (
            workspace_root / f"scripts/ai/mcp/mcp_fetch_wrapper{host_wrapper_suffix}"
        ).resolve()
    )
    assert servers["fetch"]["env"] == {
        "UV_CACHE_DIR": ".cache/uv-cache",
        "UV_TOOL_DIR": ".cache/uv-tools",
        "NPM_CONFIG_CACHE": ".cache/npm-cache",
    }
    runtime_cache_root = Path.home() / ".cache/bioetl-mcp"
    assert runtime_servers["fetch"]["env"] == {
        "UV_CACHE_DIR": str(runtime_cache_root / "uv-cache"),
        "UV_TOOL_DIR": str(runtime_cache_root / "uv-tools"),
        "NPM_CONFIG_CACHE": str(runtime_cache_root / "npm-cache"),
    }
    assert runtime_servers["context7"]["env"]["NPM_CONFIG_CACHE"] == str(
        runtime_cache_root / "npm-cache"
    )
    assert servers["github"]["args"][0] == (
        f"scripts/ai/mcp/github-mcp-wrapper{portable_wrapper_suffix}"
    )
    assert runtime_servers["github"]["args"][0] == str(
        (
            workspace_root / f"scripts/ai/mcp/github-mcp-wrapper{host_wrapper_suffix}"
        ).resolve()
    )
    _assert_github_mcp_policy_env(servers, runtime_servers)
    assert servers["docker"]["args"][0] == (
        f"scripts/ai/mcp/mcp_docker_wrapper{portable_wrapper_suffix}"
    )
    assert servers["context7"]["args"][0] == (
        f"scripts/ai/mcp/mcp_context7_wrapper{portable_wrapper_suffix}"
    )
    assert servers["grafana"]["args"][0] == (
        f"scripts/ai/mcp/mcp_grafana_wrapper{portable_wrapper_suffix}"
    )
    assert servers["mermaid"]["args"][0] == (
        f"scripts/ai/mcp/mcp_mermaid_wrapper{portable_wrapper_suffix}"
    )
    assert runtime_servers["mermaid"]["args"][0] == str(
        (
            workspace_root / f"scripts/ai/mcp/mcp_mermaid_wrapper{host_wrapper_suffix}"
        ).resolve()
    )
    for server_name, wrapper_stem in {
        "deja": "mcp_deja_wrapper",
        "adr-analysis": "mcp_adr_analysis_wrapper",
        "mutmut": "mcp_mutmut_wrapper",
        "code-analyzer": "mcp_code_analyzer_wrapper",
        "github-actions": "mcp_github_actions_wrapper",
    }.items():
        assert servers[server_name]["args"][0] == (
            f"scripts/ai/mcp/{wrapper_stem}{portable_wrapper_suffix}"
        )
        assert runtime_servers[server_name]["args"][0] == str(
            (
                workspace_root / f"scripts/ai/mcp/{wrapper_stem}{host_wrapper_suffix}"
            ).resolve()
        )
    assert servers["deja"]["env"]["NPM_CONFIG_CACHE"] == ".cache/npm-cache"
    assert servers["adr-analysis"]["env"] == {
        "PROJECT_PATH": ".",
        "ADR_PATH": "docs/02-architecture/decisions",
    }
    assert runtime_servers["adr-analysis"]["env"] == {
        "PROJECT_PATH": str(workspace_root.resolve()),
        "ADR_PATH": str((workspace_root / "docs/02-architecture/decisions").resolve()),
        "NPM_CONFIG_CACHE": str(runtime_cache_root / "npm-cache"),
    }
    assert servers["mutmut"]["env"]["MUTMUT_PROJECT_PATH"] == "."
    assert servers["code-analyzer"]["env"]["PROJECT_PATH"] == "."
    assert servers["deepwiki"]["url"] == "https://mcp.deepwiki.com/mcp"
    assert servers["deepwiki"]["type"] == "streamable-http"
    assert servers["ref"]["type"] == "streamable-http"
    assert servers["ref"]["url"] == "https://api.ref.tools/mcp"
    # Tracked portable JSON must stay Muse-parseable: Codex-only fields
    # (mode, startup_timeout_sec, env_http_headers) are stripped by
    # _apply_tracked_json_compat, otherwise Muse fails the whole file
    # closed ("MCP configuration error ...; MCP is disabled").
    assert servers
    for server_name, server in servers.items():
        assert "mode" not in server, server_name
    assert zed_payload["mcpServers"] == servers
    assert (
        gemini_settings["mcpServers"]["ref"]["httpUrl"] == "https://api.ref.tools/mcp"
    )


def test_main_recreates_empty_workspace_json_configs(tmp_path: Path) -> None:
    """Empty local runtime config files should be treated as missing and rewritten."""
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    workspace_root.mkdir()
    (output_root / ".codex").mkdir(parents=True)
    (output_root / ".devin").mkdir(parents=True)
    (output_root / ".gemini").mkdir(parents=True)
    (output_root / ".codex" / "settings.json").write_text("", encoding="utf-8")
    (output_root / ".devin" / "config.json").write_text("", encoding="utf-8")
    (output_root / ".gemini" / "settings.json").write_text("", encoding="utf-8")

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex",
            "--skip-codex-config",
        ]
    )

    assert exit_code == 0
    shared_fs_url = setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["filesystem"]
    assert (
        json.loads(
            (output_root / ".codex" / "settings.json").read_text(encoding="utf-8")
        )["mcpServers"]["filesystem"]["url"]
        == shared_fs_url
    )
    assert (
        json.loads(
            (output_root / ".devin" / "mcp_config.json").read_text(encoding="utf-8")
        )["mcpServers"]["filesystem"]["url"]
        == shared_fs_url
    )
    assert (
        json.loads(
            (output_root / ".gemini" / "settings.json").read_text(encoding="utf-8")
        )["mcpServers"]["filesystem"]["httpUrl"]
        == shared_fs_url
    )


def test_devin_projection_is_portable_across_workspace_roots(
    tmp_path: Path,
) -> None:
    """Tracked Devin MCP data should be stable and preserve Devin-owned settings."""
    generated: list[tuple[dict[str, object], dict[str, object]]] = []
    for name in ("first-clone", "second-clone"):
        workspace_root = tmp_path / name / "workspace"
        output_root = tmp_path / name / "output"
        workspace_root.mkdir(parents=True)
        devin_path = output_root / ".devin" / "config.json"
        devin_path.parent.mkdir(parents=True)
        devin_path.write_text(
            json.dumps(
                {
                    "version": 2,
                    "permissions": {"ask": ["Exec(custom)"]},
                    "hooks": {"PreToolUse": []},
                    "devin": {"org_id": "org-test"},
                    "shell": {"setup_complete": True},
                    "theme_mode": "light",
                    "mcpServers": {"stale": {"command": "old"}},
                }
            ),
            encoding="utf-8",
        )

        assert (
            setup_mcp.main(
                [
                    "--root",
                    str(output_root),
                    "--workspace-root",
                    str(workspace_root),
                    "--skip-codex",
                    "--skip-codex-config",
                    "--skip-gemini-settings",
                ]
            )
            == 0
        )
        generated.append(
            (
                json.loads(devin_path.read_text(encoding="utf-8")),
                json.loads(
                    (output_root / ".devin" / "mcp_config.json").read_text(
                        encoding="utf-8"
                    )
                ),
            )
        )

    assert generated[0] == generated[1]
    settings, mcp = generated[0]
    assert settings["version"] == 2
    assert settings["hooks"] == {"PreToolUse": []}
    assert settings["permissions"]["ask"] == [
        "Exec(custom)",
        "Read(**/.env*)",
        "Write(**/.env*)",
    ]
    assert not ({"devin", "shell", "theme_mode", "mcpServers"} & set(settings))
    assert (
        mcp["mcpServers"]["filesystem"]["url"]
        == (setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["filesystem"])
    )


def test_skip_codex_validation_still_updates_codex_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Launcher setup should update Codex config without running slow CLI validation."""
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "output-root"
    fake_home = tmp_path / "home"
    workspace_root.mkdir()
    fake_home.mkdir()
    codex_dir = fake_home / ".codex"
    codex_dir.mkdir()
    codex_config = codex_dir / "config.toml"
    codex_config.write_text(
        """
[mcp_servers.pycharm]
url = "http://127.0.0.1:64342/sse"

[mcp_servers.biomoltechDocs]
url = "https://retired.invalid/mcp"

[mcp_servers.mintlify]
url = "https://retired.invalid/mcp"
""".lstrip(),
        encoding="utf-8",
    )

    def fail_validation(_workspace_root: Path) -> None:
        raise AssertionError("Codex CLI validation should have been skipped")

    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)
    monkeypatch.setattr(setup_mcp, "_run_codex_validation", fail_validation)

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--skip-codex-validation",
            "--skip-gemini-settings",
        ]
    )

    assert exit_code == 0
    rendered = codex_config.read_text(encoding="utf-8")
    assert "[mcp_servers.pycharm]" in rendered
    assert "[mcp_servers.biomoltechDocs]" not in rendered
    assert "[mcp_servers.mintlify]" not in rendered
    assert "[mcp_servers.filesystem]" in rendered
    assert "[mcp_servers.memory]" in rendered
    assert "[mcp_servers.ref]" in rendered
    assert 'url = "https://api.ref.tools/mcp"' in rendered
    assert 'env_http_headers = { x-ref-api-key = "REF_TOOL_API_KEY" }' in rendered
    assert "?apiKey=" not in rendered
    # Filesystem is routed through a host wrapper that resolves REPO_ROOT at runtime.
    assert "filesystem" in rendered


def test_codex_only_updates_user_managed_block_without_workspace_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_root = tmp_path / "workspace-root"
    output_root = tmp_path / "must-not-exist"
    fake_home = tmp_path / "home"
    workspace_root.mkdir()
    codex_dir = fake_home / ".codex"
    codex_dir.mkdir(parents=True)
    codex_config = codex_dir / "config.toml"
    codex_config.write_text(
        'model = "keep-me"\n\n'
        "[mcp_servers.deepwiki]\n"
        'url = "https://mcp.deepwiki.com/mcp"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)

    exit_code = setup_mcp.main(
        [
            "--root",
            str(output_root),
            "--workspace-root",
            str(workspace_root),
            "--codex-only",
            "--profile",
            "stable",
            "--transport-mode",
            "shared",
            "--skip-codex-validation",
        ]
    )

    assert exit_code == 0
    rendered = codex_config.read_text(encoding="utf-8")
    assert 'model = "keep-me"' in rendered
    assert "[mcp_servers.deepwiki]" not in rendered
    assert "[mcp_servers.ref]" in rendered
    assert "[mcp_servers.filesystem]" in rendered
    assert not output_root.exists()
    if sys.platform != "win32":
        assert stat.S_IMODE(codex_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(codex_config.stat().st_mode) == 0o600


def test_setup_mcp_check_mode_is_read_only_and_detects_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--check`` compares portable projections without writing files."""
    workspace_root, _fake_home = _seed_workspace_mcp(tmp_path, monkeypatch)
    check_args = [
        "--root",
        str(workspace_root),
        "--workspace-root",
        str(workspace_root),
        "--check",
        "--skip-codex",
        "--skip-gemini-settings",
    ]
    before = {
        path: path.read_text(encoding="utf-8")
        for path in (
            workspace_root / ".mcp.json",
            workspace_root / "scripts" / "ai" / ".mcp.json",
            workspace_root / ".zed" / "mcp.json",
        )
        if path.is_file()
    }
    assert setup_mcp.main(check_args) == 0
    after = {path: path.read_text(encoding="utf-8") for path in before}
    assert after == before

    drifted = workspace_root / ".mcp.json"
    payload = json.loads(drifted.read_text(encoding="utf-8"))
    payload["mcpServers"]["filesystem"]["args"][0] = "unexpected-wrapper"
    drifted.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    assert setup_mcp.main(check_args) == 1


def test_local_check_enforces_persisted_stable_shared_across_surfaces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local parity is exact while tracked full inventory and custom Gemini survive."""
    workspace_root = tmp_path / "workspace"
    fake_home = tmp_path / "home"
    workspace_root.mkdir()
    fake_home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)
    monkeypatch.setenv("REF_TOOL_API_KEY", "example-secret-must-not-render")
    gemini_path = workspace_root / ".gemini" / "settings.json"
    gemini_path.parent.mkdir(parents=True)
    gemini_path.write_text(
        json.dumps(
            {
                "theme": "keep-me",
                "mcpServers": {"custom-local": {"command": "custom-mcp", "args": []}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    generate_args = [
        "--root",
        str(workspace_root),
        "--workspace-root",
        str(workspace_root),
        "--profile",
        "stable",
        "--transport-mode",
        "shared",
        "--persist-local-profile",
        "--skip-codex",
    ]
    assert setup_mcp.main(generate_args) == 0

    check_args = [
        "--root",
        str(workspace_root),
        "--workspace-root",
        str(workspace_root),
        "--check-local",
    ]
    before = {
        path: path.read_text(encoding="utf-8")
        for path in (
            workspace_root / ".codex" / "settings.json",
            workspace_root / ".vscode" / "mcp.json",
            workspace_root / ".cursor" / "mcp.json",
            workspace_root / ".qodo" / "mcp.json",
            gemini_path,
        )
    }
    assert setup_mcp.main(check_args) == 0
    assert {path: path.read_text(encoding="utf-8") for path in before} == before

    local_payloads = (
        json.loads((workspace_root / ".codex/settings.json").read_text())["mcpServers"],
        json.loads((workspace_root / ".vscode/mcp.json").read_text())["servers"],
        json.loads((workspace_root / ".cursor/mcp.json").read_text())["mcpServers"],
        json.loads((workspace_root / ".qodo/mcp.json").read_text())["mcpServers"],
    )
    assert all(
        set(payload) == set(setup_mcp.MCP_PROFILE_STABLE) for payload in local_payloads
    )
    tracked = json.loads((workspace_root / ".mcp.json").read_text())["mcpServers"]
    devin = json.loads((workspace_root / ".devin/mcp_config.json").read_text())[
        "mcpServers"
    ]
    assert set(tracked) == EXPECTED_FULL_PROFILE_SERVERS
    assert set(devin) == EXPECTED_FULL_PROFILE_SERVERS
    gemini = json.loads(gemini_path.read_text(encoding="utf-8"))
    assert gemini["theme"] == "keep-me"
    assert "custom-local" in gemini["mcpServers"]
    assert "example-secret-must-not-render" not in "\n".join(before.values())


def test_protected_shared_staging_and_exact_local_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    home = tmp_path / "home"
    workspace.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: home)
    monkeypatch.delenv("BIOETL_CODEX_ROUTES_FILE", raising=False)
    monkeypatch.setenv(setup_mcp.SHARED_API_KEY_ENV_VAR, "fixture-no-render")
    projection_args = [
        "--workspace-root",
        str(workspace),
        "--profile",
        "stable",
        "--transport-mode",
        "shared",
    ]
    assert (
        setup_mcp.main(["--root", str(workspace), "--skip-codex", *projection_args])
        == 0
    )
    originals = {path: path.read_bytes() for path in workspace.rglob("*.json")}
    stage_args = ["--root", str(stage), *projection_args]
    auth_args = ["--shared-auth-server", "filesystem"]
    assert setup_mcp.main([*stage_args, *auth_args]) == 0

    projections = (
        (
            ".codex/settings.json",
            "mcpServers",
            "env_http_headers",
            "BIOETL_MCP_SHARED_API_KEY",
        ),
        (".vscode/mcp.json", "servers", "headers", "${env:BIOETL_MCP_SHARED_API_KEY}"),
        (
            ".cursor/mcp.json",
            "mcpServers",
            "headers",
            "${env:BIOETL_MCP_SHARED_API_KEY}",
        ),
        (".qodo/mcp.json", "mcpServers", "headers", "${BIOETL_MCP_SHARED_API_KEY}"),
    )
    assert {path.relative_to(stage).as_posix() for path in stage.rglob("*.json")} == {
        relative for relative, _, _, _ in projections
    }
    assert {path: path.read_bytes() for path in workspace.rglob("*.json")} == originals
    assert not home.exists()
    for relative, key, field, reference in projections:
        raw = (stage / relative).read_text(encoding="utf-8")
        assert "fixture-no-render" not in raw
        candidate = json.loads(raw)[key]
        original = json.loads(originals[workspace / relative])[key]
        assert candidate["filesystem"].pop(field) == {"X-API-Key": reference}
        assert candidate == original

    assert setup_mcp.main([*stage_args, *auth_args, "--check-local"]) == 0
    assert setup_mcp.main([*stage_args, "--check-local"]) == 1
    assert setup_mcp.main(["--root", str(workspace), *projection_args, "--check"]) == 0

    qodo_path = stage / ".qodo/mcp.json"
    qodo = json.loads(qodo_path.read_text(encoding="utf-8"))
    qodo_path.write_text(json.dumps(qodo, sort_keys=True), encoding="utf-8")
    assert setup_mcp.main([*stage_args, *auth_args, "--check-local"]) == 0

    qodo_path.write_text(json.dumps({**qodo, "unmanaged": True}), encoding="utf-8")
    capsys.readouterr()
    assert setup_mcp.main([*stage_args, *auth_args, "--check-local"]) == 1
    drift = capsys.readouterr().out
    assert ".qodo/mcp.json; top_level_drift" in drift
    assert "new or empty --root" in drift
    assert (
        "--shared-auth-server, --native-pilot-alias (if supplied), --profile" in drift
    )
    assert "--transport-mode. Then re-run --check-local" in drift

    ordinary_qodo_path = workspace / ".qodo/mcp.json"
    ordinary_qodo = json.loads(ordinary_qodo_path.read_text(encoding="utf-8"))
    ordinary_qodo_path.write_text(
        json.dumps({**ordinary_qodo, "unmanaged": True}), encoding="utf-8"
    )
    assert (
        setup_mcp.main(["--root", str(workspace), *projection_args, "--check-local"])
        == 0
    )

    qodo["mcpServers"]["filesystem"].pop("headers")
    qodo_path.write_text(json.dumps(qodo), encoding="utf-8")
    capsys.readouterr()
    assert setup_mcp.main([*stage_args, *auth_args, "--check-local"]) == 1
    assert ".qodo/mcp.json; server_drift=['filesystem']" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("key", "value", "label"),
    [("profile", [], "profile"), ("transport_mode", {}, "transport")],
)
@pytest.mark.parametrize("protected", [False, True])
def test_local_check_reports_invalid_persisted_selection_types(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
    value: list | dict,
    label: str,
    protected: bool,
) -> None:
    state = tmp_path / ".codex" / "mcp-profile.json"
    state.parent.mkdir()
    state.write_text(json.dumps({key: value}), encoding="utf-8")
    auth = ["--shared-auth-server", "filesystem"] if protected else []

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(["--root", str(tmp_path), "--check-local", *auth])

    assert f"Invalid persisted MCP {label}:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ["--shared-auth-server", "ref"],
        ["--shared-auth-server", "docker"],
        ["--shared-auth-server", "memory"],
        ["--shared-auth-server", "filesystem", "--transport-mode", "stdio"],
        ["--shared-auth-server", "filesystem", "--shared-auth-server", "fetch"],
        ["--shared-auth-server", "filesystem", "--check"],
        ["--native-pilot-alias", "bioetl_filesystem_pilot"],
        ["--shared-auth-server", "filesystem", "--native-pilot-alias", "mcp.alias"],
        [
            "--shared-auth-server",
            "filesystem",
            "--native-pilot-alias",
            "first_pilot",
            "--native-pilot-alias",
            "second_pilot",
        ],
    ],
)
def test_protected_shared_staging_rejects_invalid_scope(
    tmp_path: Path, arguments: list[str]
) -> None:
    stage = tmp_path / "stage"
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(["--root", str(stage), *arguments])
    assert not stage.exists()


def test_protected_shared_staging_rejects_workspace_root(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(tmp_path),
                "--workspace-root",
                str(tmp_path),
                "--shared-auth-server",
                "filesystem",
            ]
        )
    assert not any(tmp_path.iterdir())


def test_protected_shared_staging_leaves_occupied_root_untouched(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "occupied-stage"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = tmp_path / "original.json"
    source.write_text('{"keep": true}', encoding="utf-8")
    candidate = stage / ".vscode/mcp.json"
    candidate.parent.mkdir(parents=True)
    candidate.hardlink_to(source)

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(stage),
                "--workspace-root",
                str(workspace),
                "--shared-auth-server",
                "filesystem",
            ]
        )

    assert "requires a new or empty --root" in capsys.readouterr().err
    assert source.read_text(encoding="utf-8") == '{"keep": true}'
    assert candidate.read_bytes() == source.read_bytes()
    assert list(stage.rglob("*.json")) == [candidate]


def test_protected_shared_staging_refuses_symlinked_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "target"
    stage = tmp_path / "stage"
    target.mkdir()
    try:
        stage.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks unavailable: {exc}")

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(["--root", str(stage), "--shared-auth-server", "filesystem"])

    assert "Linked protected projection path" in capsys.readouterr().err
    assert not any(target.iterdir())


@pytest.mark.parametrize("link_type", ["hardlink", "symlink", "parent_symlink"])
def test_protected_local_check_refuses_linked_candidates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], link_type: str
) -> None:
    stage = tmp_path / "stage"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    stage.mkdir()
    args = [
        "--root",
        str(stage),
        "--workspace-root",
        str(workspace),
        "--shared-auth-server",
        "filesystem",
    ]
    assert setup_mcp.main(args) == 0
    candidate = stage / ".vscode/mcp.json"
    original = candidate.read_bytes()
    outside = tmp_path / "other-projection"
    outside.mkdir()
    target = outside / candidate.name
    target.write_bytes(original)
    if link_type == "parent_symlink":
        candidate.unlink()
        candidate.parent.rmdir()
        try:
            candidate.parent.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"Directory symlinks unavailable: {exc}")
    else:
        candidate.unlink()
        if link_type == "hardlink":
            candidate.hardlink_to(target)
        else:
            try:
                candidate.symlink_to(target)
            except OSError as exc:
                pytest.skip(f"File symlinks unavailable: {exc}")

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main([*args, "--check-local"])

    assert "Linked protected projection" in capsys.readouterr().err
    assert target.read_bytes() == original
    assert candidate.read_bytes() == original


@pytest.fixture
def native_pilot_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "workspace"
    git_dir = workspace / ".git"
    git_dir.mkdir(parents=True)
    manifest = tmp_path / "native-routes.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": 1,
                "git_common": str(git_dir),
                "entries": {"filesystem": {"command": "local-owner", "args": []}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("BIOETL_CODEX_ROUTES_FILE", str(manifest))
    return workspace


def test_protected_shared_staging_rejects_native_stdio_binding(
    tmp_path: Path,
    native_pilot_workspace: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stage = tmp_path / "stage"

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(stage),
                "--workspace-root",
                str(native_pilot_workspace),
                "--shared-auth-server",
                "filesystem",
            ]
        )
    assert not stage.exists()
    assert "A native Codex transport binding owns the selected route" in (
        capsys.readouterr().err
    )


def test_protected_shared_staging_preserves_native_binding_with_alias(
    tmp_path: Path,
    native_pilot_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stage = tmp_path / "stage"
    alias = "bioetl_filesystem_pilot"
    home = tmp_path / "codex-home"
    home.mkdir()
    native_config = home / "config.toml"
    native_toml = (
        f"{setup_mcp.MANAGED_BLOCK_BEGIN}\n"
        f'{setup_mcp.CODEX_POLICY_ARCHIVE}{{"schema":1,"servers":'
        '{"docker":{"enabled":false}}}\n'
        "[mcp_servers.filesystem]\n"
        'command = "local-owner"\n'
        "args = []\n"
        "enabled = false\n"
        'enabled_tools = ["read_text_file"]\n'
        'disabled_tools = ["write_file"]\n'
        'tools = { read_text_file = { approval_mode = "prompt" } }\n'
        "startup_timeout_sec = 19\n"
        "tool_timeout_sec = 6\n"
        "[mcp_servers.filesystem.env]\n"
        'UNRELATED_TOKEN = "fixture-native-secret"\n'
        f"{setup_mcp.MANAGED_BLOCK_END}\n"
    )
    native_config.write_text(native_toml, encoding="utf-8")
    original_config = native_config.read_bytes()
    monkeypatch.setenv("CODEX_HOME", str(home))
    ordinary = setup_mcp._codex_runtime_servers(
        native_pilot_workspace, profile="stable", transport_mode="shared"
    )
    policy = {
        "enabled": False,
        "enabled_tools": ["read_text_file"],
        "disabled_tools": ["write_file"],
        "tools": {"read_text_file": {"approval_mode": "prompt"}},
        "startup_timeout_sec": 19,
        "tool_timeout_sec": 6,
    }
    baseline = json.dumps(ordinary)
    monkeypatch.setenv(setup_mcp.SHARED_API_KEY_ENV_VAR, "fixture-do-not-render")
    args = [
        "--root",
        str(stage),
        "--workspace-root",
        str(native_pilot_workspace),
        "--shared-auth-server",
        "filesystem",
        "--native-pilot-alias",
        alias,
    ]

    assert setup_mcp.main(args) == 0
    candidate = stage / ".codex/settings.json"
    raw = candidate.read_text(encoding="utf-8")
    codex = json.loads(raw)["mcpServers"]
    assert codex[alias] == {
        "type": "http",
        "url": setup_mcp.MCP_SHARED_SERVER_ENDPOINTS["filesystem"],
        **policy,
        "env_http_headers": {"X-API-Key": setup_mcp.SHARED_API_KEY_ENV_VAR},
    }
    assert json.dumps({k: v for k, v in codex.items() if k != alias}) == baseline
    assert json.dumps(ordinary) == baseline
    assert "fixture-do-not-render" not in raw
    assert "fixture-native-secret" not in raw and "UNRELATED_TOKEN" not in raw
    assert native_config.read_bytes() == original_config
    assert not (native_pilot_workspace / ".codex").exists()

    for relative, key in (
        (".vscode/mcp.json", "servers"),
        (".cursor/mcp.json", "mcpServers"),
        (".qodo/mcp.json", "mcpServers"),
    ):
        editor = json.loads((stage / relative).read_text(encoding="utf-8"))[key]
        assert alias not in editor
        assert "X-API-Key" in editor["filesystem"]["headers"]

    assert setup_mcp.main([*args, "--check-local"]) == 0
    numeric_alias = {**codex[alias], "enabled": 0}
    candidate.write_text(
        json.dumps({"mcpServers": {**codex, alias: numeric_alias}}), encoding="utf-8"
    )
    capsys.readouterr()
    assert setup_mcp.main([*args, "--check-local"]) == 1
    assert f"server_drift=['{alias}']" in capsys.readouterr().out
    candidate.write_text(raw, encoding="utf-8")
    native_config.write_text(
        native_toml.replace(
            'disabled_tools = ["write_file"]', 'disabled_tools = ["read_text_file"]'
        ),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert setup_mcp.main([*args, "--check-local"]) == 1
    assert f"server_drift=['{alias}']" in capsys.readouterr().out
    native_config.write_bytes(original_config)
    codex[alias].pop("enabled_tools")
    candidate.write_text(json.dumps({"mcpServers": codex}), encoding="utf-8")
    capsys.readouterr()
    assert setup_mcp.main([*args, "--check-local"]) == 1
    assert f"server_drift=['{alias}']" in capsys.readouterr().out


@pytest.mark.parametrize("alias", ["filesystem", "prometheus", "sonarqube"])
def test_native_pilot_alias_rejects_reserved_names(
    tmp_path: Path,
    native_pilot_workspace: Path,
    capsys: pytest.CaptureFixture[str],
    alias: str,
) -> None:
    stage = tmp_path / "stage"
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(stage),
                "--workspace-root",
                str(native_pilot_workspace),
                "--shared-auth-server",
                "filesystem",
                "--native-pilot-alias",
                alias,
            ]
        )
    assert "conflicts with an existing route name" in capsys.readouterr().err
    assert not stage.exists()


@pytest.mark.parametrize(
    ("toml", "error"),
    [
        (
            "[mcp_servers.unrelated]\nenabled = false\n",
            "Cannot verify the active Codex route policy",
        ),
        (
            '[mcp_servers.filesystem]\ncommand = "  "\n',
            "Cannot verify the active Codex route policy",
        ),
        (
            '[mcp_servers.filesystem]\nurl = "https://localhost/mcp"\n',
            "Cannot verify the active Codex route policy",
        ),
        (
            '[mcp_servers.filesystem]\ncommand = "local-owner"\nurl = "https://localhost/mcp"\n',
            "Cannot verify the active Codex route policy",
        ),
        (
            '[mcp_servers.filesystem]\ncommand = "local-owner"\n'
            '[mcp_servers.bioetl_filesystem_pilot]\ncommand = "other-owner"\n',
            "conflicts with an existing route name",
        ),
    ],
)
def test_native_pilot_alias_rejects_unverified_user_config(
    tmp_path: Path,
    native_pilot_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    toml: str,
    error: str,
) -> None:
    stage = tmp_path / "stage"
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text(toml, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(stage),
                "--workspace-root",
                str(native_pilot_workspace),
                "--shared-auth-server",
                "filesystem",
                "--native-pilot-alias",
                "bioetl_filesystem_pilot",
            ]
        )
    assert error in capsys.readouterr().err
    assert not stage.exists()


def test_native_pilot_alias_requires_registered_stdio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stage = tmp_path / "stage"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: tmp_path / "home")
    monkeypatch.delenv("BIOETL_CODEX_ROUTES_FILE", raising=False)
    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(
            [
                "--root",
                str(stage),
                "--workspace-root",
                str(workspace),
                "--shared-auth-server",
                "filesystem",
                "--native-pilot-alias",
                "bioetl_filesystem_pilot",
            ]
        )
    assert "requires a registered native stdio route" in capsys.readouterr().err
    assert not stage.exists()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:8827/mcp?alternate=yes",
        "http://127.0.0.1:8827/mcp?",
        "http://127.0.0.1:8827/mcp#",
        "http://127.0.0.1:08827/mcp",
        "http://user@127.0.0.1:8827/mcp",
    ],
)
def test_protected_shared_staging_rejects_noncanonical_catalog_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    stage = tmp_path / "stage"
    monkeypatch.setitem(
        setup_mcp.MCP_SHARED_SERVER_ENDPOINTS,
        "filesystem",
        endpoint,
    )

    with pytest.raises(SystemExit, match="2"):
        setup_mcp.main(["--root", str(stage), "--shared-auth-server", "filesystem"])
    assert not stage.exists()


def test_local_check_reports_membership_and_transport_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace_root = tmp_path / "workspace"
    fake_home = tmp_path / "home"
    workspace_root.mkdir()
    fake_home.mkdir()
    monkeypatch.setattr(setup_mcp.Path, "home", lambda: fake_home)
    assert (
        setup_mcp.main(
            [
                "--root",
                str(workspace_root),
                "--workspace-root",
                str(workspace_root),
                "--profile",
                "stable",
                "--transport-mode",
                "shared",
                "--persist-local-profile",
                "--skip-codex",
            ]
        )
        == 0
    )
    capsys.readouterr()

    vscode_path = workspace_root / ".vscode/mcp.json"
    vscode = json.loads(vscode_path.read_text(encoding="utf-8"))
    vscode["servers"].pop("ref")
    vscode_path.write_text(json.dumps(vscode, indent=2) + "\n", encoding="utf-8")
    cursor_path = workspace_root / ".cursor/mcp.json"
    cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
    cursor["mcpServers"]["filesystem"] = {"command": "bash", "args": []}
    cursor["mcpServers"]["docker"] = {
        "type": "http",
        "url": "http://127.0.0.1:8817/mcp",
    }
    cursor_path.write_text(json.dumps(cursor, indent=2) + "\n", encoding="utf-8")

    assert (
        setup_mcp.main(
            [
                "--root",
                str(workspace_root),
                "--workspace-root",
                str(workspace_root),
                "--check-local",
            ]
        )
        == 1
    )
    output = capsys.readouterr().out
    assert ".vscode/mcp.json" in output
    assert "missing=['ref']" in output
    assert ".cursor/mcp.json" in output
    assert "extra=['docker']" in output
    assert "transport_drift=['filesystem']" in output
    assert (
        setup_mcp.main(
            [
                "--root",
                str(workspace_root),
                "--workspace-root",
                str(workspace_root),
                "--check",
            ]
        )
        == 0
    )


def test_setup_mcp_reuses_current_config_and_repairs_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pure-Python path: re-running setup is idempotent and repairs drift."""
    workspace_root, fake_home = _seed_workspace_mcp(tmp_path, monkeypatch)
    codex_config = fake_home / ".codex/config.toml"
    workspace_config = workspace_root / ".mcp.json"
    initial_codex_config = codex_config.read_text(encoding="utf-8")
    initial_workspace_config = workspace_config.read_text(encoding="utf-8")

    shared_args = [
        "--root",
        str(workspace_root),
        "--workspace-root",
        str(workspace_root),
        "--profile",
        "shared",
        "--transport-mode",
        "shared",
        "--skip-codex-validation",
        "--skip-gemini-settings",
    ]
    assert setup_mcp.main(shared_args) == 0
    assert codex_config.read_text(encoding="utf-8") == initial_codex_config
    assert workspace_config.read_text(encoding="utf-8") == initial_workspace_config

    drifted = json.loads(workspace_config.read_text(encoding="utf-8"))
    drifted["mcpServers"]["filesystem"]["args"][0] = "unexpected-wrapper"
    workspace_config.write_text(json.dumps(drifted), encoding="utf-8")

    assert setup_mcp.main(shared_args) == 0
    repaired_payload = json.loads(workspace_config.read_text(encoding="utf-8"))
    assert repaired_payload["mcpServers"]["filesystem"]["args"][0] == (
        "scripts/ai/mcp/mcp_filesystem_wrapper.sh"
    )
    assert repaired_payload["mcpServers"]["filesystem"]["command"] == "bash"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="bash ensure-mcp helper is exercised under WSL/Linux CI (bash hangs on this host)",
)
def test_ensure_mcp_check_accepts_memory_seed_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The portable config emitted by setup must pass the shell check unchanged."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root, fake_home = _seed_workspace_mcp(tmp_path, monkeypatch)
    env = dict(
        os.environ,
        HOME=_to_bash_path(fake_home),
        REPO_ROOT=_to_bash_path(workspace_root),
        CODEX_VALIDATE_MCP_LIST="0",
        CODEX_MCP_PROFILE="shared",
        CODEX_MCP_TRANSPORT_MODE="shared",
    )
    env.pop("XDG_CACHE_HOME", None)
    script = (
        Path(__file__).resolve().parents[3] / "scripts/ai/codex/helper/ensure-mcp.sh"
    )
    before = (workspace_root / ".mcp.json").read_bytes()
    result = subprocess.run(
        ["bash", _to_bash_path(script), "--check"],
        cwd=script.parents[4],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (workspace_root / ".mcp.json").read_bytes() == before


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="bash ensure-mcp helper is exercised under WSL/Linux CI (bash hangs on this host)",
)
def test_ensure_mcp_shell_reuses_current_config_and_repairs_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shell helper should report unchanged config and repair actual drift."""
    root = Path(__file__).resolve().parents[3]
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    workspace_root, fake_home = _seed_workspace_mcp(tmp_path, monkeypatch)

    runtime_env = os.environ.copy()
    runtime_env.update(
        {
            "HOME": _to_bash_path(fake_home),
            "REPO_ROOT": _to_bash_path(workspace_root),
            "CODEX_VALIDATE_MCP_LIST": "0",
            # Bound but generous: WSL cold-start + shared-plane materialize.
            "CODEX_MCP_SETUP_TIMEOUT": "90",
            "CODEX_MCP_PROFILE": "shared",
            "CODEX_MCP_TRANSPORT_MODE": "shared",
        }
    )
    runtime_env.pop("XDG_CACHE_HOME", None)
    ensure_script = _to_bash_path(root / "scripts/ai/codex/helper/ensure-mcp.sh")
    codex_config = fake_home / ".codex/config.toml"
    initial_codex_config = codex_config.read_text(encoding="utf-8")
    bash_root = _to_bash_path(root)
    ensure_timeout_seconds = 120

    unchanged = subprocess.run(
        ["bash", ensure_script, "--ensure"],
        cwd=bash_root,
        env=runtime_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=ensure_timeout_seconds,
    )

    assert unchanged.returncode == 0, unchanged.stderr
    assert "[mcp] MCP config is ready" in unchanged.stdout
    if "(unchanged)" in unchanged.stdout:
        assert codex_config.read_text(encoding="utf-8") == initial_codex_config

    workspace_config = workspace_root / ".mcp.json"
    drifted = json.loads(workspace_config.read_text(encoding="utf-8"))
    drifted["mcpServers"]["filesystem"]["args"][0] = "unexpected-wrapper"
    workspace_config.write_text(json.dumps(drifted), encoding="utf-8")

    repaired = subprocess.run(
        ["bash", ensure_script, "--ensure"],
        cwd=bash_root,
        env=runtime_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=ensure_timeout_seconds,
    )

    assert repaired.returncode == 0, repaired.stderr
    assert "[mcp] MCP config is ready (refreshed)" in repaired.stdout
    repaired_payload = json.loads(workspace_config.read_text(encoding="utf-8"))
    assert repaired_payload["mcpServers"]["filesystem"]["args"][0] == (
        "scripts/ai/mcp/mcp_filesystem_wrapper.sh"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Bash helper runs on Linux CI; native embedded checker is tested separately",
)
def test_ensure_shell_accepts_full_stable_full_policy_round_trip(tmp_path, monkeypatch):
    monkeypatch.delenv("BIOETL_CODEX_ROUTES_FILE", raising=False)
    workspace, home = _seed_workspace_mcp(tmp_path, monkeypatch)
    config = home / ".codex/config.toml"
    servers = setup_mcp._codex_runtime_servers(
        workspace, profile="full", transport_mode="shared"
    )
    servers["memory"]["disabled_tools"] = ["delete_entities"]
    servers["prometheus"]["tool_timeout_sec"] = 0.5
    config.write_text(setup_mcp._render_codex_mcp_toml(servers), encoding="utf-8")
    script = (
        Path(__file__).resolve().parents[3] / "scripts/ai/codex/helper/ensure-mcp.sh"
    )
    env = dict(
        os.environ,
        HOME=str(home),
        REPO_ROOT=str(workspace),
        CODEX_VALIDATE_MCP_LIST="0",
        CODEX_MCP_ENSURE_SHARED_PLANE="0",
        CODEX_MCP_TRANSPORT_MODE="shared",
    )
    for profile in ("full", "stable", "full"):
        assert (
            setup_mcp.main(
                [
                    "--root",
                    str(workspace),
                    "--workspace-root",
                    str(workspace),
                    "--profile",
                    profile,
                    "--transport-mode",
                    "shared",
                    "--skip-codex-validation",
                ]
            )
            == 0
        )
        env["CODEX_MCP_PROFILE"] = profile
        for mode in ("--check", "--ensure", "--refresh"):
            before = config.read_bytes()
            result = subprocess.run(
                ["bash", str(script), mode],
                cwd=script.parents[4],
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            if mode == "--check":
                assert config.read_bytes() == before
            import tomllib

            entries = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]
            assert entries["memory"]["disabled_tools"] == ["delete_entities"]
            if profile == "stable":
                assert "prometheus" not in entries
            else:
                assert entries["prometheus"]["tool_timeout_sec"] == 0.5
        import tomllib

        entries = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]
        assert entries["memory"]["disabled_tools"] == ["delete_entities"]
        if profile == "stable":
            assert "prometheus" not in entries
        else:
            assert entries["prometheus"]["tool_timeout_sec"] == 0.5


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
