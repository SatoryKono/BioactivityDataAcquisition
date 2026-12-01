#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../../.." && pwd)"
# shellcheck source=./support/load_repo_env.sh
source "${SCRIPT_DIR}/support/load_repo_env.sh"

load_repo_env_if_present

ok() { printf '[OK] %s\n' "$1"; }
warn() { printf '[WARN] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; return 1; }

if ! command -v python3 >/dev/null 2>&1; then
  fail "python3 not found in PATH"
  exit 1
fi

# Read effective native registrations without starting an MCP tool. Keep all
# transport data in Python because the CLI output may contain credentials.
if ! selected_servers="$(
  PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}" python3 -B - "${REPO_ROOT}" <<'PY'
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from scripts.ai.codex import setup_mcp

root = Path(sys.argv[1])
profile_override = os.environ.get("CODEX_MCP_PROFILE")
transport_override = os.environ.get("CODEX_MCP_TRANSPORT_MODE")
profile, mode = setup_mcp._resolve_local_check_selection(
    root,
    profile=profile_override or setup_mcp.DEFAULT_LOCAL_PROFILE,
    transport_mode=transport_override or setup_mcp.DEFAULT_LOCAL_TRANSPORT_MODE,
    profile_explicit=bool(profile_override),
    transport_explicit=bool(transport_override),
)
expected = setup_mcp._codex_runtime_servers(root, profile=profile, transport_mode=mode)
codex = shutil.which("codex")
if not codex:
    raise SystemExit("[FAIL] codex CLI not found in PATH")

try:
    result = subprocess.run(
        [codex, "mcp", "list", "--json"],
        cwd=root,
        capture_output=True,
        check=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    inventory = json.loads(result.stdout)
    if not isinstance(inventory, list):
        raise ValueError("unexpected inventory shape")
    actual = {item["name"]: item for item in inventory}
except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
    raise SystemExit("[FAIL] Unable to read the native MCP server inventory") from None

retired_wrappers = {
    f"mcp_{name}_wrapper.{suffix}"
    for name in ("grafana", "prometheus")
    for suffix in ("sh", "ps1")
}

def retired_transport(transport: dict) -> bool:
    try:
        endpoint = urlsplit(transport.get("url") or "")
        if endpoint.hostname in {"127.0.0.1", "localhost", "::1"} and endpoint.port in {8822, 8823}:
            return True
    except ValueError:
        pass
    return any(
        str(arg).replace("\\", "/").rsplit("/", 1)[-1] in retired_wrappers
        for arg in [transport.get("command"), *(transport.get("args") or [])]
    )

errors = []
for name, item in actual.items():
    if name in setup_mcp.REMOVED_MCP_SERVER_NAMES or retired_transport(item["transport"]):
        errors.append(f"Retired MCP route '{name}' is still registered")
for name, route in expected.items():
    item = actual.get(name)
    if item is None:
        errors.append(f"Server '{name}' is missing")
        continue
    if not item["enabled"]:
        print(f"[OK] Server '{name}' is disabled by a machine-local override", file=sys.stderr)
        continue
    transport = item["transport"]
    actual_values = (transport.get("url"), transport.get("command"), transport.get("args") or [])
    expected_values = (route.get("url"), route.get("command"), route.get("args") or [])
    if actual_values != expected_values:
        errors.append(f"Server '{name}' has an unexpected transport")
    elif name == "ref" and transport.get("env_http_headers") != route["env_http_headers"]:
        errors.append("Ref auth does not use the local REF_TOOL_API_KEY env header")
    else:
        print(f"[OK] Server '{name}' uses its {profile}/{mode} route", file=sys.stderr)
if errors:
    raise SystemExit("\n".join(f"[FAIL] {error}" for error in errors))
print("\n".join(name for name in expected if actual[name]["enabled"]))
PY
)"; then
  exit 1
fi

if [[ -f "${REPO_ROOT}/docs/00-project/ai/memory/mcp-memory.json" ]]; then
  ok "memory seed file exists"
else
  fail "memory seed file is missing"
  exit 1
fi

validate_wrapper_if_possible() {
  local server="$1"
  local wrapper="$2"
  local token_env="${3:-}"
  grep -Fxq -- "$server" <<<"$selected_servers" || return 0
  if [[ -n "$token_env" && -z "${!token_env:-}" ]]; then
    warn "Skipping ${server} wrapper token preflight; missing env: $token_env"
    return 0
  fi
  if BIOETL_MCP_VALIDATE_ONLY=1 "${SCRIPT_DIR}/${wrapper}" >/dev/null; then
    ok "${server} wrapper token preflight passed"
  else
    fail "${server} wrapper token preflight failed"
  fi
}

status=0
check_windows_owner_launcher() {
  local server="$1"
  local success_message="$2"
  if [[ -f "${SCRIPT_DIR}/mcp_${server}_wrapper.ps1" ]] &&
    grep -Fq -- "mcp_${server}_wrapper.ps1" "${SCRIPT_DIR}/mcp_${server}_wrapper.sh"; then
    ok "$success_message"
  else
    fail "${server} Windows owner launcher is missing"
  fi
}

check_windows_owner_launcher filesystem "filesystem uses the Windows owner launcher" || status=1
check_windows_owner_launcher fetch "fetch uses the Windows owner launcher" || status=1
if grep -Fxq -- "mermaid" <<<"$selected_servers" &&
  ! grep -Fq -- "mcp-mermaid@0.4.1" "${SCRIPT_DIR}/mcp_mermaid_wrapper.sh"; then
  fail "mermaid wrapper must pin mcp-mermaid@0.4.1" || status=1
fi

validate_wrapper_if_possible github github-mcp-wrapper.sh GITHUB_PERSONAL_ACCESS_TOKEN || status=1
validate_wrapper_if_possible filesystem mcp_filesystem_wrapper.sh || status=1
validate_wrapper_if_possible fetch mcp_fetch_wrapper.sh || status=1
validate_wrapper_if_possible brave-search mcp_brave_search_wrapper.sh BRAVE_API_KEY || status=1
validate_wrapper_if_possible neo4j-cypher mcp_neo4j_cypher_wrapper.sh || status=1
validate_wrapper_if_possible neo4j-memory mcp_neo4j_memory_wrapper.sh || status=1

if [[ "${BIOETL_MCP_SKIP_PROTOCOL_SMOKE:-0}" != "1" ]] &&
  grep -Fxq -- "memory" <<<"$selected_servers"; then
  protocol_config="${HOME}/.codex/config.toml"
  if [[ ! -f "${protocol_config}" ]]; then
    protocol_config="${REPO_ROOT}/.mcp.json"
  fi
  if PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}" python3 "${SCRIPT_DIR}/protocol_smoke.py" --config "${protocol_config}" --server memory --timeout 15 >/dev/null; then
    ok "memory MCP initialize/tools-list protocol smoke passed"
  else
    fail "memory MCP initialize/tools-list protocol smoke failed" || status=1
  fi
fi

exit "$status"
