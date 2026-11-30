#!/usr/bin/env python3
"""Canonical entrypoint for AI assistant MCP workspace setup."""

from __future__ import annotations

import argparse
import json
from io import StringIO
import os
import re
import shutil
import subprocess
import sys
import tomllib
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from copy import deepcopy
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[3]
# ``python scripts/ai/codex/setup_mcp.py`` (Zed task) does not put the repo root
# on sys.path, so ``import scripts...`` fails without this bootstrap.
_REPO_ROOT_STR = str(REPO_ROOT)
if _REPO_ROOT_STR not in sys.path:
    sys.path.insert(0, _REPO_ROOT_STR)

from scripts.ai.mcp.wrappers import load_wrapper_specs
from scripts.ai.codex.local_mcp_routes import apply_local_routes
from scripts.engineering.common.platform import detect_platform
from scripts.engineering.common.repo_paths import ensure_path_within_root

MANAGED_BLOCK_BEGIN = "# === BEGIN MANAGED MCP SERVERS ==="
MANAGED_BLOCK_END = "# === END MANAGED MCP SERVERS ==="
CODEX_POLICY_ARCHIVE = "# BioETL inactive MCP policies: "
CODEX_POLICY_FIELDS = (
    "enabled",
    "enabled_tools",
    "disabled_tools",
    "tools",
    "startup_timeout_sec",
    "tool_timeout_sec",
)
CODEX_SERVER_FIELDS = frozenset(CODEX_POLICY_FIELDS) | {
    "command",
    "args",
    "url",
    "cwd",
    "env",
    "env_http_headers",
}
MCP_JSON_FILENAME = "mcp.json"
DOT_MCP_JSON_FILENAME = ".mcp.json"
SETTINGS_JSON_FILENAME = "settings.json"
CODEX_DIRNAME = ".codex"
CODEX_PROFILE_FILENAME = "mcp-profile.json"
DEVIN_DIRNAME = ".devin"
DEVIN_MCP_CONFIG_FILENAME = "mcp_config.json"
CACHE_DIR_NAME = ".cache"
CODEX_RUNTIME_CACHE_DIR_NAME = "bioetl-mcp"
DEEPWIKI_API_KEY_ENV_VAR = "DEEPWIKI_API_KEY"
DEEPWIKI_ORGANISATION_ID_ENV_VAR = "DEEPWIKI_ORGANISATION_ID"
REF_API_KEY_ENV_VAR = "REF_TOOL_API_KEY"
SHARED_API_KEY_ENV_VAR = "BIOETL_MCP_SHARED_API_KEY"
SHARED_AUTH_PILOT_SERVERS = frozenset(
    {
        "filesystem",
        "fetch",
        "github",
        "context7",
        "ast-grep",
        "deja",
        "adr-analysis",
        "code-analyzer",
    }
)
SHARED_RECOVERY_BEARER_ENV = {
    "context7": "BIOETL_MCP_CONTEXT7_BEARER_TOKEN",
    "ast-grep": "BIOETL_MCP_AST_GREP_BEARER_TOKEN",
}
QODO_PROJECTION_PATH = Path(".qodo") / MCP_JSON_FILENAME
SHARED_RECOVERY_PROJECTION_LAYOUT = (
    (Path(CODEX_DIRNAME) / SETTINGS_JSON_FILENAME, "mcpServers"),
    (Path(".vscode/mcp.json"), "servers"),
    (Path(".cursor/mcp.json"), "mcpServers"),
)
LOCAL_PROJECTION_LAYOUT = (
    *SHARED_RECOVERY_PROJECTION_LAYOUT,
    (QODO_PROJECTION_PATH, "mcpServers"),
)
REMOVED_MCP_SERVER_NAMES = frozenset(
    {
        "sonarqube",
        "chembl",
        "pubchem",
        "pubmed",
        "sequential-thinking",
        "openaiDeveloperDocs",
        "needle",
        "docker-docs",
        "dockerhub",
        "pdf",
        "paper-search",
        "biomoltechDocs",
        "mintlify",
    }
)

# Official local GitHub MCP (#10262). Not the retired
# ``@modelcontextprotocol/server-github`` npx package. ``default`` includes
# copilot, so the daily pin is an explicit list.
GITHUB_MCP_OFFICIAL_SERVER = "github/github-mcp-server"
GITHUB_MCP_TOOLSETS = (
    "context,issues,pull_requests,repos,users,"
    "actions,code_security,dependabot,notifications"
)
GITHUB_MCP_EXCLUDE_TOOLS = (
    "create_or_update_file,push_files,delete_file,"
    "fork_repository,create_repository,merge_pull_request,"
    "actions_run_trigger"
)
GITHUB_MCP_RETIRED_NPX_PACKAGE = "@modelcontextprotocol/server-github"

# Least-privilege local materialization profiles. Tracked portable inventory
# stays full unless a separate reviewed change says otherwise.
#
# Docker-backed MCP (stdio `docker run` / `docker mcp gateway`) multiplies
# containers per AI client session and is a primary thrash source on 32 GiB
# hosts. Prefer `stable` or `core` for daily work; enable graph/full only when
# the task needs those tools.
MCP_PROFILE_STABLE = (
    # No Docker/gateway/stdio container MCP â€” host process or remote HTTP only.
    # github-actions is ops-only (see MCP_PROFILE_OPS); official github already
    # exposes actions_* via GITHUB_MCP_TOOLSETS. Shared transport projects
    # github to http://127.0.0.1:8820/mcp (#10299). Tracked portable manifests
    # stay stdio wrappers. Do not drop github from this profile.
    "memory",
    "filesystem",
    "fetch",
    "github",
    "context7",
    "ast-grep",
    "deja",
    "adr-analysis",
    "code-analyzer",
    "ref",
)
# Multi-client default: every sanctioned local server is projected to the
# shared HTTP plane. Remote HTTP servers remain remote and are naturally
# multi-client. Keep membership explicit so profile drift is reviewable.
MCP_PROFILE_SHARED = MCP_PROFILE_STABLE + (
    # Credentialed remote research is opt-in, never part of daily doctor.
    "deepwiki",
    "brave-search",
    "prometheus",
    "grafana",
    "docker",
    "mermaid",
    "mcp-code-interpreter",
    "neo4j-cypher",
    "neo4j-memory",
    "mutmut",
    "github-actions",
)
MCP_PROFILE_CORE = MCP_PROFILE_STABLE + (
    # mermaid still uses docker mcp gateway under stdio; HTTP when shared plane.
    "mermaid",
)
MCP_PROFILE_OPS = MCP_PROFILE_CORE + (
    "prometheus",
    "grafana",
    "github-actions",
)
MCP_PROFILE_GRAPH = MCP_PROFILE_OPS + (
    "neo4j-cypher",
    "neo4j-memory",
    "brave-search",
    "mutmut",
    "mcp-code-interpreter",
    "docker",
)
MCP_PROFILES: dict[str, tuple[str, ...] | None] = {
    "stable": MCP_PROFILE_STABLE,
    "shared": MCP_PROFILE_SHARED,
    "core": MCP_PROFILE_CORE,
    "ops": MCP_PROFILE_OPS,
    "graph": MCP_PROFILE_GRAPH,
    # full = entire sanctioned inventory from _canonical_servers
    "full": None,
}

# Live readiness is intentionally narrower than materialization. A profile may
# expose optional tools without making them part of the launch gate. `stable`
# is the daily capability set; `core` is the explicit diagram profile, `ops`
# requires only operations services, and `graph` requires only graph add-ons.
# `full` is explicit and therefore requires the complete selected inventory.
MCP_PROFILE_REQUIRED: dict[str, tuple[str, ...] | None] = {
    "stable": MCP_PROFILE_STABLE,
    "shared": MCP_PROFILE_STABLE,
    "core": MCP_PROFILE_STABLE + ("mermaid",),
    "ops": MCP_PROFILE_STABLE + ("prometheus", "grafana", "github-actions"),
    "graph": MCP_PROFILE_STABLE + ("neo4j-cypher", "neo4j-memory"),
    "full": None,
}


def mcp_profile_requirements(
    profile: str, selected_servers: tuple[str, ...] | list[str] | set[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return deterministic required/optional server names for *profile*."""

    if profile not in MCP_PROFILES:
        raise ValueError(
            f"Unknown MCP profile {profile!r}; expected one of {sorted(MCP_PROFILES)}"
        )
    selected = set(selected_servers)
    configured_required = MCP_PROFILE_REQUIRED[profile]
    required = selected if configured_required is None else set(configured_required)
    unknown_required = required - selected
    if unknown_required:
        raise ValueError(
            f"MCP profile {profile!r} requires unselected servers: "
            f"{sorted(unknown_required)}"
        )
    return tuple(sorted(required)), tuple(sorted(selected - required))


SHARED_SERVER_CATALOG_PATH = REPO_ROOT / "scripts/ops/runtime/mcp/shared-servers.json"


def _load_shared_server_endpoints(
    catalog_path: Path = SHARED_SERVER_CATALOG_PATH,
) -> dict[str, str]:
    """Load localhost endpoints from the shared runtime SSOT."""
    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    servers = payload.get("servers")
    if not isinstance(servers, dict) or not servers:
        raise ValueError(f"Shared MCP catalog has no servers: {catalog_path}")
    endpoints: dict[str, str] = {}
    ports: set[int] = set()
    for name, entry in servers.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise ValueError(f"Invalid shared MCP catalog entry: {name!r}")
        port = int(entry["port"])
        if port in ports:
            raise ValueError(f"Duplicate shared MCP port {port}")
        ports.add(port)
        path = str(entry.get("path") or "/mcp")
        if not path.startswith("/"):
            raise ValueError(f"Shared MCP path must start with '/': {name}={path!r}")
        endpoints[name] = f"http://127.0.0.1:{port}{path}"
    return endpoints


# Localhost Streamable HTTP endpoints for multi-client shared plane (#6563/#6589).
# The JSON catalog is the single source of truth for names, ports, and paths.
MCP_SHARED_SERVER_ENDPOINTS = _load_shared_server_endpoints()
TRANSPORT_MODES = frozenset({"stdio", "shared", "hybrid"})
# Multi-client daily defaults for Codex ensure / local projections.
DEFAULT_LOCAL_PROFILE = "stable"
DEFAULT_LOCAL_TRANSPORT_MODE = "shared"
# Tracked Devin projection stays full sanctioned inventory.
DEVIN_TRACKED_PROFILE = "full"
# Devin daily multi-client: omit gateway thrash leaders (use graph/full when needed).
DEVIN_DAILY_DISABLE_SERVERS = frozenset(
    {
        "docker",
        "mermaid",
        "dockerhub",
        "mcp-code-interpreter",
        "neo4j-cypher",
        "neo4j-memory",
        "mutmut",
        "sonarqube",
        "needle",
    }
)


def _add_startup_timeouts(servers: dict[str, dict[str, Any]]) -> None:
    startup_timeouts = {
        "fetch": 300,
        "context7": 240,
        "docker": 240,
        "mermaid": 300,
        "memory": 120,
        "github": 180,
        "brave-search": 180,
        "prometheus": 240,
        "grafana": 240,
        "github-actions": 180,
        "ast-grep": 120,
        "mcp-code-interpreter": 240,
        "neo4j-cypher": 120,
        "neo4j-memory": 120,
        "code-analyzer": 120,
        "adr-analysis": 120,
        "mutmut": 120,
        "deja": 120,
        "deepwiki": 240,
        "ref": 120,
    }
    for server_name, timeout in startup_timeouts.items():
        if server_name in servers:
            servers[server_name]["startup_timeout_sec"] = timeout


# Allowlist of approved remote MCP server base URLs for security governance.
# Any new remote HTTP MCP server must be added to this allowlist after security review.
APPROVED_REMOTE_MCP_BASE_URLS = frozenset(
    {
        "https://mcp.deepwiki.com/mcp",
        "https://api.ref.tools/mcp",
    }
)

# Local shared plane only â€” never treat these as remote SaaS MCP.
APPROVED_LOCAL_MCP_BASE_URL_PREFIXES = (
    "http://127.0.0.1:",
    "http://localhost:",
)


def _config_path(
    path: Path,
    workspace_root: Path,
    *,
    portable_workspace_paths: bool,
) -> str:
    resolved_workspace = workspace_root.resolve()
    resolved_path = path.resolve()
    if not portable_workspace_paths:
        return str(resolved_path)
    if resolved_path == resolved_workspace:
        return "."
    return resolved_path.relative_to(resolved_workspace).as_posix()


def _wrapper_command(
    script_name: str,
    workspace_root: Path,
    *,
    portable_workspace_paths: bool,
    wrapper_platform: str | None = None,
) -> dict[str, Any]:
    """Build a stdio MCP wrapper invocation.

    ``wrapper_platform``:
      * ``None`` â€” host OS (``os.name``)
      * ``\"posix\"`` â€” always bash + ``.sh`` (tracked portable SSOT)
      * ``\"nt\"`` â€” always PowerShell + ``.ps1``
    """
    platform = wrapper_platform or detect_platform().wrapper_platform
    if platform not in {"nt", "posix"}:
        raise ValueError(
            f"Unknown wrapper_platform {wrapper_platform!r}; expected 'nt', 'posix', or None"
        )
    is_windows = platform == "nt"
    shell = "powershell" if is_windows else "bash"
    suffix = ".ps1" if is_windows else ".sh"
    wrapper = (workspace_root / "scripts/ai/mcp" / script_name).with_suffix(suffix)
    wrapper_arg = _config_path(
        wrapper,
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )

    return {"command": shell, "args": [wrapper_arg]}


def _http_server(url: str) -> dict[str, Any]:
    if url not in APPROVED_REMOTE_MCP_BASE_URLS:
        raise ValueError(
            f"Remote MCP server URL not in approved allowlist: {url}. "
            f"Approved URLs: {sorted(APPROVED_REMOTE_MCP_BASE_URLS)}. "
            "Add new remote MCP servers to APPROVED_REMOTE_MCP_BASE_URLS after security review."
        )
    return {"type": "http", "url": url}


def _local_http_server(url: str, *, startup_timeout_sec: int = 30) -> dict[str, Any]:
    """Emit a localhost shared-plane HTTP MCP entry (not remote SaaS)."""
    if not url.startswith(APPROVED_LOCAL_MCP_BASE_URL_PREFIXES):
        raise ValueError(
            f"Local shared MCP URL not under approved localhost prefixes: {url}. "
            f"Allowed prefixes: {APPROVED_LOCAL_MCP_BASE_URL_PREFIXES}"
        )
    return {
        "type": "http",
        "url": url,
        "startup_timeout_sec": startup_timeout_sec,
    }


# Exact Agent Plugins 1.0.0 MCP schema Muse Code requires the tracked
# project-level JSON to declare (fail-closed when absent or mismatched).
MUSE_TRACKED_MCP_SCHEMA_URL = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"

# Only vocabulary Muse's strict project-file loader accepts per MCP entry.
# Anything outside this set (Codex ``mode``, ``startup_timeout_sec``,
# ``env_http_headers``, ...) faults the whole file closed
# (``MCP configuration error ...; MCP is disabled for this runtime``).
_TRACKED_JSON_ALLOWED_ENTRY_FIELDS = frozenset(
    {"type", "command", "args", "env", "cwd", "url", "headers"}
)


def _apply_tracked_json_compat(
    servers: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Project canonical servers onto the tracked portable JSON shape.

    The tracked trio (``.mcp.json``, ``scripts/ai/.mcp.json``, ``.zed/mcp.json``)
    is loaded directly by Muse Code as a project-level ``mcpServers`` map, and
    Muse fails the whole file closed (``MCP configuration error ...; MCP is
    disabled for this runtime``) when an entry carries a field outside its
    bundled Agent Plugins 1.0.0 schema:

    * remote transport must be ``streamable-http`` â€” the canonical Codex
      ``http`` alias is rewritten for the tracked JSON only (local IDE/Codex
      projections keep the Codex alias they already understand);
    * Codex-only ``mode``, ``startup_timeout_sec``, and ``env_http_headers``
      are dropped: Muse's project loader rejects unknown entry fields, has no
      ``${VAR}`` indirection for headers, and tracked files must never embed
      literal secrets. Remote SaaS auth stays out of the tracked payload
      (``ref`` supports ``muse mcp login`` OAuth; ``deepwiki`` is reachable
      unauthenticated). Sibling projections (Gemini ``headers``, Devin
      ``headers``, Codex TOML) keep translating ``env_http_headers`` from the
      canonical inventory per consumer.
    """
    projected: dict[str, dict[str, Any]] = {}
    for name, server in servers.items():
        entry = {
            key: deepcopy(value)
            for key, value in server.items()
            if key in _TRACKED_JSON_ALLOWED_ENTRY_FIELDS
        }
        if entry.get("type") == "http":
            entry["type"] = "streamable-http"
        projected[name] = entry
    return projected


def _apply_shared_transport(
    servers: dict[str, dict[str, Any]],
    *,
    transport_mode: str,
) -> dict[str, dict[str, Any]]:
    """Rewrite shared-capable servers to localhost HTTP when mode is shared/hybrid.

    Tracked portable projections must call this with transport_mode='stdio' only.
    """
    if transport_mode not in TRANSPORT_MODES:
        raise ValueError(
            f"Unknown transport mode {transport_mode!r}; expected one of "
            f"{sorted(TRANSPORT_MODES)}"
        )
    if transport_mode == "stdio":
        return servers
    rewritten = deepcopy(servers)
    for name, url in MCP_SHARED_SERVER_ENDPOINTS.items():
        if name not in rewritten:
            continue
        timeout = int(rewritten[name].get("startup_timeout_sec", 30))
        rewritten[name] = _local_http_server(url, startup_timeout_sec=timeout)
    return rewritten


def _npx_server(*args: str, npm_cache_dir: str) -> dict[str, Any]:
    return {
        "command": "npx",
        "args": ["-y", *args],
        "env": {"NPM_CONFIG_CACHE": npm_cache_dir},
    }


def _filter_servers_for_profile(
    servers: dict[str, dict[str, Any]],
    *,
    profile: str,
) -> dict[str, dict[str, Any]]:
    """Return a profile-filtered copy of *servers* (never emits retired names)."""
    if profile not in MCP_PROFILES:
        raise ValueError(
            f"Unknown MCP profile {profile!r}; expected one of {sorted(MCP_PROFILES)}"
        )
    allowed = MCP_PROFILES[profile]
    if allowed is None:
        filtered = {
            name: cfg
            for name, cfg in servers.items()
            if name not in REMOVED_MCP_SERVER_NAMES
        }
    else:
        allowed_set = set(allowed)
        missing = sorted(allowed_set - set(servers))
        if missing:
            raise ValueError(
                f"MCP profile {profile!r} references unknown servers: {missing}"
            )
        filtered = {
            name: cfg
            for name, cfg in servers.items()
            if name in allowed_set and name not in REMOVED_MCP_SERVER_NAMES
        }
    return filtered


def _canonical_servers(
    workspace_root: Path,
    *,
    portable_workspace_paths: bool = False,
    profile: str = "full",
    wrapper_platform: str | None = None,
) -> dict[str, dict[str, Any]]:
    workspace_root_str = _config_path(
        workspace_root,
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    memory_file_path = _config_path(
        workspace_root / "docs/00-project/ai/memory/mcp-memory.json",
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    adr_path = _config_path(
        workspace_root / "docs/02-architecture/decisions",
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    cache_root = workspace_root / CACHE_DIR_NAME

    npm_cache_dir = _config_path(
        cache_root / "npm-cache",
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    uv_cache_dir = _config_path(
        cache_root / "uv-cache",
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    uv_tool_dir = _config_path(
        cache_root / "uv-tools",
        workspace_root,
        portable_workspace_paths=portable_workspace_paths,
    )
    # Wrapper ownership comes from shared-servers.json.  The retained shell and
    # PowerShell implementations are compatibility backends during migration;
    # setup no longer carries a parallel hand-maintained mapping.
    servers: dict[str, dict[str, Any]] = {
        server_name: _wrapper_command(
            spec.wrapper_stem,
            workspace_root,
            portable_workspace_paths=portable_workspace_paths,
            wrapper_platform=wrapper_platform,
        )
        for server_name, spec in load_wrapper_specs().items()
    }
    servers.update(
        {
            "deepwiki": _http_server("https://mcp.deepwiki.com/mcp"),
            "ref": _http_server("https://api.ref.tools/mcp"),
        }
    )
    servers["deepwiki"]["env_http_headers"] = {
        "x-deepwiki-api-key": DEEPWIKI_API_KEY_ENV_VAR,
        "x-deepwiki-organisation-id": DEEPWIKI_ORGANISATION_ID_ENV_VAR,
    }
    servers["ref"]["env_http_headers"] = {
        "x-ref-api-key": REF_API_KEY_ENV_VAR,
    }

    # Preserve the committed config shape where wrappers receive npm cache.
    servers["filesystem"]["env"] = {"NPM_CONFIG_CACHE": npm_cache_dir}
    servers["fetch"]["env"] = {
        "UV_CACHE_DIR": uv_cache_dir,
        "UV_TOOL_DIR": uv_tool_dir,
        "NPM_CONFIG_CACHE": npm_cache_dir,
    }
    servers["github"]["env"] = {
        "GITHUB_TOOLSETS": GITHUB_MCP_TOOLSETS,
        "GITHUB_EXCLUDE_TOOLS": GITHUB_MCP_EXCLUDE_TOOLS,
        "GITHUB_LOCKDOWN_MODE": "true",
    }
    servers["memory"]["env"] = {
        "NPM_CONFIG_CACHE": npm_cache_dir,
        "MEMORY_SEED_PATH": str(memory_file_path),
    }
    servers["deja"]["env"] = {"NPM_CONFIG_CACHE": npm_cache_dir}
    servers["adr-analysis"]["env"] = {
        "PROJECT_PATH": workspace_root_str,
        "ADR_PATH": adr_path,
    }
    if "mutmut" in servers:
        servers["mutmut"]["env"] = {"MUTMUT_PROJECT_PATH": workspace_root_str}
    if "code-analyzer" in servers:
        servers["code-analyzer"]["env"] = {"PROJECT_PATH": workspace_root_str}
    _add_startup_timeouts(servers)
    return _filter_servers_for_profile(servers, profile=profile)


def _codex_runtime_servers(
    workspace_root: Path,
    *,
    profile: str = "full",
    transport_mode: str = "stdio",
) -> dict[str, dict[str, Any]]:
    """Return local Codex servers with WSL-safe runtime cache paths.

    Tracked MCP projections keep repo-relative cache paths for portability.  The
    Codex user runtime must not put npm/uv caches on a Windows-mounted workspace,
    where atomic rename and cleanup operations are unreliable under WSL.
    """
    servers = _apply_shared_transport(
        deepcopy(_canonical_servers(workspace_root, profile=profile)),
        transport_mode=transport_mode,
    )
    xdg_cache_home = os.environ.get("XDG_CACHE_HOME")
    cache_home = (
        Path(xdg_cache_home).expanduser()
        if xdg_cache_home
        else Path.home() / CACHE_DIR_NAME
    )
    runtime_cache_root = cache_home / CODEX_RUNTIME_CACHE_DIR_NAME
    npm_cache_dir = str(runtime_cache_root / "npm-cache")
    npm_backed_servers = {
        "memory",
        "filesystem",
        "fetch",
        "context7",
        "ast-grep",
        "mcp-code-interpreter",
        "neo4j-cypher",
        "neo4j-memory",
        "mermaid",
        "deja",
        "adr-analysis",
        "mutmut",
        "code-analyzer",
        "github-actions",
    }

    def _is_http_server(server: dict[str, Any]) -> bool:
        """Streamable HTTP / remote entries must not carry stdio env tables.

        Codex rejects ``env`` on ``streamable_http`` (url-based) servers.
        """
        if server.get("type") == "http":
            return True
        return bool(server.get("url")) and "command" not in server

    for server_name in npm_backed_servers:
        if server_name not in servers:
            continue
        if _is_http_server(servers[server_name]):
            # Shared-plane HTTP: cache env belongs to the long-lived proxy, not the client.
            servers[server_name].pop("env", None)
            continue
        server_env = servers[server_name].setdefault("env", {})
        server_env["NPM_CONFIG_CACHE"] = npm_cache_dir

    if "fetch" in servers and not _is_http_server(servers["fetch"]):
        fetch_env = servers["fetch"].setdefault("env", {})
        fetch_env["UV_CACHE_DIR"] = str(runtime_cache_root / "uv-cache")
        fetch_env["UV_TOOL_DIR"] = str(runtime_cache_root / "uv-tools")
    _add_startup_timeouts(servers)

    return apply_local_routes(servers, workspace_root)


def _write_json(
    path: Path,
    payload: dict[str, Any],
    *,
    allowed_root: Path | None = None,
    exclusive: bool = False,
) -> None:
    """Write JSON under ``allowed_root`` (defaults to the repository root).

    Tests and ``--root`` projections may intentionally target an output
    directory outside the checkout; pass that directory as ``allowed_root``.
    """
    from scripts.engineering.common.repo_paths import REPO_ROOT

    safe_root = (allowed_root or REPO_ROOT).expanduser().resolve(strict=False)
    confined_path = ensure_path_within_root(path, safe_root)
    relative_path = confined_path.relative_to(safe_root)
    safe_path = safe_root.joinpath(*relative_path.parts)
    safe_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(payload, indent=2, ensure_ascii=True) + "\n"
    with safe_path.open("x" if exclusive else "w", encoding="utf-8") as stream:
        stream.write(rendered)


def _load_existing_json_object(path: Path, *, label: str) -> dict[str, Any]:
    if not path.exists():
        return {}

    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}

    existing = json.loads(raw)
    if not isinstance(existing, dict):
        raise ValueError(f"{label} must be a JSON object: {path}")
    return existing


def _write_workspace_codex_settings(
    output_root: Path,
    workspace_root: Path,
    *,
    profile: str = "full",
    transport_mode: str = "stdio",
) -> Path:
    settings_path = output_root / CODEX_DIRNAME / SETTINGS_JSON_FILENAME
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    existing = _load_existing_json_object(
        settings_path, label="Codex workspace settings"
    )
    existing["mcpServers"] = deepcopy(
        _codex_runtime_servers(
            workspace_root, profile=profile, transport_mode=transport_mode
        )
    )
    _write_json(settings_path, existing, allowed_root=output_root)
    return settings_path


def _write_local_profile_state(
    output_root: Path,
    *,
    profile: str,
    transport_mode: str,
) -> Path:
    """Persist the selected machine-local profile for idempotent ensure runs."""
    state_path = output_root / CODEX_DIRNAME / CODEX_PROFILE_FILENAME
    _write_json(
        state_path,
        {"profile": profile, "transport_mode": transport_mode},
        allowed_root=output_root,
    )
    return state_path


def _write_devin_config(
    output_root: Path,
    workspace_root: Path,
    *,
    profile: str = "full",
    transport_mode: str = "stdio",
) -> Path:
    """Write current Devin project settings and its dedicated MCP inventory."""
    settings_path = output_root / DEVIN_DIRNAME / "config.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    existing = _load_existing_json_object(settings_path, label="Devin workspace config")
    supported_keys = {"version", "permissions", "read_config_from", "hooks"}
    settings = {
        key: deepcopy(value) for key, value in existing.items() if key in supported_keys
    }
    settings.setdefault("version", 1)
    permissions = settings.setdefault("permissions", {})
    if not isinstance(permissions, dict):
        raise ValueError("Devin project permissions must be a JSON object")
    ask = permissions.setdefault("ask", [])
    if not isinstance(ask, list):
        raise ValueError("Devin project permissions.ask must be a JSON array")
    for rule in ("Read(**/.env*)", "Write(**/.env*)"):
        if rule not in ask:
            ask.append(rule)
    settings.setdefault("read_config_from", {"agents_standard": True})
    _write_json(settings_path, settings, allowed_root=output_root)

    # Devin CLI >=3000.3 reads MCP servers from a dedicated project file.
    del profile, transport_mode
    mcp_path = output_root / DEVIN_DIRNAME / DEVIN_MCP_CONFIG_FILENAME
    _write_json(
        mcp_path,
        _render_devin_mcp_payload(workspace_root),
        allowed_root=output_root,
    )
    return settings_path


def _qodo_projection_disabled(path: Path) -> bool:
    try:
        return (
            _load_existing_json_object(path, label="Qodo MCP").get("mcpServers") == {}
        )
    except (OSError, ValueError):
        return False


def _write_configs(
    output_root: Path,
    workspace_root: Path,
    *,
    qodo_only: bool = False,
    profile: str = "full",
    transport_mode: str = "stdio",
) -> tuple[
    Path | None,
    Path | None,
    Path | None,
    Path | None,
    Path | None,
    Path | None,
    Path | None,
]:
    preserve_recovery = (
        not qodo_only
        and (profile, transport_mode) == ("stable", "shared")
        and bool(recovered_workspace_projection_paths(output_root))
    )
    # Tracked portable SSOT stays full stdio with POSIX wrappers so Windows and
    # Linux checkouts share one deterministic inventory (bash + .sh).
    # Local IDE projections may be profiled, host-native wrappers, and HTTP.
    full_servers = _canonical_servers(
        workspace_root,
        portable_workspace_paths=True,
        profile="full",
        wrapper_platform="posix",
    )
    local_servers = _apply_shared_transport(
        _canonical_servers(
            workspace_root,
            portable_workspace_paths=True,
            profile=profile,
        ),
        transport_mode=transport_mode,
    )
    portable_servers = _apply_tracked_json_compat(full_servers)
    tracked_payload = {
        "$schema": MUSE_TRACKED_MCP_SCHEMA_URL,
        "mcpServers": deepcopy(portable_servers),
    }
    codex_payload = deepcopy(tracked_payload)
    vscode_payload = {"servers": deepcopy(local_servers)}
    cursor_payload = {"mcpServers": deepcopy(local_servers)}
    qodo_payload = {"mcpServers": deepcopy(local_servers)}
    zed_payload = deepcopy(tracked_payload)

    mcp_path = output_root / DOT_MCP_JSON_FILENAME
    scripts_ai_mcp_path = output_root / "scripts" / "ai" / DOT_MCP_JSON_FILENAME
    vscode_path = output_root / ".vscode" / MCP_JSON_FILENAME
    cursor_path = output_root / ".cursor" / MCP_JSON_FILENAME
    qodo_path = output_root / QODO_PROJECTION_PATH
    zed_path = output_root / ".zed" / MCP_JSON_FILENAME
    codex_settings_path: Path | None = None
    devin_config_path: Path | None = None
    if not qodo_only:
        if not preserve_recovery:
            codex_settings_path = _write_workspace_codex_settings(
                output_root,
                workspace_root,
                profile=profile,
                transport_mode=transport_mode,
            )
        devin_config_path = _write_devin_config(
            output_root,
            workspace_root,
            profile=profile,
            transport_mode=transport_mode,
        )
        _write_json(mcp_path, codex_payload, allowed_root=output_root)
        if output_root.resolve() == workspace_root.resolve():
            _write_json(scripts_ai_mcp_path, codex_payload, allowed_root=output_root)
        if not preserve_recovery:
            _write_json(vscode_path, vscode_payload, allowed_root=output_root)
            _write_json(cursor_path, cursor_payload, allowed_root=output_root)
        _write_json(zed_path, zed_payload, allowed_root=output_root)
    write_qodo = qodo_only or not _qodo_projection_disabled(qodo_path)
    if write_qodo:
        _write_json(qodo_path, qodo_payload, allowed_root=output_root)
    return (
        mcp_path,
        vscode_path if not preserve_recovery else None,
        cursor_path if not preserve_recovery else None,
        qodo_path if write_qodo else None,
        zed_path,
        codex_settings_path,
        devin_config_path,
    )


def _gemini_server_config(server: dict[str, Any]) -> dict[str, Any]:
    rendered = deepcopy(server)
    startup_timeout_sec = rendered.pop("startup_timeout_sec", None)
    if startup_timeout_sec is not None:
        rendered["timeout"] = int(startup_timeout_sec) * 1000
    env_http_headers = rendered.pop("env_http_headers", None)
    if env_http_headers is not None:
        rendered["headers"] = {
            header: f"${env_name}" for header, env_name in env_http_headers.items()
        }
    if rendered.get("type") == "http" and "url" in rendered:
        rendered["httpUrl"] = rendered.pop("url")
        rendered.pop("type", None)
    return rendered


def _write_gemini_settings(
    output_root: Path,
    workspace_root: Path,
    *,
    profile: str = "full",
    transport_mode: str = "stdio",
) -> Path:
    settings_path = output_root / ".gemini" / SETTINGS_JSON_FILENAME
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    existing = _load_existing_json_object(settings_path, label="Gemini settings")
    existing_servers = existing.get("mcpServers", {})
    if existing_servers and not isinstance(existing_servers, dict):
        raise ValueError(f"Gemini mcpServers must be a JSON object: {settings_path}")

    merged_servers = {
        name: server
        for name, server in existing_servers.items()
        if name not in REMOVED_MCP_SERVER_NAMES
    }
    local_servers = _apply_shared_transport(
        _canonical_servers(workspace_root, profile=profile),
        transport_mode=transport_mode,
    )
    for name, server in local_servers.items():
        merged_servers[name] = _gemini_server_config(server)
    # Drop only managed servers that are outside the selected local profile.
    # User-defined Gemini servers are outside our inventory and must survive.
    if profile != "full":
        allowed = set(local_servers)
        managed = set(_canonical_servers(workspace_root, profile="full"))
        merged_servers = {
            name: cfg
            for name, cfg in merged_servers.items()
            if name not in managed or name in allowed
        }

    existing["mcpServers"] = merged_servers
    _write_json(settings_path, existing, allowed_root=output_root)
    return settings_path


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_key(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", value):
        return value
    return _toml_string(value)


def _toml_array(values: Sequence[Any]) -> str:
    rendered = []
    for value in values:
        if not isinstance(value, str):
            raise TypeError(
                f"Only string MCP args are supported in TOML output: {value!r}"
            )
        rendered.append(_toml_string(value))
    return "[" + ", ".join(rendered) + "]"


def _toml_inline_string_table(values: dict[str, Any]) -> str:
    rendered = [
        f"{_toml_key(key)} = {_toml_string(str(value))}"
        for key, value in values.items()
    ]
    return "{ " + ", ".join(rendered) + " }"


def _render_server_transport_lines(server: dict[str, Any]) -> list[str]:
    """Render command/url/args lines for one MCP server entry."""
    if "url" in server:
        return [f"url = {_toml_string(str(server['url']))}"]
    lines = [
        f"command = {_toml_string(str(server['command']))}",
        f"args = {_toml_array(server.get('args', []))}",
    ]
    if "cwd" in server:
        lines.append(f"cwd = {_toml_string(str(server['cwd']))}")
    return lines


def _render_server_env_section(key: str, env: dict[str, Any]) -> list[str]:
    """Render the nested ``[mcp_servers.<key>.env]`` table."""
    lines = ["", f"[mcp_servers.{key}.env]"]
    for env_key in sorted(env):
        lines.append(f"{_toml_key(env_key)} = {_toml_string(str(env[env_key]))}")
    return lines


def _render_tool_policy(tools: Any) -> str:
    if not isinstance(tools, dict):
        raise ValueError("Invalid existing MCP tool policy")
    rendered_tools = []
    for tool, policy in tools.items():
        if not isinstance(policy, dict) or set(policy) - {
            "enabled",
            "approval_mode",
        }:
            raise ValueError("Unsupported existing MCP tool policy; preserve config")
        fields = []
        for field, value in policy.items():
            if not isinstance(value, (bool, str)):
                raise ValueError("Invalid existing MCP tool policy value")
            literal = (
                str(value).lower() if isinstance(value, bool) else _toml_string(value)
            )
            fields.append(f"{_toml_key(field)} = {literal}")
        rendered_tools.append(f"{_toml_key(tool)} = {{ " + ", ".join(fields) + " }")
    return "tools = { " + ", ".join(rendered_tools) + " }"


def _toml_timeout(value: Any) -> str:
    if type(value) not in {int, float}:
        raise ValueError("MCP timeout must be numeric")
    return json.dumps(value, allow_nan=False)


def _render_one_mcp_server_toml(name: str, server: dict[str, Any]) -> list[str]:
    """Render TOML lines for a single managed MCP server."""
    key = _toml_key(name)
    lines = ["", f"[mcp_servers.{key}]"]
    if "enabled" in server:
        lines.append(f"enabled = {'true' if bool(server['enabled']) else 'false'}")
    lines.extend(_render_server_transport_lines(server))
    if "startup_timeout_sec" in server:
        lines.append(
            f"startup_timeout_sec = {_toml_timeout(server['startup_timeout_sec'])}"
        )
    if "tool_timeout_sec" in server:
        lines.append(f"tool_timeout_sec = {_toml_timeout(server['tool_timeout_sec'])}")
    for field in ("enabled_tools", "disabled_tools"):
        if field in server:
            lines.append(f"{field} = {_toml_array(server[field])}")
    env_http_headers = server.get("env_http_headers")
    if env_http_headers:
        lines.append(
            f"env_http_headers = {_toml_inline_string_table(env_http_headers)}"
        )
    if "tools" in server:
        lines.append(_render_tool_policy(server["tools"]))
    env = server.get("env")
    if env:
        lines.extend(_render_server_env_section(key, env))
    return lines


def _render_codex_mcp_toml(
    servers: dict[str, dict[str, Any]],
    *,
    inactive_policies: dict[str, dict[str, Any]] | None = None,
) -> str:
    lines = [
        MANAGED_BLOCK_BEGIN,
        "# Generated by scripts/ai/codex/setup_mcp.py. Do not edit this block manually.",
    ]
    if inactive_policies:
        lines.append(
            CODEX_POLICY_ARCHIVE
            + json.dumps(
                {"schema": 1, "servers": inactive_policies},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
    for name, server in servers.items():
        lines.extend(_render_one_mcp_server_toml(name, server))

    lines.append("")
    lines.append(MANAGED_BLOCK_END)
    lines.append("")
    return "\n".join(lines)


def _toml_statements(content: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Let TOML parsing identify complete statements, including multiline strings."""
    pending: list[str] = []
    for line in StringIO(content):
        pending.append(line)
        statement = "".join(pending)
        try:
            parsed = tomllib.loads(statement)
        except tomllib.TOMLDecodeError:
            continue
        yield statement, parsed
        pending.clear()
    if pending:
        raise ValueError("Incomplete TOML statement; configuration preserved")


def _archived_codex_policies(content: str, managed_names: set[str]) -> dict[str, Any]:
    archived: dict[str, Any] = {}
    inside = False
    seen = False
    for statement, _ in _toml_statements(content):
        stripped = statement.strip()
        if stripped in {MANAGED_BLOCK_BEGIN, MANAGED_BLOCK_END}:
            inside = stripped == MANAGED_BLOCK_BEGIN
            continue
        if not inside or not stripped.startswith(CODEX_POLICY_ARCHIVE):
            continue
        if seen:
            raise ValueError("Duplicate inactive MCP policy archive")
        seen = True
        payload = json.loads(stripped[len(CODEX_POLICY_ARCHIVE) :])
        if (
            not isinstance(payload, dict)
            or payload.get("schema") != 1
            or not isinstance(payload.get("servers"), dict)
        ):
            raise ValueError("Unsupported inactive MCP policy archive")
        archived = payload["servers"]
    for name, policy in archived.items():
        if (
            name not in managed_names
            or not isinstance(policy, dict)
            or set(policy) - set(CODEX_POLICY_FIELDS)
        ):
            raise ValueError("Unsupported inactive MCP policy; configuration preserved")
        _render_one_mcp_server_toml(name, {"command": "policy-validation", **policy})
    return archived


def _retained_codex_policies(
    content: str, existing: Any, managed: set[str]
) -> dict[str, Any]:
    if not isinstance(existing, dict):
        raise ValueError("Unsupported MCP server table; configuration preserved")
    policies = _archived_codex_policies(content, managed)
    for name in managed.intersection(existing):
        previous = existing[name]
        if not isinstance(previous, dict) or set(previous) - CODEX_SERVER_FIELDS:
            raise ValueError(
                "Unsupported existing MCP settings; config preserved for explicit review"
            )
        policies.pop(name, None)  # Active configuration includes intentional deletions.
        policy = {
            key: deepcopy(previous[key])
            for key in CODEX_POLICY_FIELDS
            if key in previous
        }
        if policy:
            _render_one_mcp_server_toml(
                name, {"command": "policy-validation", **policy}
            )
            policies[name] = policy
    return policies


def _render_retained_codex_block(content, canonical_servers, managed_names):
    """Share policy preservation between publication and the shell readiness check."""
    policies = _retained_codex_policies(
        content, tomllib.loads(content).get("mcp_servers", {}), managed_names
    )
    servers = deepcopy(canonical_servers)
    for name, server in servers.items():
        server.update(deepcopy(policies.get(name, {})))
    inactive = {
        name: policy for name, policy in policies.items() if name not in servers
    }
    return _render_codex_mcp_toml(servers, inactive_policies=inactive)


def _owned_mcp_assignment(
    parsed: dict[str, Any], managed: set[str], parent: bool, at_root: bool
) -> bool:
    values = {}
    if parent:
        values = parsed
    elif at_root:
        values = parsed.get("mcp_servers", {})
    return isinstance(values, dict) and bool(values) and set(values).issubset(managed)


def _inline_toml_value(value):
    from datetime import date, time

    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return json.dumps(value, allow_nan=False)
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_inline_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(
                _toml_key(key) + " = " + _inline_toml_value(item)
                for key, item in value.items()
            )
            + " }"
        )
    raise ValueError("Unsupported inline MCP value; configuration preserved")


def _split_root_mcp_assignment(statement, parsed, managed, at_root):
    if not at_root or "=" not in statement or set(parsed) != {"mcp_servers"}:
        return None
    # Match a single root key followed by its delimiter. Dotted keys may
    # contain '=' inside quoted components and must remain user-owned text.
    key = re.match(
        r"""\s*(?:[A-Za-z0-9_-]+|"(?:[^"\\\r\n]|\\.)*"|'[^'\r\n]*')\s*(?==)""",
        statement,
    )
    if key is None or tomllib.loads(key.group(0) + "= 0") != {"mcp_servers": 0}:
        return None
    entries = parsed["mcp_servers"]
    if not isinstance(entries, dict):
        raise ValueError("Unsupported MCP server table; configuration preserved")
    return "".join(
        "mcp_servers." + _toml_key(name) + " = " + _inline_toml_value(value) + "\n"
        for name, value in entries.items()
        if name not in managed
    )


def _strip_managed_mcp_blocks(content: str, managed_server_names: set[str]) -> str:
    # Validate the full document first. Each independent statement is parsed to
    # distinguish a table header from identical text inside a multiline value.
    tomllib.loads(content)
    kept: list[str] = []
    skip = False
    marker_block = False
    parent, at_root = False, True
    for statement, parsed in _toml_statements(content):
        stripped = statement.strip()
        if stripped in {MANAGED_BLOCK_BEGIN, MANAGED_BLOCK_END}:
            marker_block = stripped == MANAGED_BLOCK_BEGIN
            skip = False
            continue
        if marker_block:
            continue
        if stripped.startswith("["):
            parent, at_root = parsed == {"mcp_servers": {}}, False
            tables = parsed.get("mcp_servers", {})
            skip = isinstance(tables, dict) and bool(
                managed_server_names.intersection(tables)
            )
        replacement = _split_root_mcp_assignment(
            statement, parsed, managed_server_names, at_root
        )
        if replacement is not None:
            kept.append(replacement)
            continue
        if not skip and not _owned_mcp_assignment(
            parsed, managed_server_names, parent, at_root
        ):
            kept.append(statement)
    if marker_block:
        raise ValueError("Unclosed managed MCP block; configuration preserved")
    return "".join(kept).rstrip()


def _write_user_toml(path: Path, rendered: str, *, before: bytes | None) -> None:
    """Publish complete valid TOML and refuse a detected concurrent edit."""
    payload = rendered.encode("utf-8")
    tomllib.loads(rendered)
    if payload == before:
        return
    pending = path.with_name(path.name + "." + uuid.uuid4().hex + ".pending")
    try:
        with pending.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        current = path.read_bytes() if path.exists() else None
        if current != before:
            raise ValueError(
                "Concurrent Codex config edit; existing settings preserved"
            )
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


@contextmanager
def _lock_codex_config(config_path: Path) -> Iterator[None]:
    """Serialize cooperating writers without removing the shared lock file."""
    lock_path = config_path.with_name(config_path.name + ".bioetl.lock")
    with lock_path.open("a+b") as stream:
        if sys.platform == "win32":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _write_codex_config(
    workspace_root: Path,
    *,
    profile: str = "full",
    transport_mode: str = "stdio",
    stage: bool = False,
) -> Path:
    servers = _codex_runtime_servers(
        workspace_root, profile=profile, transport_mode=transport_mode
    )
    config_dir = Path.home() / CODEX_DIRNAME
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(config_dir, 0o700)
    config_path = config_dir / "config.toml"

    with _lock_codex_config(config_path):
        before = config_path.read_bytes() if config_path.exists() else None
        existing = before.decode("utf-8") if before is not None else ""
        managed_or_retired_names = set(
            _canonical_servers(workspace_root, profile="full")
        ) | set(REMOVED_MCP_SERVER_NAMES)
        preserved = _strip_managed_mcp_blocks(existing, managed_or_retired_names)
        managed_block = _render_retained_codex_block(
            existing, servers, managed_or_retired_names
        )

        if preserved:
            rendered = preserved.rstrip() + "\n\n" + managed_block
        else:
            rendered = managed_block

        destination = (
            config_path.with_name(
                config_path.name + "." + uuid.uuid4().hex + ".candidate"
            )
            if stage
            else config_path
        )
        _write_user_toml(destination, rendered, before=None if stage else before)
        os.chmod(destination, 0o600)
    return destination


def _run_codex_validation(workspace_root: Path) -> None:
    codex_bin = shutil.which("codex")
    if codex_bin is None:
        print("codex CLI not found; wrote workspace configs only.")
        return
    result = subprocess.run(
        [codex_bin, "mcp", "list"],
        cwd=workspace_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"codex mcp list failed after writing configs: {stderr}")
    print("codex mcp list succeeded.")


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help=(
            "Directory where .mcp.json, .vscode/mcp.json, .cursor/mcp.json, "
            ".qodo/mcp.json, .zed/mcp.json, .codex/settings.json, "
            ".devin/config.json, and .devin/mcp_config.json "
            "should be written."
        ),
    )
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=REPO_ROOT,
        help="Workspace directory referenced inside the generated MCP server config.",
    )
    parser.add_argument(
        "--skip-codex",
        action="store_true",
        help=(
            "Skip Codex user-home config updates and post-write CLI validation; "
            "workspace .codex/settings.json is still written."
        ),
    )
    parser.add_argument(
        "--skip-codex-validation",
        action="store_true",
        help=(
            "Skip post-write Codex CLI validation while still updating "
            "~/.codex/config.toml unless --skip-codex-config is also passed."
        ),
    )
    parser.add_argument(
        "--skip-codex-config",
        action="store_true",
        help="Do not update ~/.codex/config.toml with the generated MCP servers.",
    )
    parser.add_argument(
        "--stage-codex-config",
        action="store_true",
        help="Prepare a private unique TOML candidate without replacing config.toml; use when external editors may write it.",
    )
    parser.add_argument(
        "--codex-only",
        action="store_true",
        help=(
            "Update only the managed MCP block in ~/.codex/config.toml; do not "
            "write workspace or other client projections."
        ),
    )
    parser.add_argument(
        "--skip-gemini-settings",
        action="store_true",
        help="Do not update .gemini/settings.json with the generated MCP servers.",
    )
    parser.add_argument(
        "--qodo-only",
        action="store_true",
        help="Explicitly write or re-enable only .qodo/mcp.json.",
    )
    parser.add_argument(
        "--profile",
        choices=sorted(MCP_PROFILES),
        # Daily least-privilege default for local IDE projections.
        default=DEFAULT_LOCAL_PROFILE,
        help=(
            "Least-privilege local materialization profile for IDE/Codex local "
            "projections (stable|shared|core|ops|graph|full). "
            f"Default: {DEFAULT_LOCAL_PROFILE} (daily least-privilege local IDE). "
            "Tracked portable inventory (.mcp.json, scripts/ai/.mcp.json, "
            ".zed/mcp.json) and tracked .devin/mcp_config.json always stay full. "
            "Use --profile shared|graph|full when multi-client heavy tools are needed. "
            "Default transport remains shared HTTP for multi-client localhost plane."
        ),
    )
    parser.add_argument(
        "--transport-mode",
        choices=sorted(TRANSPORT_MODES),
        default=DEFAULT_LOCAL_TRANSPORT_MODE,
        help=(
            "Local projection transport: shared (default localhost HTTP for "
            "shared-servers catalog), stdio (wrappers; multiplies docker run per "
            "client), hybrid (catalog HTTP + others stdio). "
            "Tracked portable inventory always stays stdio."
        ),
    )
    parser.add_argument(
        "--persist-local-profile",
        action="store_true",
        help=(
            "Persist the selected profile/transport in the machine-local "
            ".codex/mcp-profile.json so future ensure runs keep this explicit "
            "operator choice. Implicit/default setup calls do not overwrite it."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Read-only parity check for tracked portable MCP projections "
            "(.mcp.json, scripts/ai/.mcp.json, .zed/mcp.json). Exits 0 when "
            "they match the canonical portable render; exits non-zero with a "
            "bounded diff summary otherwise. Performs no writes."
        ),
    )
    parser.add_argument(
        "--check-local",
        action="store_true",
        help=(
            "Read-only exact-parity check for profile-filtered local MCP "
            "projections. Uses .codex/mcp-profile.json when profile/transport "
            "are not supplied explicitly, preserves custom Gemini servers, "
            "and performs no writes or service startup."
        ),
    )
    parser.add_argument(
        "--shared-auth-server",
        action="append",
        choices=sorted(SHARED_AUTH_PILOT_SERVERS),
        metavar="SERVER",
        help=(
            "Stage only the four local client projections with an API-key "
            "environment reference for one shared loopback server. Stage in a "
            "new or empty --root distinct from --workspace-root. Pass the same "
            "server to --check-local for exact parity. Does not read the key."
        ),
    )
    parser.add_argument(
        "--native-pilot-alias",
        action="append",
        metavar="NAME",
        help=(
            "Use a separate Codex route name with --shared-auth-server, "
            "preserving the registered native stdio route. Pass the same "
            "name to --check-local. The candidate is for a temporary --config."
        ),
    )
    parser.add_argument(
        "--shared-recovery",
        action="store_true",
        help=(
            "Stage the eight shared routes for Codex, VS Code and Cursor, preserving "
            "the supplied baseline. Use with --recovery-baseline and stable/shared."
        ),
    )
    parser.add_argument(
        "--recovery-baseline",
        type=Path,
        metavar="DIRECTORY",
        help="Physical directory holding the four verified source projections.",
    )
    args = parser.parse_args(raw_argv)
    if args.shared_recovery != (args.recovery_baseline is not None):
        parser.error("--shared-recovery and --recovery-baseline must be used together")
    if args.shared_recovery and args.shared_auth_server:
        parser.error("--shared-recovery cannot be combined with --shared-auth-server")
    if args.native_pilot_alias and not args.shared_auth_server:
        parser.error("--native-pilot-alias requires --shared-auth-server")
    if args.stage_codex_config:
        args.skip_codex_validation = True
    _apply_setup_mcp_flag_shortcuts(args)
    output_root = args.root.absolute()
    workspace_root = args.workspace_root.absolute()
    if args.shared_recovery:
        return _run_shared_recovery(args, raw_argv, parser, output_root, workspace_root)
    if args.shared_auth_server:
        return _run_protected_projection_mode(
            args, raw_argv, parser, output_root, workspace_root
        )
    return _dispatch_setup_mcp(args, raw_argv, parser, output_root, workspace_root)


def _run_codex_only_mode(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    workspace_root: Path,
) -> int | None:
    if not args.codex_only:
        return None
    if args.check or args.check_local or args.qodo_only or args.persist_local_profile:
        parser.error(
            "--codex-only cannot be combined with --check, --check-local, "
            "--qodo-only, or --persist-local-profile"
        )
    if args.skip_codex or args.skip_codex_config:
        parser.error("--codex-only cannot be combined with Codex skip flags")
    written = _write_codex_config(
        workspace_root,
        profile=args.profile,
        transport_mode=args.transport_mode,
        **({"stage": True} if getattr(args, "stage_codex_config", False) else {}),
    )
    if getattr(args, "stage_codex_config", False):
        print(f"Prepared {written}; review and explicit apply required.")
    else:
        print("Updated the private Codex user MCP managed block.")
    if not args.skip_codex_validation:
        _run_codex_validation(workspace_root)
    return 0


def _run_local_check_mode(
    args: argparse.Namespace,
    raw_argv: Sequence[str],
    parser: argparse.ArgumentParser,
    output_root: Path,
    workspace_root: Path,
) -> int | None:
    if not args.check_local:
        return None
    if args.qodo_only or args.persist_local_profile:
        parser.error(
            "--check-local cannot be combined with --qodo-only or "
            "--persist-local-profile"
        )
    try:
        profile, transport_mode = _resolve_local_check_selection(
            output_root,
            profile=args.profile,
            transport_mode=args.transport_mode,
            profile_explicit=_cli_option_was_provided(raw_argv, "--profile"),
            transport_explicit=_cli_option_was_provided(raw_argv, "--transport-mode"),
        )
    except ValueError as exc:
        parser.error(str(exc))
    return _check_local_profile_projections(
        output_root,
        workspace_root,
        profile=profile,
        transport_mode=transport_mode,
    )


def _write_requested_configs(
    args: argparse.Namespace,
    output_root: Path,
    workspace_root: Path,
) -> int:
    try:
        written_paths = _write_configs(
            output_root,
            workspace_root,
            qodo_only=args.qodo_only,
            profile=args.profile,
            transport_mode=args.transport_mode,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Cannot write local MCP projections: {exc}", file=sys.stderr)
        return 1
    if not args.qodo_only and args.persist_local_profile:
        profile_state_path = _write_local_profile_state(
            output_root,
            profile=args.profile,
            transport_mode=args.transport_mode,
        )
        print(f"Wrote {profile_state_path}")
    _print_written_mcp_paths(written_paths, qodo_only=args.qodo_only)
    _write_optional_side_configs(args, output_root, workspace_root)
    if not args.skip_codex and not args.skip_codex_validation:
        _run_codex_validation(workspace_root)
    return 0


def _dispatch_setup_mcp(
    args: argparse.Namespace,
    raw_argv: Sequence[str],
    parser: argparse.ArgumentParser,
    output_root: Path,
    workspace_root: Path,
) -> int:
    if getattr(args, "stage_codex_config", False) and any(
        getattr(args, field, False)
        for field in (
            "skip_codex",
            "skip_codex_config",
            "check",
            "check_local",
            "qodo_only",
        )
    ):
        parser.error(
            "--stage-codex-config cannot be combined with modes that skip its candidate"
        )
    if args.check and args.check_local:
        parser.error("--check and --check-local are mutually exclusive")
    result = _run_codex_only_mode(args, parser, workspace_root)
    if result is not None:
        return result
    if args.check:
        return _check_tracked_portable_projections(
            output_root,
            workspace_root,
            qodo_only=args.qodo_only,
        )
    result = _run_local_check_mode(
        args,
        raw_argv,
        parser,
        output_root,
        workspace_root,
    )
    if result is not None:
        return result
    return _write_requested_configs(args, output_root, workspace_root)


def _apply_setup_mcp_flag_shortcuts(args: argparse.Namespace) -> None:
    if args.qodo_only:
        args.skip_codex = True
        args.skip_codex_config = True
        args.skip_gemini_settings = True
    if args.skip_codex:
        args.skip_codex_config = True


def _cli_option_was_provided(argv: Sequence[str], option: str) -> bool:
    """Return whether an argparse option was supplied in split or ``=`` form."""
    return any(
        argument == option or argument.startswith(f"{option}=") for argument in argv
    )


def _resolve_local_check_selection(
    output_root: Path,
    *,
    profile: str,
    transport_mode: str,
    profile_explicit: bool,
    transport_explicit: bool,
) -> tuple[str, str]:
    """Resolve check selection from explicit flags, then persisted local state."""
    state_path = output_root / CODEX_DIRNAME / CODEX_PROFILE_FILENAME
    if (profile_explicit and transport_explicit) or not state_path.is_file():
        return profile, transport_mode

    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid persisted MCP profile state: {state_path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Persisted MCP profile state must be an object: {state_path}")

    resolved_profile = profile if profile_explicit else payload.get("profile", profile)
    resolved_transport = (
        transport_mode
        if transport_explicit
        else payload.get("transport_mode", transport_mode)
    )
    if not isinstance(resolved_profile, str) or resolved_profile not in MCP_PROFILES:
        raise ValueError(f"Invalid persisted MCP profile: {state_path}")
    if (
        not isinstance(resolved_transport, str)
        or resolved_transport not in TRANSPORT_MODES
    ):
        raise ValueError(f"Invalid persisted MCP transport: {state_path}")
    return resolved_profile, resolved_transport


def _render_portable_mcp_payload(workspace_root: Path) -> dict[str, Any]:
    """Canonical tracked portable inventory (full profile, POSIX wrappers).

    Applies the tracked-JSON compat projection so ``--check`` enforces the
    same Muse-parseable shape that ``_write_configs`` materializes.
    """
    full_servers = _canonical_servers(
        workspace_root,
        portable_workspace_paths=True,
        profile="full",
        wrapper_platform="posix",
    )
    return {
        "$schema": MUSE_TRACKED_MCP_SCHEMA_URL,
        "mcpServers": _apply_tracked_json_compat(full_servers),
    }


def _render_devin_mcp_payload(workspace_root: Path) -> dict[str, Any]:
    """Full Devin inventory with portable private-owner bootstraps and HTTP peers."""
    canonical = _canonical_servers(
        workspace_root,
        portable_workspace_paths=True,
        profile=DEVIN_TRACKED_PROFILE,
        wrapper_platform="posix",
    )
    servers = _apply_shared_transport(deepcopy(canonical), transport_mode="shared")
    # These wrappers select scoped/private owners without exposing local bearer
    # credentials or embedding workstation paths in tracked configuration.
    for name in ("context7", "brave-search", "ast-grep", "github"):
        servers[name] = deepcopy(canonical[name])
    for server in servers.values():
        server.pop("type", None)
        server.pop("startup_timeout_sec", None)
        env_http_headers = server.pop("env_http_headers", None)
        if isinstance(env_http_headers, dict):
            server["headers"] = {
                header: f"${{env:{env_name}}}"
                for header, env_name in env_http_headers.items()
            }
    return {"mcpServers": servers}


def _portable_projection_mismatch(
    output_root: Path,
    relative: Path,
    expected_text: str,
    expected_names: set[str],
) -> str | None:
    path = output_root / relative
    if not path.is_file():
        return f"missing: {relative.as_posix()}"
    actual = path.read_text(encoding="utf-8")
    if actual == expected_text:
        return None
    actual_obj = json.loads(actual) if actual.strip() else {}
    actual_names = set(actual_obj.get("mcpServers") or {})
    only_actual = sorted(actual_names - expected_names)
    only_expected = sorted(expected_names - actual_names)
    shared_drift = sorted(
        name
        for name in actual_names & expected_names
        if (actual_obj.get("mcpServers") or {}).get(name)
        != json.loads(expected_text)["mcpServers"].get(name)
    )
    details = [
        f"stale: {relative.as_posix()}",
        f"bytes actual={len(actual)} expected={len(expected_text)}",
    ]
    for label, values, limit in (
        ("only_in_file", only_actual, 8),
        ("only_in_canonical", only_expected, 8),
        ("server_drift", shared_drift, 12),
    ):
        if values:
            details.append(f"{label}={values[:limit]}")
    return "; ".join(details)


def _devin_projection_mismatches(
    output_root: Path,
    workspace_root: Path,
) -> tuple[list[str], Path, Path]:
    mismatches: list[str] = []
    devin_relative = Path(DEVIN_DIRNAME) / DEVIN_MCP_CONFIG_FILENAME
    expected_text = (
        json.dumps(
            _render_devin_mcp_payload(workspace_root),
            indent=2,
            ensure_ascii=True,
        )
        + "\n"
    )
    devin_path = output_root / devin_relative
    if not devin_path.is_file():
        mismatches.append(f"missing: {devin_relative.as_posix()}")
    elif devin_path.read_text(encoding="utf-8") != expected_text:
        mismatches.append(
            f"stale: {devin_relative.as_posix()}; dedicated Devin MCP projection drift"
        )

    settings_relative = Path(DEVIN_DIRNAME) / "config.json"
    settings_path = output_root / settings_relative
    if not settings_path.is_file():
        mismatches.append(f"missing: {settings_relative.as_posix()}")
        return mismatches, devin_relative, settings_relative
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    unsupported_keys = sorted(
        set(settings) - {"version", "permissions", "read_config_from", "hooks"}
    )
    if unsupported_keys:
        mismatches.append(f"unsupported Devin project config keys: {unsupported_keys}")
    if "mcpServers" in settings:
        mismatches.append("legacy Devin mcpServers must live in .devin/mcp_config.json")
    return mismatches, devin_relative, settings_relative


def _report_portable_projection_result(
    mismatches: list[str],
    relative_paths: tuple[Path, ...],
    devin_relative: Path,
    settings_relative: Path,
) -> int:
    if mismatches:
        print("[setup_mcp --check] FAIL: tracked portable MCP projections are stale")
        for item in mismatches:
            print(f"  - {item}")
        print(
            "Recovery: re-run Generate: MCP tracked manifests "
            "(scripts/ai/codex/setup_mcp.py --skip-codex --skip-gemini-settings)"
        )
        return 1
    print(
        "[setup_mcp --check] ok: tracked portable MCP projections match "
        "canonical full/stdio/posix render"
    )
    for relative in (*relative_paths, settings_relative, devin_relative):
        print(f"  ok {relative.as_posix()}")
    return 0


def _check_tracked_portable_projections(
    output_root: Path,
    workspace_root: Path,
    *,
    qodo_only: bool = False,
) -> int:
    """Compare tracked portable MCP projections without writing files.

    Returns 0 when all checked projections match the canonical render.
    """
    del qodo_only  # tracked portable check is independent of qodo-only mode
    expected_text = (
        json.dumps(
            _render_portable_mcp_payload(workspace_root),
            indent=2,
            ensure_ascii=True,
        )
        + "\n"
    )
    relative_paths = (
        Path(DOT_MCP_JSON_FILENAME),
        Path("scripts") / "ai" / DOT_MCP_JSON_FILENAME,
        Path(".zed") / MCP_JSON_FILENAME,
    )
    expected_names = set(json.loads(expected_text)["mcpServers"])
    mismatches = [
        mismatch
        for relative in relative_paths
        if (
            mismatch := _portable_projection_mismatch(
                output_root,
                relative,
                expected_text,
                expected_names,
            )
        )
        is not None
    ]
    devin_mismatches, devin_relative, settings_relative = _devin_projection_mismatches(
        output_root, workspace_root
    )
    mismatches.extend(devin_mismatches)
    return _report_portable_projection_result(
        mismatches,
        relative_paths,
        devin_relative,
        settings_relative,
    )


def _transport_signature(server: Any, *, gemini: bool = False) -> tuple[str, str]:
    """Return a secret-free transport signature for bounded drift reporting."""
    if not isinstance(server, dict):
        return ("invalid", "")
    url_key = "httpUrl" if gemini else "url"
    if server.get(url_key):
        return ("http", str(server[url_key]))
    if server.get("url"):
        return ("http", str(server["url"]))
    return ("stdio", str(server.get("command") or ""))


def _local_surface_mismatch(
    *,
    relative: Path,
    actual: dict[str, Any],
    expected: dict[str, Any],
    gemini: bool = False,
    managed_names: set[str] | None = None,
    protected: bool = False,
) -> str | None:
    """Return a bounded membership/transport delta for one local surface."""
    compared_actual = actual
    if managed_names is not None:
        compared_actual = {
            name: server for name, server in actual.items() if name in managed_names
        }

    actual_names = set(compared_actual)
    expected_names = set(expected)
    missing = sorted(expected_names - actual_names)
    extra = sorted(actual_names - expected_names)
    shared_names = actual_names & expected_names
    transport_drift = sorted(
        name
        for name in shared_names
        if _transport_signature(compared_actual[name], gemini=gemini)
        != _transport_signature(expected[name], gemini=gemini)
    )
    server_drift = sorted(
        name
        for name in shared_names
        if name not in transport_drift
        and (
            json.dumps(compared_actual[name], sort_keys=True)
            != json.dumps(expected[name], sort_keys=True)
            if protected
            else compared_actual[name] != expected[name]
        )
    )
    if not (missing or extra or transport_drift or server_drift):
        return None

    details = [f"stale: {relative.as_posix()}"]
    if missing:
        details.append(f"missing={missing[:12]}")
    if extra:
        details.append(f"extra={extra[:12]}")
    if transport_drift:
        details.append(f"transport_drift={transport_drift[:12]}")
    if server_drift:
        details.append(f"server_drift={server_drift[:12]}")
    return "; ".join(details)


def _read_local_server_mapping(
    path: Path,
    *,
    relative: Path,
    key: str,
    protected: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Load one local JSON projection without exposing its values on failure."""
    if not path.is_file():
        return None, f"missing: {relative.as_posix()}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, f"invalid_json: {relative.as_posix()}"
    if not isinstance(payload, dict) or not isinstance(payload.get(key), dict):
        return None, f"invalid_mapping: {relative.as_posix()} key={key}"
    if protected and payload.keys() != {key}:
        return None, f"stale: {relative.as_posix()}; top_level_drift"
    return payload[key], None


def _check_local_surfaces(
    output_root: Path,
    surfaces: tuple[tuple[Path, str, dict[str, Any]], ...],
    *,
    protected: bool = False,
) -> tuple[list[str], list[Path]]:
    mismatches: list[str] = []
    checked: list[Path] = []
    for relative, key, expected in surfaces:
        path = (
            _protected_projection_path(output_root, relative)
            if protected
            else output_root / relative
        )
        actual, load_error = _read_local_server_mapping(
            path,
            relative=relative,
            key=key,
            protected=protected,
        )
        if load_error is not None:
            mismatches.append(load_error)
            continue
        assert actual is not None
        checked.append(relative)
        mismatch = _local_surface_mismatch(
            relative=relative,
            actual=actual,
            expected=expected,
            protected=protected,
        )
        if mismatch is not None:
            mismatches.append(mismatch)
    return mismatches, checked


def _protected_shared_servers(
    servers: dict[str, dict[str, Any]], name: str, **auth: dict[str, str]
) -> dict[str, dict[str, Any]]:
    endpoint = MCP_SHARED_SERVER_ENDPOINTS.get(name, "")
    port = urlsplit(endpoint).port
    entry = servers.get(name, {})
    if (
        not port
        or endpoint != urlunsplit(("http", f"127.0.0.1:{port}", "/mcp", "", ""))
        or entry.get("type") != "http"
        or entry.get("url") != endpoint
    ):
        raise ValueError(
            "--shared-auth-server requires a selected catalog loopback route"
        )
    return {**servers, name: {**entry, **auth}}


def _native_pilot_user_policy(
    server: str, alias: str, managed_names: set[str]
) -> dict[str, Any]:
    """Read the active native route policy without projecting transport or credentials."""
    from scripts.ai.codex.native_session import physical

    codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / CODEX_DIRNAME)))
    try:
        content = physical(codex_home / "config.toml").read_text(encoding="utf-8")
        existing = tomllib.loads(content).get("mcp_servers", {})
        source = existing.get(server) if isinstance(existing, dict) else None
        if (
            not isinstance(source, dict)
            or "url" in source
            or not isinstance(command := source.get("command"), str)
            or not command.strip()
        ):
            raise ValueError("Missing active native stdio route")
        policies = _retained_codex_policies(content, {server: source}, managed_names)
    except (OSError, TypeError, ValueError):
        raise ValueError(
            "Cannot verify the active Codex route policy for pilot alias"
        ) from None
    if alias in existing:
        raise ValueError("--native-pilot-alias conflicts with an existing route name")
    return policies.get(server, {})


def _protected_codex_servers(
    codex: dict[str, dict[str, Any]],
    portable: dict[str, dict[str, Any]],
    workspace_root: Path,
    *,
    server: str,
    alias: str | None,
) -> dict[str, dict[str, Any]]:
    original = codex.get(server, {})
    auth = {"X-API-Key": SHARED_API_KEY_ENV_VAR}
    if alias is None:
        if original.get("url") != portable[server]["url"]:
            raise ValueError("A native Codex transport binding owns the selected route")
        return _protected_shared_servers(codex, server, env_http_headers=auth)

    # A shared candidate can be stdio here only through the registered native binding.
    if not original.get("command") or "url" in original:
        raise ValueError(
            "--native-pilot-alias requires a registered native stdio route"
        )
    managed_names = set(_canonical_servers(workspace_root)) | set(
        REMOVED_MCP_SERVER_NAMES
    )
    if alias in codex or alias in managed_names:
        raise ValueError("--native-pilot-alias conflicts with an existing route name")
    policies = {
        key: deepcopy(original[key]) for key in CODEX_POLICY_FIELDS if key in original
    }
    policies.update(_native_pilot_user_policy(server, alias, managed_names))
    candidate = {**portable[server], **policies, "env_http_headers": auth}
    return {**codex, alias: candidate}


def _local_profile_surfaces(
    workspace_root: Path,
    *,
    profile: str,
    transport_mode: str,
    shared_auth_server: str | None = None,
    native_pilot_alias: str | None = None,
) -> tuple[tuple[Path, str, dict[str, dict[str, Any]]], ...]:
    portable = _apply_shared_transport(
        _canonical_servers(
            workspace_root, portable_workspace_paths=True, profile=profile
        ),
        transport_mode=transport_mode,
    )
    codex = _codex_runtime_servers(
        workspace_root, profile=profile, transport_mode=transport_mode
    )
    editors = qodo = portable
    if shared_auth_server is not None:
        editors = _protected_shared_servers(
            portable,
            shared_auth_server,
            headers={"X-API-Key": "${env:" + SHARED_API_KEY_ENV_VAR + "}"},
        )
        codex = _protected_codex_servers(
            codex,
            portable,
            workspace_root,
            server=shared_auth_server,
            alias=native_pilot_alias,
        )
        qodo = _protected_shared_servers(
            portable,
            shared_auth_server,
            headers={"X-API-Key": "${" + SHARED_API_KEY_ENV_VAR + "}"},
        )
    return tuple(
        (relative, key, servers)
        for (relative, key), servers in zip(
            LOCAL_PROJECTION_LAYOUT, (codex, editors, editors, qodo), strict=True
        )
    )


def _protected_projection_path(output_root: Path, relative: Path) -> Path:
    path = output_root / relative
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise ValueError(f"Linked protected projection path: {relative.as_posix()}")
    resolved = ensure_path_within_root(path, output_root)
    if resolved != path:
        raise ValueError(f"Unexpected protected projection path: {relative.as_posix()}")
    if path.is_file() and path.stat().st_nlink != 1:
        raise ValueError(f"Linked protected projection file: {relative.as_posix()}")
    return resolved


def _stage_projection_documents(
    output_root: Path,
    documents: tuple[tuple[Path, dict[str, Any]], ...],
    *,
    mode: str,
) -> int:
    if output_root.exists() and (
        not output_root.is_dir() or next(output_root.iterdir(), None) is not None
    ):
        raise ValueError(f"{mode} staging requires a new or empty --root")

    output_root.mkdir(parents=True, exist_ok=True)
    for relative, payload in documents:
        path = _protected_projection_path(output_root, relative)
        path.parent.mkdir()
        _write_json(path, payload, allowed_root=output_root, exclusive=True)
        print(f"Wrote {path}")
    return 0


def _run_protected_projection_mode(
    args: argparse.Namespace,
    raw_argv: Sequence[str],
    parser: argparse.ArgumentParser,
    output_root: Path,
    workspace_root: Path,
) -> int:
    if len(args.shared_auth_server) != 1:
        parser.error("--shared-auth-server must select exactly one route")
    aliases = args.native_pilot_alias or []
    if len(aliases) > 1 or (
        aliases and not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", aliases[0])
    ):
        parser.error("--native-pilot-alias requires a single valid Codex route name")
    if any(
        (
            args.check,
            args.codex_only,
            args.qodo_only,
            args.persist_local_profile,
            args.stage_codex_config,
        )
    ):
        parser.error(
            "--shared-auth-server applies only to local candidate staging or --check-local"
        )

    try:
        output_root = _protected_projection_path(output_root, Path())
        profile, transport_mode = args.profile, args.transport_mode
        if args.check_local:
            _protected_projection_path(
                output_root, Path(CODEX_DIRNAME) / CODEX_PROFILE_FILENAME
            )
            profile, transport_mode = _resolve_local_check_selection(
                output_root,
                profile=profile,
                transport_mode=transport_mode,
                profile_explicit=_cli_option_was_provided(raw_argv, "--profile"),
                transport_explicit=_cli_option_was_provided(
                    raw_argv, "--transport-mode"
                ),
            )
        elif not _cli_option_was_provided(raw_argv, "--root") or (
            output_root in {workspace_root.resolve(), REPO_ROOT}
        ):
            parser.error(
                "--shared-auth-server staging requires a separate --root directory"
            )

        surfaces = _local_profile_surfaces(
            workspace_root,
            profile=profile,
            transport_mode=transport_mode,
            shared_auth_server=args.shared_auth_server[0],
            native_pilot_alias=aliases[0] if aliases else None,
        )
        if not args.check_local:
            return _stage_projection_documents(
                output_root,
                tuple(
                    (relative, {key: servers}) for relative, key, servers in surfaces
                ),
                mode="--shared-auth-server",
            )
        mismatches, checked = _check_local_surfaces(
            output_root, surfaces, protected=True
        )
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))

    return _report_local_profile_result(
        profile=profile,
        transport_mode=transport_mode,
        mismatches=mismatches,
        checked=checked,
        protected=True,
    )


def _shared_recovery_auth(relative: Path, server: str) -> dict[str, Any]:
    bearer_env = SHARED_RECOVERY_BEARER_ENV.get(server)
    if relative.parts[0] == CODEX_DIRNAME:
        if bearer_env:
            return {"bearer_token_env_var": bearer_env}
        return {"env_http_headers": {"X-API-Key": SHARED_API_KEY_ENV_VAR}}

    prefix = "${env:"
    if bearer_env:
        return {"headers": {"Authorization": f"Bearer {prefix}{bearer_env}}}"}}
    return {"headers": {"X-API-Key": f"{prefix}{SHARED_API_KEY_ENV_VAR}}}"}}


def _recovery_documents(baseline: Path) -> tuple[tuple[Path, dict[str, Any]], ...]:
    documents = []
    for relative, key in SHARED_RECOVERY_PROJECTION_LAYOUT:
        path = _protected_projection_path(baseline, relative)
        payload = _load_existing_json_object(path, label=relative.as_posix())
        servers = payload.get(key)
        if (
            not isinstance(servers, dict)
            or not SHARED_AUTH_PILOT_SERVERS <= servers.keys()
        ):
            raise ValueError(
                f"Incomplete shared recovery baseline: {relative.as_posix()}"
            )
        for name in sorted(SHARED_AUTH_PILOT_SERVERS):
            original = servers[name]
            if not isinstance(original, dict):
                raise ValueError(f"Invalid server in recovery baseline: {name}")
            entry = {
                "type": "http",
                "url": MCP_SHARED_SERVER_ENDPOINTS.get(name, ""),
                **{
                    field: original[field]
                    for field in CODEX_POLICY_FIELDS
                    if field in original
                },
            }
            servers[name] = _protected_shared_servers(
                {name: entry}, name, **_shared_recovery_auth(relative, name)
            )[name]
        documents.append((relative, payload))
    return tuple(documents)


def _check_recovery_documents(
    output_root: Path, documents: tuple[tuple[Path, dict[str, Any]], ...]
) -> tuple[list[str], list[Path]]:
    mismatches = []
    checked = []
    for relative, expected in documents:
        path = _protected_projection_path(output_root, relative)
        actual = _load_existing_json_object(path, label=relative.as_posix())
        checked.append(relative)
        if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
            mismatches.append(f"stale: {relative.as_posix()}")
    return mismatches, checked


def recovered_workspace_projection_paths(root: Path) -> frozenset[Path]:
    """Return verified recovery paths or reject any detected partial recovery."""
    root = root.absolute()
    markers = tuple(
        name.encode("utf-8")
        for name in (SHARED_API_KEY_ENV_VAR, *SHARED_RECOVERY_BEARER_ENV.values())
    )
    for relative, _ in SHARED_RECOVERY_PROJECTION_LAYOUT:
        path = ensure_path_within_root(root / relative, root)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            continue
        # A lexical marker also protects an invalid JSON file from regeneration.
        # Parse Unicode escapes without discarding the original bytes.
        if b"\\u" in raw:
            with suppress(ValueError):
                raw += json.dumps(json.loads(raw)).encode("utf-8")
        if any(marker in raw for marker in markers):
            break
    else:
        return frozenset()

    documents = _recovery_documents(root)
    mismatches, checked = _check_recovery_documents(root, documents)
    if mismatches:
        raise ValueError(
            "Recovered MCP projection mismatch. Repeat --shared-recovery staging "
            f"with the verified --recovery-baseline ({', '.join(mismatches)})."
        )
    return frozenset(checked)


def _run_shared_recovery(
    args: argparse.Namespace,
    raw_argv: Sequence[str],
    parser: argparse.ArgumentParser,
    output_root: Path,
    workspace_root: Path,
) -> int:
    if (args.profile, args.transport_mode) != ("stable", "shared"):
        parser.error(
            "--shared-recovery requires --profile stable --transport-mode shared"
        )
    if any(
        (
            args.check,
            args.codex_only,
            args.qodo_only,
            args.persist_local_profile,
            args.stage_codex_config,
        )
    ):
        parser.error("--shared-recovery applies only to local staging or --check-local")
    if not _cli_option_was_provided(raw_argv, "--root"):
        parser.error("--shared-recovery requires an explicit --root")
    try:
        baseline = _protected_projection_path(args.recovery_baseline.absolute(), Path())
        output_root = _protected_projection_path(output_root, Path())
        if output_root == baseline or baseline == workspace_root.resolve():
            raise ValueError(
                "Shared recovery requires an independent baseline directory"
            )
        if not args.check_local and (
            output_root in {workspace_root.resolve(), REPO_ROOT}
            or output_root.is_relative_to(baseline)
            or baseline.is_relative_to(output_root)
        ):
            raise ValueError("--shared-recovery staging requires a separate --root")
        documents = _recovery_documents(baseline)
        if not args.check_local:
            return _stage_projection_documents(
                output_root, documents, mode="--shared-recovery"
            )
        mismatches, checked = _check_recovery_documents(output_root, documents)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    return _report_local_profile_result(
        profile=args.profile,
        transport_mode=args.transport_mode,
        mismatches=mismatches,
        checked=checked,
        protected=True,
        recovery=True,
    )


def _check_optional_gemini_surface(
    output_root: Path,
    gemini_expected: dict[str, Any],
    managed_names: set[str],
) -> tuple[str | None, Path | None]:
    relative = Path(".gemini/settings.json")
    path = output_root / relative
    if not path.exists():
        return None, None
    actual, load_error = _read_local_server_mapping(
        path,
        relative=relative,
        key="mcpServers",
    )
    if load_error is not None:
        return load_error, None
    assert actual is not None
    mismatch = _local_surface_mismatch(
        relative=relative,
        actual=actual,
        expected=gemini_expected,
        gemini=True,
        managed_names=managed_names,
    )
    return mismatch, relative


def _report_local_profile_result(
    *,
    profile: str,
    transport_mode: str,
    mismatches: list[str],
    checked: list[Path],
    protected: bool = False,
    recovery: bool = False,
) -> int:
    selection = f"{profile}/{transport_mode}"
    if not mismatches:
        print(f"[setup_mcp --check-local] ok: local MCP projections match {selection}")
        for relative in checked:
            print(f"  ok {relative.as_posix()}")
        return 0
    print(
        "[setup_mcp --check-local] FAIL: local MCP projections do not match "
        f"{selection}"
    )
    for item in mismatches[:12]:
        print(f"  - {item}")
    if recovery:
        print(
            "Recovery: repeat --shared-recovery staging with the verified "
            "--recovery-baseline and re-run --check-local."
        )
    elif protected:
        print(
            "Recovery: stage into a new or empty --root with the same --workspace-root, "
            "--shared-auth-server, --native-pilot-alias (if supplied), --profile and "
            "--transport-mode. Then re-run --check-local against that stage."
        )
    else:
        print(
            "Recovery: re-run setup_mcp.py with the persisted --profile and "
            "--transport-mode, then restart clients that cache MCP configuration"
        )
    return 1


def _check_local_profile_projections(
    output_root: Path,
    workspace_root: Path,
    *,
    profile: str,
    transport_mode: str,
) -> int:
    """Check exact local profile/transport parity without writes or startup."""
    recovered = frozenset()
    if (profile, transport_mode) == ("stable", "shared"):
        try:
            recovered = recovered_workspace_projection_paths(output_root)
        except (OSError, RuntimeError, ValueError) as exc:
            return _report_local_profile_result(
                profile=profile,
                transport_mode=transport_mode,
                mismatches=[str(exc)],
                checked=[],
                recovery=True,
            )
    surfaces = _local_profile_surfaces(
        workspace_root,
        profile=profile,
        transport_mode=transport_mode,
    )
    gemini_expected = {
        name: _gemini_server_config(server)
        for name, server in _apply_shared_transport(
            _canonical_servers(workspace_root, profile=profile),
            transport_mode=transport_mode,
        ).items()
    }
    managed_gemini_names = set(
        _canonical_servers(workspace_root, profile="full")
    ) | set(REMOVED_MCP_SERVER_NAMES)

    qodo_disabled = _qodo_projection_disabled(output_root / QODO_PROJECTION_PATH)
    selected_surfaces = tuple(
        surface
        for surface in surfaces
        if surface[0] not in recovered
        and not (qodo_disabled and surface[0] == QODO_PROJECTION_PATH)
    )
    mismatches, checked = _check_local_surfaces(output_root, selected_surfaces)
    checked[:0] = sorted(recovered)
    gemini_mismatch, gemini_relative = _check_optional_gemini_surface(
        output_root,
        gemini_expected,
        managed_gemini_names,
    )
    if gemini_mismatch is not None:
        mismatches.append(gemini_mismatch)
    if gemini_relative is not None:
        checked.append(gemini_relative)
    return _report_local_profile_result(
        profile=profile,
        transport_mode=transport_mode,
        mismatches=mismatches,
        checked=checked,
    )


def _print_written_mcp_paths(
    written_paths: tuple[Path | None, ...], *, qodo_only: bool
) -> None:
    (
        mcp_path,
        vscode_path,
        cursor_path,
        qodo_path,
        zed_path,
        codex_settings_path,
        devin_config_path,
    ) = written_paths
    optional_paths = (
        mcp_path,
        vscode_path,
        cursor_path,
        zed_path,
        codex_settings_path,
        devin_config_path,
    )
    if not qodo_only:
        for path in optional_paths:
            if path is not None:
                print(f"Wrote {path}")
        if devin_config_path is not None:
            print(f"Wrote {devin_config_path.with_name(DEVIN_MCP_CONFIG_FILENAME)}")
    if qodo_path is not None:
        print(f"Wrote {qodo_path}")


def _write_optional_side_configs(
    args: argparse.Namespace, output_root: Path, workspace_root: Path
) -> None:
    if not args.skip_codex_config:
        codex_config_path = _write_codex_config(
            workspace_root,
            profile=args.profile,
            transport_mode=args.transport_mode,
            **({"stage": True} if getattr(args, "stage_codex_config", False) else {}),
        )
        print(f"Wrote {codex_config_path}")
    if not args.skip_gemini_settings:
        gemini_settings_path = _write_gemini_settings(
            output_root,
            workspace_root,
            profile=args.profile,
            transport_mode=args.transport_mode,
        )
        print(f"Wrote {gemini_settings_path}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
